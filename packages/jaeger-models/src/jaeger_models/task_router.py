"""Per-task declarative failover router wiring schema, health, discovery, and usage.

Routes requests across chat, code, vision, and voice task kinds using:
1. Declarative per-task fallback chains from UnifiedProviderConfig,
2. ProviderHealthMonitor cooldowns and automatic failover on retryable errors,
3. Dynamic oMLX/MLX local model discovery (zero hardcoded local model names),
4. ProviderUsageRegistry enforcement and quota skipping for every keyed provider, and
5. Fail-closed local-only routing when sensitive=True.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from jaeger_contracts import ModelPort, ModelProfile

from jaeger_models.catalog import ModelCatalog
from jaeger_models.invocation import complete_model
from jaeger_models.mlx_discovery import (
    LocalMlxDiscoveryResult,
    discover_local_mlx_models,
)
from jaeger_models.provider_health import (
    ProviderHealthMonitor,
    is_retryable_provider_error,
)
from jaeger_models.provider_schema import (
    TASK_KINDS,
    UnifiedProviderConfig,
    validate_provider_config,
)
from jaeger_models.provider_usage import (
    ProviderUsageRegistry,
    build_default_usage_registry,
)

logger = logging.getLogger(__name__)

_TASK_ALIASES: dict[str, str] = {
    "primary": "chat",
    "default": "chat",
    "conversation": "chat",
    "coding": "code",
    "programming": "code",
    "multimodal": "vision",
    "image": "vision",
    "audio": "voice",
    "speech": "voice",
}


def normalize_task_kind(task_kind: str | None, *, default: str = "chat") -> str:
    """Normalize a requested task kind into one of chat, code, vision, voice."""
    raw = str(task_kind or "").strip().lower()
    if not raw:
        return default
    mapped = _TASK_ALIASES.get(raw, raw)
    if mapped not in TASK_KINDS:
        raise ValueError(f"Unknown task_kind {task_kind!r}; expected one of {list(TASK_KINDS)}")
    return mapped


@dataclass(frozen=True, slots=True)
class ResolvedChainStep:
    """A concrete (provider_id, model_id) candidate ready to invoke."""

    provider_id: str
    model_id: str
    label: str = ""


@dataclass(frozen=True, slots=True)
class TaskAttemptRecord:
    """Outcome of a single provider attempt during task failover."""

    provider_id: str
    model_id: str
    ok: bool
    skipped_reason: str = ""
    error_type: str = ""
    error: str = ""
    latency_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "ok": self.ok,
            "skipped_reason": self.skipped_reason,
            "error_type": self.error_type,
            "error": self.error,
            "latency_ms": round(self.latency_ms, 2),
        }


@dataclass(frozen=True, slots=True)
class TaskRoutingDecision:
    """Result metadata for the most recent TaskModelRouter completion."""

    task_kind: str
    provider_id: str
    model_id: str
    failover_used: bool
    attempts: tuple[TaskAttemptRecord, ...]
    response: Mapping[str, Any]


def _extract_usage_tokens(response: Mapping[str, Any]) -> tuple[int, int, int, int]:
    usage = response.get("usage")
    if not isinstance(usage, Mapping):
        return 0, 0, 0, 0
    prompt = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    completion = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
    cached = int(usage.get("cached_tokens") or usage.get("cache_read_input_tokens") or 0)
    reasoning = int(usage.get("reasoning_tokens") or 0)
    return max(0, prompt), max(0, completion), max(0, cached), max(0, reasoning)


class TaskModelRouter:
    """Declarative per-task model router with health-aware failover and usage enforcement."""

    def __init__(
        self,
        *,
        config: UnifiedProviderConfig,
        model_factory: Callable[[str, str], ModelPort],
        health: ProviderHealthMonitor | None = None,
        usage: ProviderUsageRegistry | None = None,
        discovery: LocalMlxDiscoveryResult | Callable[[], LocalMlxDiscoveryResult] | None = None,
        catalog: ModelCatalog | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._config = config
        self._model_factory = model_factory
        self._usage = usage or build_default_usage_registry()
        self._health = health or ProviderHealthMonitor(policy=config.health_policy)
        self._discovery = discovery
        self._catalog = catalog or ModelCatalog()
        self._clock = clock or time.time
        self.last_attempts: list[TaskAttemptRecord] = []
        self.last_decision: TaskRoutingDecision | None = None

        # Enforce schema + keyed-provider usage tracking at wiring time.
        for pid, entry in self._config.providers.items():
            self._usage.require_tracked(pid, requires_key=entry.requires_key)
        errors = validate_provider_config(self._config, usage_registry=self._usage)
        if errors:
            raise ValueError("Invalid TaskModelRouter configuration: " + "; ".join(errors))

    @property
    def name(self) -> str:
        return f"task_router({self._config.default_task})"

    @property
    def config(self) -> UnifiedProviderConfig:
        return self._config

    @property
    def health(self) -> ProviderHealthMonitor:
        return self._health

    @property
    def usage(self) -> ProviderUsageRegistry:
        return self._usage

    def profile(self, model_id: str) -> ModelProfile:
        return self._catalog.resolve(model_id)

    def _get_discovery(self) -> LocalMlxDiscoveryResult:
        if isinstance(self._discovery, LocalMlxDiscoveryResult):
            return self._discovery
        if callable(self._discovery):
            return self._discovery()
        return discover_local_mlx_models()

    def _resolve_model_id(self, provider_id: str, declared_model: str, task_kind: str) -> str:
        if declared_model:
            return declared_model
        entry = self._config.providers[provider_id]
        if entry.models:
            return entry.models[0]
        if entry.kind == "local" and entry.backend in ("omlx", "mlx"):
            discovered = self._get_discovery().select_for_task(task_kind)
            if discovered is not None:
                return discovered.model_id
        return ""

    def resolve_chain(
        self,
        task_kind: str = "chat",
        *,
        sensitive: bool = False,
        now: float | None = None,
    ) -> tuple[list[ResolvedChainStep], list[TaskAttemptRecord]]:
        """Resolve ordered runnable candidates and skipped-step records for task_kind."""
        tk = normalize_task_kind(task_kind, default=self._config.default_task)
        chain = self._config.task_chains.get(tk) or self._config.task_chains.get(self._config.default_task)
        if chain is None:
            raise ValueError(f"No fallback chain configured for task_kind {tk!r}")

        ts = self._clock() if now is None else float(now)
        runnable: list[ResolvedChainStep] = []
        skipped: list[TaskAttemptRecord] = []

        for step in chain.steps:
            entry = self._config.providers.get(step.provider_id)
            if entry is None or not entry.enabled:
                skipped.append(
                    TaskAttemptRecord(
                        provider_id=step.provider_id,
                        model_id=step.model_id,
                        ok=False,
                        skipped_reason="disabled",
                    )
                )
                continue
            if sensitive and entry.kind != "local":
                skipped.append(
                    TaskAttemptRecord(
                        provider_id=step.provider_id,
                        model_id=step.model_id,
                        ok=False,
                        skipped_reason="sensitive_local_only",
                    )
                )
                continue
            if not self._health.is_available(step.provider_id, now=ts):
                skipped.append(
                    TaskAttemptRecord(
                        provider_id=step.provider_id,
                        model_id=step.model_id,
                        ok=False,
                        skipped_reason="unhealthy_cooldown",
                    )
                )
                continue
            if self._usage.is_quota_exceeded(step.provider_id, now=ts):
                skipped.append(
                    TaskAttemptRecord(
                        provider_id=step.provider_id,
                        model_id=step.model_id,
                        ok=False,
                        skipped_reason="quota_exceeded",
                    )
                )
                continue
            resolved_mid = self._resolve_model_id(step.provider_id, step.model_id, tk)
            if not resolved_mid:
                skipped.append(
                    TaskAttemptRecord(
                        provider_id=step.provider_id,
                        model_id="",
                        ok=False,
                        skipped_reason="no_discovered_model",
                    )
                )
                continue
            runnable.append(
                ResolvedChainStep(
                    provider_id=step.provider_id,
                    model_id=resolved_mid,
                    label=step.label or f"{step.provider_id}:{resolved_mid}",
                )
            )
            if len(runnable) >= chain.max_attempts:
                break

        return runnable, skipped

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        task_kind: str = "chat",
        sensitive: bool = False,
        **kwargs: Any,
    ) -> Mapping[str, Any]:
        """Execute a completion along the declarative per-task fallback chain."""
        tk = normalize_task_kind(task_kind, default=self._config.default_task)
        ts = self._clock()
        runnable, skipped = self.resolve_chain(tk, sensitive=sensitive, now=ts)
        attempts: list[TaskAttemptRecord] = list(skipped)
        self.last_attempts = attempts
        self.last_decision = None

        if not runnable:
            if sensitive:
                raise PermissionError(
                    f"Sensitive {tk!r} turn blocked: no healthy local MLX/oMLX model available."
                )
            reasons = ", ".join(f"{s.provider_id}:{s.skipped_reason}" for s in skipped) or "empty chain"
            raise RuntimeError(f"No available providers for task_kind {tk!r} ({reasons})")

        last_exc: Exception | None = None
        for idx, step in enumerate(runnable):
            started = time.monotonic()
            entry = self._config.providers[step.provider_id]
            try:
                model = self._model_factory(step.provider_id, step.model_id)
                response = complete_model(model, messages, **kwargs)
            except Exception as exc:
                elapsed_ms = (time.monotonic() - started) * 1000.0
                last_exc = exc
                attempts.append(
                    TaskAttemptRecord(
                        provider_id=step.provider_id,
                        model_id=step.model_id,
                        ok=False,
                        error_type=type(exc).__name__,
                        error=str(exc)[:240],
                        latency_ms=elapsed_ms,
                    )
                )
                self._health.record_failure(step.provider_id, exc, now=self._clock())
                if not is_retryable_provider_error(exc):
                    raise
                logger.info(
                    "Task %s failover from %s (%s) after %s: %s",
                    tk,
                    step.provider_id,
                    step.model_id,
                    type(exc).__name__,
                    str(exc)[:160],
                )
                continue

            elapsed_ms = (time.monotonic() - started) * 1000.0
            self._health.record_success(step.provider_id, latency_ms=elapsed_ms, now=self._clock())
            prompt_t, comp_t, cached_t, reason_t = _extract_usage_tokens(response)
            self._usage.record_usage(
                provider_id=step.provider_id,
                model_id=step.model_id,
                requires_key=entry.requires_key,
                prompt_tokens=prompt_t,
                cached_tokens=cached_t,
                completion_tokens=comp_t,
                reasoning_tokens=reason_t,
                latency_ms=int(elapsed_ms),
                now=self._clock(),
            )
            attempts.append(
                TaskAttemptRecord(
                    provider_id=step.provider_id,
                    model_id=step.model_id,
                    ok=True,
                    latency_ms=elapsed_ms,
                )
            )
            self.last_decision = TaskRoutingDecision(
                task_kind=tk,
                provider_id=step.provider_id,
                model_id=step.model_id,
                failover_used=idx > 0 or bool(skipped),
                attempts=tuple(attempts),
                response=response,
            )
            return response

        assert last_exc is not None
        raise last_exc
