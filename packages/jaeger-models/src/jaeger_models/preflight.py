"""Central pre-flight metering, circuit-breaker, and hard-block/force-local budget gate.

Runs BEFORE any outgoing provider call:
1. Checks SharedProviderRestRegistry (provider cooldowns / HTTP 402 out-of-credits / Retry-After).
2. Checks ProviderCircuitBreaker + recent ledger error rate (opens on repeated failures, auto-recovers).
3. Checks central spend/budget caps (daily_cloud_budget_usd / autonomous_cloud_budget_usd).

Policy:
When a cloud provider call exceeds the budget cap (or its circuit is open / provider is resting),
hard-block the cloud call and force fallback to local Ollama when a local model is available.
If no local fallback is available or fallback is explicitly forbidden, fail closed with
BudgetExceededError or ProviderCircuitOpenError so no cloud call leaks out.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from collections import deque
from dataclasses import asdict, dataclass
import threading
import time
from typing import Any, Callable, Mapping, Sequence

from .fallback_chain import (
    FallbackReason,
    SharedProviderRestRegistry,
    classify_provider_error,
    extract_error_rest_info,
)
from .http_transport import ModelCallCancelled
from .hybrid_routing import HybridRoutingConfig
from .providers import is_cloud_model_id


def infer_provider_key(model_id: str) -> str:
    """Derive a stable provider key for rest registry and circuit-breaker tracking."""
    raw = str(model_id or "").strip().lower()
    if not raw:
        return "unknown"
    if raw.startswith("ollama_cloud:") or raw.endswith((":cloud", "-cloud")):
        return "ollama_cloud"
    for pref in (
        "chatgpt:",
        "xai-oauth:",
        "google-ai-ultra:",
        "nous:",
        "codex:",
        "agy:",
        "agy-gemini:",
        "agy-claude:",
        "agy-acp:",
        "grok:",
        "claude:",
        "gemini-cli:",
        "anthropic:",
        "openai:",
        "openrouter:",
        "gemini:",
        "google:",
        "xai:",
        "deepseek:",
    ):
        if raw.startswith(pref):
            key = pref.rstrip(":")
            return "gemini" if key == "google" else key
    if ":" in raw:
        from .optional_providers import OPTIONAL_PROVIDER_BY_ID

        opt_prefix = raw.split(":", 1)[0]
        if opt_prefix in OPTIONAL_PROVIDER_BY_ID:
            return opt_prefix
    for pref, key in (("omlx:", "omlx"), ("mlx:", "mlx"), ("gguf:", "gguf"), ("ollama:", "ollama"), ("local/", "local")):
        if raw.startswith(pref):
            return key
    if raw.startswith("claude-"):
        return "anthropic"
    if raw.startswith(("gpt-", "o1-", "o3-", "o4-")):
        return "openai"
    if raw.startswith("gemini-"):
        return "gemini"
    if "/" in raw:
        return "openrouter"
    return "ollama"


@dataclass(frozen=True, slots=True)
class PreflightDecision:
    """Structured result of evaluating a provider call before dispatch."""

    allowed: bool
    action: str  # "allow" | "force_local" | "block"
    requested_model: str
    effective_model: str
    provider: str
    is_cloud: bool
    reason: str
    blocked_by: str = ""  # "" | "rest_registry" | "circuit_breaker" | "budget_cap"
    spend_24h_usd: float = 0.0
    budget_cap_usd: float = 0.0
    fallback_model: str = ""
    timestamp: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class PreflightBlockedError(RuntimeError):
    """Base error raised when a provider call is hard-blocked by pre-flight policy."""

    def __init__(self, decision: PreflightDecision) -> None:
        self.decision = decision
        super().__init__(decision.reason)


class BudgetExceededError(PreflightBlockedError):
    """Raised when a cloud call exceeds the budget cap and cannot fall back to local Ollama."""


class ProviderCircuitOpenError(PreflightBlockedError):
    """Raised when a cloud provider is resting or its circuit is open and no local fallback is available."""


class ProviderCircuitBreaker:
    """Thread-safe per-provider circuit breaker with failure window and automatic cooldown recovery."""

    def __init__(
        self,
        *,
        failure_threshold: int = 3,
        window_s: float = 900.0,
        cooldown_s: float = 120.0,
    ) -> None:
        self._lock = threading.RLock()
        self._failure_threshold = max(1, int(failure_threshold))
        self._window_s = max(1.0, float(window_s))
        self._cooldown_s = max(1.0, float(cooldown_s))
        self._failures: dict[str, deque[float]] = {}
        self._open_until: dict[str, float] = {}
        self._last_error: dict[str, str] = {}

    def record_failure(
        self,
        provider: str,
        *,
        error: str = "",
        threshold: int | None = None,
        now: float | None = None,
    ) -> bool:
        """Record a provider failure. Returns True if the circuit is now open."""
        key = str(provider or "").strip().lower()
        if not key:
            return False
        ts = time.time() if now is None else float(now)
        lim = max(1, int(threshold if threshold is not None else self._failure_threshold))
        with self._lock:
            q = self._failures.setdefault(key, deque())
            cutoff = ts - self._window_s
            while q and q[0] < cutoff:
                q.popleft()
            q.append(ts)
            if error:
                self._last_error[key] = error[:240]
            if len(q) >= lim:
                self._open_until[key] = ts + self._cooldown_s
                return True
            return False

    def record_success(self, provider: str) -> None:
        key = str(provider or "").strip().lower()
        if not key:
            return
        with self._lock:
            self._failures.pop(key, None)
            self._open_until.pop(key, None)
            self._last_error.pop(key, None)

    def is_open(self, provider: str, *, now: float | None = None) -> dict[str, Any] | None:
        key = str(provider or "").strip().lower()
        if not key:
            return None
        ts = time.time() if now is None else float(now)
        with self._lock:
            until = self._open_until.get(key)
            if until is None:
                return None
            if until <= ts:
                self._open_until.pop(key, None)
                self._failures.pop(key, None)
                return None
            return {
                "provider": key,
                "open_until": until,
                "remaining_s": round(max(0.0, until - ts), 2),
                "failures": len(self._failures.get(key) or ()),
                "last_error": self._last_error.get(key, ""),
            }

    def snapshot(self, *, now: float | None = None) -> dict[str, dict[str, Any]]:
        ts = time.time() if now is None else float(now)
        with self._lock:
            out: dict[str, dict[str, Any]] = {}
            for key in list(self._open_until.keys()):
                info = self.is_open(key, now=ts)
                if info is not None:
                    out[key] = info
            return out


def _resolve_local_fallback(
    cfg: HybridRoutingConfig,
    *,
    explicit_fallback: str | None = None,
    resolver: Callable[[HybridRoutingConfig], str] | None = None,
) -> str:
    candidates: list[str] = []
    if explicit_fallback:
        candidates.append(str(explicit_fallback).strip())
    if resolver is not None:
        try:
            r = str(resolver(cfg) or "").strip()
            if r:
                candidates.append(r)
        except Exception:  # noqa: BLE001
            logger.debug("preflight lookup failed; continuing with defaults", exc_info=True)
    for raw in (cfg.fallback, cfg.jev_local_model, cfg.background, cfg.primary):
        s = str(raw or "").strip()
        if s:
            candidates.append(s)
    for mid in candidates:
        if not is_cloud_model_id(mid):
            return mid
    return ""


class PreflightGate:
    """Central pre-flight gate enforcing rest cooldowns, circuit breaker, and cloud budget caps."""

    def __init__(
        self,
        *,
        rests: SharedProviderRestRegistry | None = None,
        circuit_breaker: ProviderCircuitBreaker | None = None,
        ledger: Any = None,
        config: HybridRoutingConfig | None = None,
        config_provider: Callable[[], HybridRoutingConfig] | None = None,
        local_fallback_resolver: Callable[[HybridRoutingConfig], str] | None = None,
        metering_hook: Callable[[PreflightDecision], None] | None = None,
        post_call_hook: Callable[[dict[str, Any]], None] | None = None,
        max_audit_entries: int = 200,
    ) -> None:
        self.rests = rests if rests is not None else SharedProviderRestRegistry()
        self.circuit_breaker = circuit_breaker if circuit_breaker is not None else ProviderCircuitBreaker()
        self.ledger = ledger
        self._static_config = config
        self._config_provider = config_provider
        self._local_fallback_resolver = local_fallback_resolver
        self._metering_hook = metering_hook
        self._post_call_hook = post_call_hook
        self._lock = threading.RLock()
        self._audit: deque[dict[str, Any]] = deque(maxlen=max(10, int(max_audit_entries)))
        self._counters: dict[str, int] = {
            "evaluated": 0,
            "allowed": 0,
            "forced_local": 0,
            "blocked": 0,
            "blocked_rest_registry": 0,
            "blocked_circuit_breaker": 0,
            "blocked_budget_cap": 0,
        }

    def _get_config(self, override: HybridRoutingConfig | None = None) -> HybridRoutingConfig:
        if override is not None:
            return override
        if self._config_provider is not None:
            try:
                loaded = self._config_provider()
                if isinstance(loaded, HybridRoutingConfig):
                    return loaded
            except Exception:  # noqa: BLE001
                logger.debug("preflight lookup failed; continuing with defaults", exc_info=True)
        return self._static_config if self._static_config is not None else HybridRoutingConfig()

    def _record_decision(self, decision: PreflightDecision) -> None:
        with self._lock:
            self._counters["evaluated"] += 1
            if decision.action == "allow":
                self._counters["allowed"] += 1
            elif decision.action == "force_local":
                self._counters["forced_local"] += 1
            else:
                self._counters["blocked"] += 1
            if decision.blocked_by:
                key = f"blocked_{decision.blocked_by}"
                self._counters[key] = self._counters.get(key, 0) + 1
            self._audit.append(decision.to_dict())
        if self._metering_hook is not None:
            try:
                self._metering_hook(decision)
            except Exception:  # noqa: BLE001
                logger.debug("preflight lookup failed; continuing with defaults", exc_info=True)

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "counters": dict(self._counters),
                "recent_decisions": list(self._audit),
                "resting_providers": self.rests.snapshot(),
                "open_circuits": self.circuit_breaker.snapshot(),
            }

    def evaluate(
        self,
        model_id: str,
        *,
        is_autonomous: bool = False,
        allow_local_fallback: bool = True,
        allow_provider_failover: bool = True,
        local_fallback_model: str | None = None,
        config: HybridRoutingConfig | None = None,
        now: float | None = None,
    ) -> PreflightDecision:
        """Evaluate whether a call to model_id may proceed, must force-local, or must be blocked."""
        ts = time.time() if now is None else float(now)
        mid = str(model_id or "").strip()
        provider = infer_provider_key(mid)
        cloud = is_cloud_model_id(mid)
        cfg = self._get_config(config)

        if not cloud:
            decision = PreflightDecision(
                allowed=True,
                action="allow",
                requested_model=mid,
                effective_model=mid,
                provider=provider,
                is_cloud=False,
                reason="Local model call allowed.",
                timestamp=ts,
            )
            self._record_decision(decision)
            return decision

        cap = float(cfg.autonomous_cloud_budget_usd if is_autonomous else cfg.daily_cloud_budget_usd)
        spend = 0.0
        if self.ledger is not None and hasattr(self.ledger, "spend_in_window"):
            try:
                spend = float(self.ledger.spend_in_window(window_s=86400.0) or 0.0)
            except Exception:  # noqa: BLE001
                logger.debug("preflight ledger lookup failed; using zero", exc_info=True)
                spend = 0.0

        blocked_by = ""
        block_reason = ""

        # 1. Central spend / budget cap (hard stop for metered APIs — $0 included subscriptions are not USD-capped)
        _included_sub_providers = {
            "chatgpt", "xai-oauth", "google-ai-ultra", "nous", "codex",
            "agy", "agy-gemini", "agy-claude", "agy-acp", "grok", "claude", "gemini-cli",
        }
        if provider not in _included_sub_providers and cap >= 0.0 and spend >= cap:
            blocked_by = "budget_cap"
            scope = "autonomous" if is_autonomous else "daily"
            block_reason = (
                "Cloud %s budget cap reached ($%.4f >= $%.4f); hard-blocking cloud model '%s'."
                % (scope, spend, cap, mid)
            )

        # 2. Provider rest / cooldown registry (402 out-of-credits, Retry-After, rate limit)
        if not blocked_by:
            rest_info = self.rests.is_resting(provider, now=ts)
            if rest_info is not None:
                blocked_by = "rest_registry"
                rem = max(0.0, float(rest_info.get("until", ts)) - ts)
                block_reason = (
                    f"Cloud provider '{provider}' is resting ({rest_info.get('reason', 'cooldown')}, "
                    f"{rem:.0f}s remaining)."
                )

        # 3. Circuit breaker (in-memory breaker + ledger recent_errors threshold)
        if not blocked_by:
            cb_info = self.circuit_breaker.is_open(provider, now=ts)
            if cb_info is not None:
                blocked_by = "circuit_breaker"
                block_reason = (
                    f"Cloud provider '{provider}' circuit breaker is open "
                    f"({cb_info.get('failures', 0)} failures, {cb_info.get('remaining_s', 0)}s remaining)."
                )
            elif self.ledger is not None and hasattr(self.ledger, "recent_health"):
                threshold = max(1, int(getattr(cfg, "provider_error_circuit_threshold", 3) or 3))
                try:
                    health = self.ledger.recent_health(model_id=mid, window_s=900.0) or {}
                    recent_errs = int(health.get("recent_errors") or 0)
                except Exception:  # noqa: BLE001
                    logger.debug("preflight ledger lookup failed; using zero", exc_info=True)
                    recent_errs = 0
                if recent_errs >= threshold:
                    blocked_by = "circuit_breaker"
                    block_reason = (
                        f"Cloud provider '{provider}' exceeded error threshold "
                        f"({recent_errs}/{threshold} recent errors)."
                    )

        if not blocked_by:
            decision = PreflightDecision(
                allowed=True,
                action="allow",
                requested_model=mid,
                effective_model=mid,
                provider=provider,
                is_cloud=True,
                reason="Cloud call allowed ($%.4f/$%.4f 24h spend)." % (spend, cap),
                spend_24h_usd=spend,
                budget_cap_usd=cap,
                timestamp=ts,
            )
            self._record_decision(decision)
            return decision

        if (
            allow_provider_failover
            and blocked_by in ("circuit_breaker", "rest_registry")
            and not is_autonomous
            and provider in {"codex", "agy", "agy-acp", "agy-gemini", "agy-claude", "grok", "claude", "gemini-cli"}
        ):
            try:
                from .cli_subscription import subscription_bucket_fallbacks

                cloud_alts = subscription_bucket_fallbacks(mid)
            except Exception:  # noqa: BLE001
                logger.debug("Subscription failover lookup failed for %s", mid, exc_info=True)
                cloud_alts = []
            for alt_id in cloud_alts:
                alt_provider = infer_provider_key(alt_id)
                if alt_provider == provider:
                    continue
                if self.rests.is_resting(alt_provider, now=ts) is not None:
                    continue
                if self.circuit_breaker.is_open(alt_provider, now=ts) is not None:
                    continue
                decision = PreflightDecision(
                    allowed=True,
                    action="failover_cloud",
                    requested_model=mid,
                    effective_model=alt_id,
                    provider=alt_provider,
                    is_cloud=True,
                    reason=f"{block_reason} Failing over to healthy cloud model '{alt_id}'.",
                    blocked_by=blocked_by,
                    spend_24h_usd=spend,
                    budget_cap_usd=cap,
                    fallback_model=alt_id,
                    timestamp=ts,
                )
                self._record_decision(decision)
                return decision

        local_fb = ""
        if allow_local_fallback:
            local_fb = _resolve_local_fallback(
                cfg,
                explicit_fallback=local_fallback_model,
                resolver=self._local_fallback_resolver,
            )
        if local_fb:
            decision = PreflightDecision(
                allowed=True,
                action="force_local",
                requested_model=mid,
                effective_model=local_fb,
                provider=provider,
                is_cloud=True,
                reason=f"{block_reason} Forcing fallback to local model '{local_fb}'.",
                blocked_by=blocked_by,
                spend_24h_usd=spend,
                budget_cap_usd=cap,
                fallback_model=local_fb,
                timestamp=ts,
            )
            self._record_decision(decision)
            return decision

        decision = PreflightDecision(
            allowed=False,
            action="block",
            requested_model=mid,
            effective_model="",
            provider=provider,
            is_cloud=True,
            reason=f"{block_reason} No local Ollama fallback available (fail-closed).",
            blocked_by=blocked_by,
            spend_24h_usd=spend,
            budget_cap_usd=cap,
            fallback_model="",
            timestamp=ts,
        )
        self._record_decision(decision)
        return decision

    def enforce(
        self,
        model_id: str,
        *,
        is_autonomous: bool = False,
        allow_local_fallback: bool = True,
        allow_provider_failover: bool = True,
        local_fallback_model: str | None = None,
        config: HybridRoutingConfig | None = None,
        now: float | None = None,
    ) -> PreflightDecision:
        """Evaluate pre-flight policy and raise a structured error if the call is blocked."""
        decision = self.evaluate(
            model_id,
            is_autonomous=is_autonomous,
            allow_local_fallback=allow_local_fallback,
            allow_provider_failover=allow_provider_failover,
            local_fallback_model=local_fallback_model,
            config=config,
            now=now,
        )
        if decision.action == "block":
            if decision.blocked_by == "budget_cap":
                raise BudgetExceededError(decision)
            raise ProviderCircuitOpenError(decision)
        return decision

    def record_outcome(
        self,
        model_id: str,
        *,
        ok: bool,
        error: BaseException | None = None,
        usage: Mapping[str, Any] | None = None,
        latency_ms: int = 0,
        now: float | None = None,
    ) -> None:
        """Record post-call outcome to update circuit breaker, rest registry, and post-call hooks."""
        ts = time.time() if now is None else float(now)
        provider = infer_provider_key(model_id)
        cfg = self._get_config()
        if ok:
            self.circuit_breaker.record_success(provider)
        elif isinstance(error, ModelCallCancelled):
            return
        else:
            err_text = str(error) if error is not None else "provider_error"
            threshold = max(1, int(getattr(cfg, "provider_error_circuit_threshold", 3) or 3))
            self.circuit_breaker.record_failure(provider, error=err_text, threshold=threshold, now=ts)
            if error is not None and is_cloud_model_id(model_id):
                reason, reset_at = extract_error_rest_info(error)
                if reason is None:
                    reason = classify_provider_error(error)
                if reason in (
                    FallbackReason.OUT_OF_CREDITS,
                    FallbackReason.RATE_LIMITED,
                    FallbackReason.USAGE_LIMIT,
                    FallbackReason.SIGNED_OUT,
                    FallbackReason.NOT_STARTING,
                ):
                    self.rests.mark_resting(provider, reason, reset_at=reset_at, now=ts)
        if self._post_call_hook is not None:
            try:
                self._post_call_hook({
                    "model_id": model_id,
                    "provider": provider,
                    "ok": ok,
                    "error": str(error) if error is not None else "",
                    "usage": dict(usage or {}),
                    "latency_ms": int(latency_ms),
                    "timestamp": ts,
                })
            except Exception:  # noqa: BLE001
                logger.debug("preflight lookup failed; continuing with defaults", exc_info=True)


def evaluate_preflight(
    model_id: str,
    *,
    gate: PreflightGate | None = None,
    rests: SharedProviderRestRegistry | None = None,
    circuit_breaker: ProviderCircuitBreaker | None = None,
    ledger: Any = None,
    config: HybridRoutingConfig | None = None,
    is_autonomous: bool = False,
    allow_local_fallback: bool = True,
    allow_provider_failover: bool = True,
    local_fallback_model: str | None = None,
    now: float | None = None,
) -> PreflightDecision:
    """Convenience function to evaluate pre-flight policy with an existing or ad-hoc PreflightGate."""
    active_gate = gate or PreflightGate(
        rests=rests,
        circuit_breaker=circuit_breaker,
        ledger=ledger,
        config=config,
    )
    return active_gate.evaluate(
        model_id,
        is_autonomous=is_autonomous,
        allow_local_fallback=allow_local_fallback,
        allow_provider_failover=allow_provider_failover,
        local_fallback_model=local_fallback_model,
        config=config,
        now=now,
    )


class PreflightGuardedModel:
    """ModelPort wrapper enforcing PreflightGate before every outgoing complete() call."""

    def __init__(
        self,
        inner: Any,
        *,
        gate: PreflightGate,
        is_autonomous: bool = False,
        allow_local_fallback: bool = True,
        allow_provider_failover: bool = True,
        local_fallback_model: str | None = None,
        model_builder: Callable[[str], Any] | None = None,
        route_id: str = "",
    ) -> None:
        self._inner = inner
        # API adapters sometimes expose only the bare (unprefixed) model name.
        self._route_id = route_id
        self._gate = gate
        self._is_autonomous = is_autonomous
        self._allow_local_fallback = allow_local_fallback
        self._allow_provider_failover = allow_provider_failover
        self._local_fallback_model = local_fallback_model
        self._model_builder = model_builder
        self._fallback_cache: dict[str, Any] = {}
        self.last_decision: PreflightDecision | None = None
        self._last_responder: Any = None

    @property
    def name(self) -> str:
        return str(getattr(self._inner, "name", "preflight_guarded"))

    @property
    def model_id(self) -> str:
        if self._route_id:
            return self._route_id
        base = getattr(self._inner, "active_model", getattr(self._inner, "primary", self._inner))
        mid = str(
            getattr(base, "route_id", "")
            or getattr(base, "model_id", "")
            or getattr(base, "_model_id", "")
            or getattr(base, "name", "")
        )
        if mid.startswith("replay:"):
            mid = mid.split(":", 1)[1]
        return mid

    @property
    def active_model(self) -> Any:
        return getattr(self._inner, "active_model", self._inner)

    @property
    def primary(self) -> Any:
        return getattr(self._inner, "primary", self._inner)

    @property
    def fallbacks(self) -> Any:
        return getattr(self._inner, "fallbacks", ())

    @property
    def last_responder(self) -> Any:
        if self._last_responder is not None:
            return self._last_responder
        return getattr(self._inner, "last_responder", None)

    def profile(self, model_id: str | None = None) -> Any:
        return self._inner.profile(model_id or self.model_id)

    def _get_fallback_model(self, fallback_id: str) -> Any:
        cached = self._fallback_cache.get(fallback_id)
        if cached is not None:
            return cached
        if self._model_builder is not None:
            built = self._model_builder(fallback_id)
        else:
            from .providers import build_default_model

            built = build_default_model(model=fallback_id)
        self._fallback_cache[fallback_id] = built
        return built

    def complete(self, messages: Sequence[Mapping[str, Any]], **kwargs: Any) -> Any:
        target_id = self.model_id
        decision = self._gate.enforce(
            target_id,
            is_autonomous=self._is_autonomous,
            allow_local_fallback=self._allow_local_fallback,
            allow_provider_failover=self._allow_provider_failover,
            local_fallback_model=self._local_fallback_model,
        )
        self.last_decision = decision
        self._last_responder = None
        if decision.action in ("force_local", "failover_cloud"):
            local_mod = self._get_fallback_model(decision.effective_model)
            self._last_responder = local_mod
            t0 = time.monotonic()
            try:
                res = local_mod.complete(messages, **kwargs)
                self._gate.record_outcome(
                    decision.effective_model,
                    ok=True,
                    usage=res.get("usage") if isinstance(res, Mapping) else None,
                    latency_ms=int((time.monotonic() - t0) * 1000),
                )
                return res
            except ModelCallCancelled:
                raise
            except Exception as exc:
                self._gate.record_outcome(
                    decision.effective_model,
                    ok=False,
                    error=exc,
                    latency_ms=int((time.monotonic() - t0) * 1000),
                )
                raise

        t0 = time.monotonic()
        try:
            res = self._inner.complete(messages, **kwargs)
            resp_mod = getattr(self._inner, "last_responder", None)
            actual_id = str(
                getattr(resp_mod, "model_id", "")
                or getattr(resp_mod, "_model_id", "")
                or (res.get("model") if isinstance(res, Mapping) else "")
                or target_id
            )
            if actual_id.startswith("replay:"):
                actual_id = actual_id.split(":", 1)[1]
            self._gate.record_outcome(
                actual_id or target_id,
                ok=True,
                usage=res.get("usage") if isinstance(res, Mapping) else None,
                latency_ms=int((time.monotonic() - t0) * 1000),
            )
            return res
        except ModelCallCancelled:
            raise
        except Exception as exc:
            self._gate.record_outcome(
                target_id,
                ok=False,
                error=exc,
                latency_ms=int((time.monotonic() - t0) * 1000),
            )
            raise


__all__ = [
    "BudgetExceededError",
    "PreflightBlockedError",
    "PreflightDecision",
    "PreflightGate",
    "PreflightGuardedModel",
    "ProviderCircuitBreaker",
    "ProviderCircuitOpenError",
    "evaluate_preflight",
    "infer_provider_key",
]
