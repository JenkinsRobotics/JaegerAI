"""Usage and quota tracking registry for keyed model providers.

Every provider that requires an API key or OAuth credential must have a
registered usage tracker so no untracked paid or keyed provider can be wired
into routing. Wraps ModelUsageLedger for durable SQLite telemetry and
maintains live per-provider quota counters.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from jaeger_models.optional_providers import (
    OPTIONAL_PROVIDER_SPECS,
    OptionalProviderSpec,
)
from jaeger_models.provider_config import PROVIDER_SPECS, ProviderSpec
from jaeger_models.provider_telemetry import (
    ModelUsageLedger,
    RateLimitSnapshot,
    estimate_model_pricing,
)

VALID_BILLING_MODES: frozenset[str] = frozenset({"api_key", "oauth_subscription", "local_free"})

_BUILTIN_TRACKERS: tuple[tuple[str, str, str], ...] = (
    ("anthropic", "ledger:anthropic", "api_key"),
    ("openai", "ledger:openai", "api_key"),
    ("openrouter", "ledger:openrouter", "api_key"),
    ("gemini", "ledger:gemini", "api_key"),
    ("ollama_cloud", "ledger:ollama_cloud", "api_key"),
    ("omlx", "ledger:omlx", "local_free"),
    ("mlx", "ledger:mlx", "local_free"),
    ("nous_portal", "ledger:nous_portal", "api_key"),
    ("google_ai_ultra", "ledger:google_ai_ultra", "oauth_subscription"),
    ("xai", "ledger:xai", "oauth_subscription"),
    ("codex_oauth", "ledger:codex_oauth", "oauth_subscription"),
    ("antigravity", "ledger:antigravity", "oauth_subscription"),
)


class UntrackedKeyedProviderError(RuntimeError):
    """Raised when a keyed provider is wired or invoked without usage tracking."""


@dataclass(frozen=True, slots=True)
class ProviderQuotaPolicy:
    """Optional daily token/cost and per-minute request quota caps for a provider."""

    provider_id: str
    daily_token_limit: int | None = None
    daily_cost_limit_usd: float | None = None
    rpm_limit: int | None = None

    def __post_init__(self) -> None:
        if self.daily_token_limit is not None and self.daily_token_limit <= 0:
            raise ValueError("daily_token_limit must be > 0")
        if self.daily_cost_limit_usd is not None and self.daily_cost_limit_usd <= 0:
            raise ValueError("daily_cost_limit_usd must be > 0")
        if self.rpm_limit is not None and self.rpm_limit <= 0:
            raise ValueError("rpm_limit must be > 0")


@dataclass(frozen=True, slots=True)
class UsageTrackerRegistration:
    """Binding between a provider id and its registered usage/quota tracker."""

    tracker_id: str
    provider_id: str
    billing_mode: str = "api_key"
    quota: ProviderQuotaPolicy | None = None


@dataclass(slots=True)
class _ProviderWindowStats:
    day_bucket: int
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float = 0.0
    minute_timestamps: list[float] = field(default_factory=list)


def _day_bucket(ts: float) -> int:
    return int(ts // 86400.0)


class ProviderUsageRegistry:
    """Registry enforcing usage and quota tracking across all keyed providers."""

    def __init__(self, *, ledger: ModelUsageLedger | None = None) -> None:
        self._lock = threading.RLock()
        self._ledger = ledger
        self._registrations: dict[str, UsageTrackerRegistration] = {}
        self._stats: dict[str, _ProviderWindowStats] = {}

    def register(
        self,
        provider_id: str,
        *,
        tracker_id: str | None = None,
        billing_mode: str = "api_key",
        quota: ProviderQuotaPolicy | None = None,
    ) -> UsageTrackerRegistration:
        pid = str(provider_id or "").strip().lower()
        if not pid:
            raise ValueError("provider_id is required")
        mode = str(billing_mode or "api_key").strip().lower()
        if mode not in VALID_BILLING_MODES:
            raise ValueError(f"invalid billing_mode {billing_mode!r}; expected one of {sorted(VALID_BILLING_MODES)}")
        tid = (tracker_id or f"ledger:{pid}").strip()
        if not tid:
            raise ValueError("tracker_id must be non-empty")
        reg = UsageTrackerRegistration(
            tracker_id=tid,
            provider_id=pid,
            billing_mode=mode,
            quota=quota,
        )
        with self._lock:
            self._registrations[pid] = reg
        return reg

    def unregister(self, provider_id: str) -> None:
        pid = str(provider_id or "").strip().lower()
        with self._lock:
            self._registrations.pop(pid, None)

    def get(self, provider_id: str) -> UsageTrackerRegistration | None:
        pid = str(provider_id or "").strip().lower()
        with self._lock:
            return self._registrations.get(pid)

    def is_tracked(self, provider_id: str) -> bool:
        return self.get(provider_id) is not None

    def registered_providers(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._registrations.keys()))

    def require_tracked(self, provider_id: str, *, requires_key: bool) -> UsageTrackerRegistration | None:
        reg = self.get(provider_id)
        if requires_key and reg is None:
            raise UntrackedKeyedProviderError(
                f"Keyed provider {provider_id!r} has no registered usage tracker; "
                "register it in ProviderUsageRegistry before wiring."
            )
        return reg

    def validate_keyed_providers(
        self,
        specs: Sequence[ProviderSpec] = PROVIDER_SPECS,
        optional_specs: Sequence[OptionalProviderSpec] = OPTIONAL_PROVIDER_SPECS,
    ) -> list[str]:
        """Return provider IDs that require a key/credential but lack a registered tracker."""
        missing: list[str] = []
        for spec in specs:
            if spec.api_key_env and not self.is_tracked(spec.id):
                missing.append(spec.id)
        for opt in optional_specs:
            requires_key = bool(opt.api_key_env) and opt.auth_type != "local_optional_key"
            if requires_key and not self.is_tracked(opt.id):
                missing.append(opt.id)
        return sorted(set(missing))

    def _window_locked(self, pid: str, ts: float) -> _ProviderWindowStats:
        bucket = _day_bucket(ts)
        stats = self._stats.get(pid)
        if stats is None or stats.day_bucket != bucket:
            stats = _ProviderWindowStats(day_bucket=bucket)
            self._stats[pid] = stats
        cutoff = ts - 60.0
        stats.minute_timestamps = [t for t in stats.minute_timestamps if t > cutoff]
        return stats

    def record_usage(
        self,
        *,
        provider_id: str,
        model_id: str,
        requires_key: bool = False,
        prompt_tokens: int = 0,
        cached_tokens: int = 0,
        completion_tokens: int = 0,
        reasoning_tokens: int = 0,
        latency_ms: int = 0,
        http_status: int = 200,
        estimated_cost_usd: float | None = None,
        rate_limit: RateLimitSnapshot | Mapping[str, Any] | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        pid = str(provider_id or "").strip().lower()
        reg = self.require_tracked(pid, requires_key=requires_key)
        ts = time.time() if now is None else float(now)

        cost = estimated_cost_usd
        if cost is None:
            pricing = estimate_model_pricing(model_id, provider=pid)
            cost = pricing.estimate_turn_cost_usd(
                prompt_tokens=max(0, int(prompt_tokens)),
                completion_tokens=max(0, int(completion_tokens)) + max(0, int(reasoning_tokens)),
                cached_tokens=max(0, int(cached_tokens)),
            )

        with self._lock:
            stats = self._window_locked(pid, ts)
            stats.calls += 1
            stats.prompt_tokens += max(0, int(prompt_tokens))
            stats.completion_tokens += max(0, int(completion_tokens))
            stats.reasoning_tokens += max(0, int(reasoning_tokens))
            stats.cost_usd += max(0.0, float(cost))
            stats.minute_timestamps.append(ts)

        if self._ledger is not None:
            self._ledger.record_call(
                model_id=model_id,
                provider=pid,
                prompt_tokens=max(0, int(prompt_tokens)),
                cached_tokens=max(0, int(cached_tokens)),
                completion_tokens=max(0, int(completion_tokens)),
                reasoning_tokens=max(0, int(reasoning_tokens)),
                latency_ms=max(0, int(latency_ms)),
                estimated_cost_usd=float(cost),
                http_status=int(http_status),
                rate_limit=rate_limit,
                now=ts,
            )

        return {
            "provider_id": pid,
            "model_id": model_id,
            "tracker_id": reg.tracker_id if reg is not None else "",
            "estimated_cost_usd": round(float(cost), 6),
            "recorded_at": ts,
        }

    def quota_status(self, provider_id: str, *, now: float | None = None) -> dict[str, Any]:
        pid = str(provider_id or "").strip().lower()
        ts = time.time() if now is None else float(now)
        with self._lock:
            reg = self._registrations.get(pid)
            stats = self._window_locked(pid, ts)
            total_tokens = stats.prompt_tokens + stats.completion_tokens + stats.reasoning_tokens
            rpm = len(stats.minute_timestamps)
            quota = reg.quota if reg is not None else None
            exceeded_reasons: list[str] = []
            if quota is not None:
                if quota.daily_token_limit is not None and total_tokens >= quota.daily_token_limit:
                    exceeded_reasons.append("daily_token_limit")
                if quota.daily_cost_limit_usd is not None and stats.cost_usd >= quota.daily_cost_limit_usd:
                    exceeded_reasons.append("daily_cost_limit_usd")
                if quota.rpm_limit is not None and rpm >= quota.rpm_limit:
                    exceeded_reasons.append("rpm_limit")
            return {
                "provider_id": pid,
                "tracked": reg is not None,
                "tracker_id": reg.tracker_id if reg is not None else "",
                "calls_today": stats.calls,
                "tokens_today": total_tokens,
                "cost_today_usd": round(stats.cost_usd, 6),
                "requests_last_minute": rpm,
                "quota_exceeded": bool(exceeded_reasons),
                "exceeded_reasons": exceeded_reasons,
            }

    def is_quota_exceeded(self, provider_id: str, *, now: float | None = None) -> bool:
        return bool(self.quota_status(provider_id, now=now)["quota_exceeded"])


def build_default_usage_registry(
    *,
    ledger: ModelUsageLedger | None = None,
    quotas: Mapping[str, ProviderQuotaPolicy] | None = None,
) -> ProviderUsageRegistry:
    """Build a registry pre-populated with trackers for every built-in keyed provider."""
    registry = ProviderUsageRegistry(ledger=ledger)
    quota_map = quotas or {}
    for pid, tid, mode in _BUILTIN_TRACKERS:
        registry.register(pid, tracker_id=tid, billing_mode=mode, quota=quota_map.get(pid))
    for opt in OPTIONAL_PROVIDER_SPECS:
        if opt.kind == "local" and opt.auth_type == "local_optional_key":
            continue
        if not registry.is_tracked(opt.id):
            mode = "oauth_subscription" if opt.kind == "subscription" else "api_key"
            registry.register(opt.id, tracker_id=f"ledger:{opt.id}", billing_mode=mode, quota=quota_map.get(opt.id))
    return registry
