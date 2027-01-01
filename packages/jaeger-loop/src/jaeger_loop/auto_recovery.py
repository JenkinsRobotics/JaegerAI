"""Bounded per-provider-call transient auto-recovery ladder for Jaeger AgentLoop.

CRITICAL SAFETY INVARIANT:
  This ladder wraps ONLY a single LLM provider call inside a step — NEVER the
  whole turn. If earlier steps already executed tools, those tool results stay
  committed in ``ctx.messages`` and are NEVER re-executed. Furthermore, if any
  assistant answer token has already streamed during the failed provider call,
  the ladder refuses to retry so delivered text is never duplicated.

Only transient transport/provider failures enter the ladder (5xx, 529
overloaded, 429 rate limit, connect/read timeouts). Deterministic errors (auth,
billing, invalid request, context overflow, policy) re-raise immediately.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import math
import os
import random
import re
import threading
import time
from typing import Any, Callable, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")

DEFAULT_AUTO_RECOVERY_CYCLES = 5
ENV_AUTO_RECOVERY_CYCLES = "JAEGER_AUTO_RECOVERY_CYCLES"

_SCHEDULE_BASE_SECONDS: tuple[float, ...] = (15.0, 30.0, 60.0, 60.0, 60.0)
_RETRY_AFTER_CAP_S = 120.0
_WAIT_SLICE_S = 0.2

_NON_RETRYABLE_RE = re.compile(
    r"\b(?:400|401|403|404|422|invalid_api_key|authentication|unauthorized|forbidden|"
    r"billing|insufficient_quota|content_policy|context_length_exceeded|"
    r"maximum\s+context\s+length|invalid_request_error|model_not_found|bad\s+request)\b",
    re.IGNORECASE,
)
_TRANSIENT_RE = re.compile(
    r"\b(?:429|500|502|503|504|529|overloaded|rate[\s_-]?limit|too\s+many\s+requests|"
    r"service\s+unavailable|temporarily\s+unavailable|bad\s+gateway|gateway\s+timeout|"
    r"timed?\s+out|timeout|connection\s+reset|connection\s+refused|connection\s+aborted|"
    r"remote\s+disconnected|eof\s+occurred|try\s+again\s+later)\b",
    re.IGNORECASE,
)
_RETRY_AFTER_RE = re.compile(r"retry[-_\s]?after\s*[:=]\s*(\d+(?:\.\d+)?)", re.IGNORECASE)


class RecoveryInterruptedError(RuntimeError):
    """Raised when the user stops or steers a turn while waiting in auto-recovery."""


@dataclass(frozen=True)
class ClassifiedError:
    transient: bool
    reason: str
    retry_after_s: float | None = None


def resolve_auto_recovery_cycles(cycles: int | None = None) -> int:
    """Resolve non-negative cycle count (0 disables the ladder)."""
    if cycles is not None:
        return max(0, int(cycles))
    raw = os.environ.get(ENV_AUTO_RECOVERY_CYCLES, "").strip()
    if not raw:
        return DEFAULT_AUTO_RECOVERY_CYCLES
    try:
        return max(0, int(raw))
    except ValueError:
        logger.warning("Invalid %s=%r; using default %d", ENV_AUTO_RECOVERY_CYCLES, raw, DEFAULT_AUTO_RECOVERY_CYCLES)
        return DEFAULT_AUTO_RECOVERY_CYCLES


def extract_retry_after_seconds(exc: BaseException) -> float | None:
    """Extract numeric Retry-After seconds from an exception or its response headers."""
    direct = getattr(exc, "retry_after", None)
    if isinstance(direct, (int, float)) and math.isfinite(float(direct)) and float(direct) > 0:
        return min(float(direct), _RETRY_AFTER_CAP_S)
    headers = getattr(exc, "headers", None)
    if headers is None:
        resp = getattr(exc, "response", None)
        headers = getattr(resp, "headers", None) if resp is not None else None
    if headers is not None and hasattr(headers, "get"):
        raw = headers.get("Retry-After") or headers.get("retry-after")
        if raw is not None:
            try:
                val = float(str(raw).strip())
                if math.isfinite(val) and val > 0:
                    return min(val, _RETRY_AFTER_CAP_S)
            except ValueError as err:
                logger.debug("Non-numeric Retry-After header %r: %s", raw, err)
    match = _RETRY_AFTER_RE.search(str(exc))
    if match:
        val = float(match.group(1))
        if math.isfinite(val) and val > 0:
            return min(val, _RETRY_AFTER_CAP_S)
    return None


def classify_provider_error(exc: BaseException) -> ClassifiedError:
    """Classify a provider exception into transient (retryable) vs deterministic."""
    # A provider can distinguish a hard allowance limit from a temporary HTTP 429.
    if getattr(exc, "retryable", None) is False:
        return ClassifiedError(transient=False, reason="provider_non_retryable")
    if isinstance(exc, TypeError):
        # Adapter failures can mention a parameter named "timeout" or a status code.
        return ClassifiedError(transient=False, reason="type_error")
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None) or getattr(exc, "code", None)
    if status is None and exc.__cause__ is not None:
        status = getattr(exc.__cause__, "code", None)
    if status is None:
        resp = getattr(exc, "response", None)
        status = getattr(resp, "status_code", None) or getattr(resp, "status", None) if resp is not None else None

    retry_after = extract_retry_after_seconds(exc)
    if isinstance(status, int):
        if status in (400, 401, 403, 404, 410, 422):
            return ClassifiedError(transient=False, reason=f"http_{status}")
        if status in (429, 500, 502, 503, 504, 529):
            return ClassifiedError(transient=True, reason=f"http_{status}", retry_after_s=retry_after)

    text = f"{type(exc).__name__}: {exc}"
    if _NON_RETRYABLE_RE.search(text):
        return ClassifiedError(transient=False, reason="non_retryable")
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return ClassifiedError(transient=True, reason=type(exc).__name__.lower(), retry_after_s=retry_after)
    if _TRANSIENT_RE.search(text):
        return ClassifiedError(transient=True, reason="transient_provider", retry_after_s=retry_after)
    return ClassifiedError(transient=False, reason="unknown")


def compute_wait_seconds(
    cycle: int,
    *,
    retry_after_s: float | None = None,
    schedule: tuple[float, ...] = _SCHEDULE_BASE_SECONDS,
    jitter_ratio: float = 0.15,
) -> float:
    """Compute bounded wait duration for 1-based recovery cycle."""
    if retry_after_s is not None and math.isfinite(retry_after_s) and retry_after_s > 0:
        return min(retry_after_s, _RETRY_AFTER_CAP_S)
    idx = min(max(0, cycle - 1), len(schedule) - 1)
    base = max(0.0, float(schedule[idx]))
    if jitter_ratio <= 0.0 or base <= 0.0:
        return base
    span = base * min(0.5, float(jitter_ratio))
    return max(0.01, base + random.uniform(-span, span))


def _interruptible_wait(
    wait_s: float,
    *,
    cancel_event: threading.Event | None = None,
    should_interrupt: Callable[[], bool] | None = None,
    on_tick: Callable[[], None] | None = None,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> bool:
    """Wait up to ``wait_s``; returns True if interrupted early, False if wait completed."""
    deadline = time.monotonic() + max(0.0, float(wait_s))
    while True:
        if cancel_event is not None and cancel_event.is_set():
            return True
        if should_interrupt is not None and should_interrupt():
            return True
        if on_tick is not None:
            on_tick()
        remaining = deadline - time.monotonic()
        if remaining <= 0.0:
            return False
        chunk = min(_WAIT_SLICE_S, remaining)
        if cancel_event is not None:
            if cancel_event.wait(chunk):
                return True
        else:
            sleep_fn(chunk)


def invoke_with_auto_recovery(
    call_fn: Callable[[], T],
    *,
    max_cycles: int | None = None,
    has_streamed_output: Callable[[], bool] | None = None,
    reset_stream_flag: Callable[[], None] | None = None,
    cancel_event: threading.Event | None = None,
    should_interrupt: Callable[[], bool] | None = None,
    on_wait: Callable[[dict[str, Any]], None] | None = None,
    on_tick: Callable[[], None] | None = None,
    schedule: tuple[float, ...] = _SCHEDULE_BASE_SECONDS,
    jitter_ratio: float = 0.15,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> T:
    """Invoke a SINGLE provider call with bounded transient auto-recovery."""
    total_cycles = resolve_auto_recovery_cycles(max_cycles)
    used_cycles = 0
    while True:
        if reset_stream_flag is not None:
            reset_stream_flag()
        try:
            return call_fn()
        except Exception as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise
            if should_interrupt is not None and should_interrupt():
                raise
            if has_streamed_output is not None and has_streamed_output():
                raise
            classified = classify_provider_error(exc)
            if not classified.transient or used_cycles >= total_cycles:
                raise
            used_cycles += 1
            wait_s = compute_wait_seconds(
                used_cycles,
                retry_after_s=classified.retry_after_s,
                schedule=schedule,
                jitter_ratio=jitter_ratio,
            )
            notice = (
                f"Provider temporarily unavailable ({classified.reason}) — "
                f"retrying in {wait_s:.0f}s (cycle {used_cycles}/{total_cycles})"
            )
            logger.warning("%s", notice)
            if on_wait is not None:
                on_wait(
                    {
                        "cycle": used_cycles,
                        "total_cycles": total_cycles,
                        "wait_seconds": round(wait_s, 2),
                        "reason": classified.reason,
                        "notice": notice,
                    }
                )
            interrupted = _interruptible_wait(
                wait_s,
                cancel_event=cancel_event,
                should_interrupt=should_interrupt,
                on_tick=on_tick,
                sleep_fn=sleep_fn,
            )
            if interrupted:
                raise RecoveryInterruptedError(
                    f"Interrupted during provider recovery wait (cycle {used_cycles}/{total_cycles})"
                ) from exc


__all__ = [
    "ClassifiedError",
    "DEFAULT_AUTO_RECOVERY_CYCLES",
    "ENV_AUTO_RECOVERY_CYCLES",
    "RecoveryInterruptedError",
    "classify_provider_error",
    "compute_wait_seconds",
    "extract_retry_after_seconds",
    "invoke_with_auto_recovery",
    "resolve_auto_recovery_cycles",
]
