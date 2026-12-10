"""Awake-aware TurnLivenessWatchdog for Jaeger AgentLoop.

Detects turns that silently wedge mid-flight (hung provider socket, stalled
tool subprocess) and aborts them cleanly under a lock-verified
``(generation, activity_ts)`` snapshot — while ignoring host sleep time via
``AwakeIdleMeter`` (macOS ``CLOCK_UPTIME_RAW`` pauses during system sleep).
"""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from typing import Callable, NamedTuple

logger = logging.getLogger(__name__)

DEFAULT_TURN_LIVENESS_TIMEOUT_S = 600.0
DEFAULT_TURN_LIVENESS_POLL_S = 15.0
MIN_TURN_LIVENESS_POLL_S = 0.01

ENV_TURN_LIVENESS_TIMEOUT_S = "JAEGER_TURN_LIVENESS_TIMEOUT_S"
ENV_TURN_LIVENESS_POLL_S = "JAEGER_TURN_LIVENESS_POLL_S"


def read_awake_clock() -> float:
    """Return monotonic seconds elapsed while the host was awake (excludes macOS sleep)."""
    uptime_clk = getattr(time, "CLOCK_UPTIME_RAW", None)
    if uptime_clk is not None:
        try:
            return float(time.clock_gettime(uptime_clk))
        except OSError as exc:
            logger.debug("CLOCK_UPTIME_RAW unavailable, falling back to monotonic: %s", exc)
    return float(time.monotonic())


class AwakeIdleMeter:
    """Measure awake-only idle seconds between activity touches."""

    def __init__(self, *, awake_clock: Callable[[], float] = read_awake_clock) -> None:
        self._awake_clock = awake_clock
        self._last_awake = self._awake_clock()

    def touch(self) -> float:
        now = self._awake_clock()
        self._last_awake = now
        return now

    def idle_seconds(self) -> float:
        return max(0.0, self._awake_clock() - self._last_awake)


class ActivitySnapshot(NamedTuple):
    """Observation revalidated under ``activity_lock`` before committing an abort."""

    generation: int
    activity_ts: float
    awake_idle_s: float


def _parse_finite_seconds(raw: str | None, *, default: float, name: str) -> float:
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        logger.warning("Invalid %s=%r; falling back to %.1fs", name, raw, default)
        return default
    if not math.isfinite(value):
        logger.warning("Non-finite %s=%r; falling back to %.1fs", name, raw, default)
        return default
    return value


def resolve_turn_liveness_settings(
    *,
    timeout_s: float | None = None,
    poll_s: float | None = None,
) -> tuple[float | None, float]:
    """Resolve ``(timeout_s, poll_s)``; ``timeout_s <= 0`` disables the watchdog (``None``)."""
    resolved_timeout = (
        _parse_finite_seconds(
            os.environ.get(ENV_TURN_LIVENESS_TIMEOUT_S),
            default=DEFAULT_TURN_LIVENESS_TIMEOUT_S,
            name=ENV_TURN_LIVENESS_TIMEOUT_S,
        )
        if timeout_s is None
        else _parse_finite_seconds(str(timeout_s), default=DEFAULT_TURN_LIVENESS_TIMEOUT_S, name="timeout_s")
    )
    resolved_poll = (
        _parse_finite_seconds(
            os.environ.get(ENV_TURN_LIVENESS_POLL_S),
            default=DEFAULT_TURN_LIVENESS_POLL_S,
            name=ENV_TURN_LIVENESS_POLL_S,
        )
        if poll_s is None
        else _parse_finite_seconds(str(poll_s), default=DEFAULT_TURN_LIVENESS_POLL_S, name="poll_s")
    )
    if resolved_poll <= 0:
        resolved_poll = DEFAULT_TURN_LIVENESS_POLL_S
    if resolved_timeout <= 0:
        return None, max(MIN_TURN_LIVENESS_POLL_S, resolved_poll)
    return resolved_timeout, max(MIN_TURN_LIVENESS_POLL_S, resolved_poll)


class TurnLivenessWatchdog:
    """Background daemon watcher that aborts silently stalled turns safely."""

    def __init__(
        self,
        *,
        session_id: str,
        timeout_s: float,
        poll_s: float = DEFAULT_TURN_LIVENESS_POLL_S,
        generation: int = 1,
        on_timeout: Callable[[ActivitySnapshot, str], None],
        awake_clock: Callable[[], float] = read_awake_clock,
    ) -> None:
        self._session_id = session_id
        self._timeout_s = max(0.02, float(timeout_s))
        self._poll_s = max(MIN_TURN_LIVENESS_POLL_S, float(poll_s))
        self._on_timeout = on_timeout
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._meter = AwakeIdleMeter(awake_clock=awake_clock)
        self._generation = max(1, int(generation))
        self._activity_ts = self._meter.touch()
        self._active = True
        self._fired = False
        self._thread: threading.Thread | None = None

    @property
    def fired(self) -> bool:
        with self._lock:
            return self._fired

    def touch(self, *, label: str = "") -> float:
        """Stamp fresh awake activity so an active turn is never aborted."""
        with self._lock:
            self._activity_ts = self._meter.touch()
            return self._activity_ts

    def start(self) -> TurnLivenessWatchdog:
        with self._lock:
            if self._thread is not None or not self._active:
                return self
            thread = threading.Thread(
                target=self._watch_loop,
                name=f"jaeger-turn-liveness-{self._session_id[:16]}",
                daemon=True,
            )
            self._thread = thread
        thread.start()
        return self

    def stop(self) -> None:
        """Deactivate the watchdog cleanly when a turn ends."""
        with self._lock:
            self._active = False
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=1.0)

    def _check_once(self) -> tuple[ActivitySnapshot, str] | None:
        with self._lock:
            if not self._active or self._fired:
                return None
            idle_s = self._meter.idle_seconds()
            if idle_s < self._timeout_s:
                return None
            # Revalidated under the exact same lock as touch(): safe to commit abort.
            snap = ActivitySnapshot(
                generation=self._generation,
                activity_ts=self._activity_ts,
                awake_idle_s=idle_s,
            )
            self._fired = True
            self._active = False
            reason = (
                f"Turn stalled with no awake activity for {idle_s:.1f}s "
                f"(limit {self._timeout_s:.1f}s, generation={self._generation})"
            )
            return snap, reason

    def _watch_loop(self) -> None:
        while not self._stop.is_set():
            triggered = self._check_once()
            if triggered is not None:
                snap, reason = triggered
                logger.warning("TurnLivenessWatchdog firing for session=%s: %s", self._session_id, reason)
                try:
                    self._on_timeout(snap, reason)
                except Exception:
                    logger.exception("TurnLivenessWatchdog callback failed for session=%s", self._session_id)
                return
            self._stop.wait(min(self._poll_s, max(MIN_TURN_LIVENESS_POLL_S, self._timeout_s / 3.0)))


__all__ = [
    "ActivitySnapshot",
    "AwakeIdleMeter",
    "DEFAULT_TURN_LIVENESS_POLL_S",
    "DEFAULT_TURN_LIVENESS_TIMEOUT_S",
    "ENV_TURN_LIVENESS_POLL_S",
    "ENV_TURN_LIVENESS_TIMEOUT_S",
    "TurnLivenessWatchdog",
    "read_awake_clock",
    "resolve_turn_liveness_settings",
]
