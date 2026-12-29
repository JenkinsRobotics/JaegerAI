"""Provider health-check monitor with cooldowns and automatic failover support.

Tracks per-provider health states (HEALTHY, DEGRADED, UNHEALTHY, HALF_OPEN),
synchronizes cooldown windows with SharedProviderRestRegistry, classifies
retryable vs fatal provider errors, and supports active health probes.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from jaeger_models.fallback_chain import (
    FallbackReason,
    SharedProviderRestRegistry,
    classify_provider_error,
    extract_error_rest_info,
)
from jaeger_models.provider_schema import HealthPolicySchema
from jaeger_models.providers import PartialModelStreamError

logger = logging.getLogger(__name__)

_IMMEDIATE_UNHEALTHY_REASONS: frozenset[FallbackReason] = frozenset(
    {
        FallbackReason.OUT_OF_CREDITS,
        FallbackReason.SIGNED_OUT,
        FallbackReason.USAGE_LIMIT,
    }
)

_RETRYABLE_REASONS: frozenset[FallbackReason] = frozenset(
    {
        FallbackReason.RATE_LIMITED,
        FallbackReason.OVERLOADED,
        FallbackReason.USAGE_LIMIT,
        FallbackReason.OUT_OF_CREDITS,
        FallbackReason.SIGNED_OUT,
        FallbackReason.NOT_STARTING,
        FallbackReason.MODEL_MISSING,
    }
)


class HealthState(str, Enum):
    """Lifecycle state of a model provider."""

    HEALTHY = "healthy"
    DEGRADED = "degraded"
    UNHEALTHY = "unhealthy"
    HALF_OPEN = "half_open"


@dataclass(slots=True)
class ProviderHealthRecord:
    """Mutable health snapshot for a single provider."""

    provider_id: str
    state: HealthState = HealthState.HEALTHY
    consecutive_failures: int = 0
    last_error: str = ""
    last_reason: str = ""
    last_checked_at: float = 0.0
    cooldown_until: float = 0.0
    latency_ms: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "state": self.state.value,
            "consecutive_failures": self.consecutive_failures,
            "last_error": self.last_error,
            "last_reason": self.last_reason,
            "last_checked_at": self.last_checked_at,
            "cooldown_until": self.cooldown_until,
            "latency_ms": self.latency_ms,
        }


def is_retryable_provider_error(exc: BaseException) -> bool:
    """Return True when failover should advance to the next provider in the chain."""
    if isinstance(exc, (PartialModelStreamError, PermissionError, ValueError, TypeError)):
        return False
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return True
    reason, _ = extract_error_rest_info(exc)
    return reason in _RETRYABLE_REASONS


class ProviderHealthMonitor:
    """Tracks provider health states, cooldown windows, and active probes."""

    def __init__(
        self,
        *,
        policy: HealthPolicySchema | None = None,
        rests: SharedProviderRestRegistry | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._policy = policy or HealthPolicySchema()
        self._rests = rests or SharedProviderRestRegistry()
        self._records: dict[str, ProviderHealthRecord] = {}

    @property
    def policy(self) -> HealthPolicySchema:
        return self._policy

    @property
    def rests(self) -> SharedProviderRestRegistry:
        return self._rests

    def _get_or_create_locked(self, provider_id: str) -> ProviderHealthRecord:
        pid = str(provider_id or "").strip().lower()
        rec = self._records.get(pid)
        if rec is None:
            rec = ProviderHealthRecord(provider_id=pid)
            self._records[pid] = rec
        return rec

    def _refresh_state_locked(self, rec: ProviderHealthRecord, ts: float) -> None:
        rest_entry = self._rests.is_resting(rec.provider_id, now=ts)
        if rest_entry is not None and float(rest_entry["until"]) > rec.cooldown_until:
            rec.cooldown_until = float(rest_entry["until"])
            rec.state = HealthState.UNHEALTHY
        if rec.state == HealthState.UNHEALTHY and rec.cooldown_until > 0.0 and ts >= rec.cooldown_until:
            rec.state = HealthState.HALF_OPEN

    def get_record(self, provider_id: str, *, now: float | None = None) -> ProviderHealthRecord:
        ts = time.time() if now is None else float(now)
        with self._lock:
            rec = self._get_or_create_locked(provider_id)
            self._refresh_state_locked(rec, ts)
            return ProviderHealthRecord(
                provider_id=rec.provider_id,
                state=rec.state,
                consecutive_failures=rec.consecutive_failures,
                last_error=rec.last_error,
                last_reason=rec.last_reason,
                last_checked_at=rec.last_checked_at,
                cooldown_until=rec.cooldown_until,
                latency_ms=rec.latency_ms,
            )

    def is_available(self, provider_id: str, *, now: float | None = None) -> bool:
        """Return True if the provider may be attempted (HEALTHY, DEGRADED, or HALF_OPEN)."""
        ts = time.time() if now is None else float(now)
        with self._lock:
            rec = self._get_or_create_locked(provider_id)
            self._refresh_state_locked(rec, ts)
            return rec.state != HealthState.UNHEALTHY

    def record_success(
        self,
        provider_id: str,
        *,
        latency_ms: float | None = None,
        now: float | None = None,
    ) -> ProviderHealthRecord:
        ts = time.time() if now is None else float(now)
        with self._lock:
            rec = self._get_or_create_locked(provider_id)
            rec.state = HealthState.HEALTHY
            rec.consecutive_failures = 0
            rec.last_error = ""
            rec.last_reason = ""
            rec.last_checked_at = ts
            rec.cooldown_until = 0.0
            if latency_ms is not None:
                rec.latency_ms = float(latency_ms)
            self._rests.clear_rest(rec.provider_id)
            return self.get_record(rec.provider_id, now=ts)

    def record_failure(
        self,
        provider_id: str,
        error: BaseException | str,
        *,
        status_code: int | None = None,
        reset_at: float | None = None,
        now: float | None = None,
    ) -> ProviderHealthRecord:
        ts = time.time() if now is None else float(now)
        if isinstance(error, BaseException):
            reason, extracted_reset = extract_error_rest_info(error, now=ts)
            err_text = str(error)[:240]
            if reset_at is None:
                reset_at = extracted_reset
        else:
            err_text = str(error)[:240]
            reason = classify_provider_error(err_text, status_code=status_code)

        with self._lock:
            rec = self._get_or_create_locked(provider_id)
            rec.consecutive_failures += 1
            rec.last_error = err_text
            rec.last_reason = reason.value
            rec.last_checked_at = ts

            should_trip = (
                reason in _IMMEDIATE_UNHEALTHY_REASONS
                or rec.consecutive_failures >= self._policy.unhealthy_threshold
            )
            if should_trip:
                rec.state = HealthState.UNHEALTHY
                exponent = max(0, rec.consecutive_failures - self._policy.unhealthy_threshold)
                backoff = min(self._policy.cooldown_s * (2**exponent), self._policy.max_cooldown_s)
                until = float(reset_at) if (reset_at is not None and reset_at > ts) else (ts + backoff)
                rec.cooldown_until = until
                self._rests.mark_resting(rec.provider_id, reason, reset_at=until, now=ts)
            else:
                rec.state = HealthState.DEGRADED
            return self.get_record(rec.provider_id, now=ts)

    def probe(
        self,
        provider_id: str,
        probe_fn: Callable[[], bool],
        *,
        now: float | None = None,
    ) -> ProviderHealthRecord:
        """Execute an active health check callback and update provider health."""
        started = time.monotonic()
        ts = time.time() if now is None else float(now)
        try:
            ok = bool(probe_fn())
        except (OSError, TimeoutError, ConnectionError, RuntimeError, ValueError) as exc:
            logger.debug("Provider health probe failed for %s: %s", provider_id, exc)
            return self.record_failure(provider_id, exc, now=ts)
        elapsed_ms = (time.monotonic() - started) * 1000.0
        if ok:
            return self.record_success(provider_id, latency_ms=elapsed_ms, now=ts)
        return self.record_failure(provider_id, "health probe returned unhealthy", status_code=503, now=ts)

    def snapshot(self, *, now: float | None = None) -> dict[str, dict[str, Any]]:
        ts = time.time() if now is None else float(now)
        with self._lock:
            out: dict[str, dict[str, Any]] = {}
            for pid, rec in sorted(self._records.items()):
                self._refresh_state_locked(rec, ts)
                out[pid] = rec.to_dict()
            return out
