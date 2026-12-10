"""Startup-liveness watchdog for Jaeger Gateway (Hermes-grade boot deadlock guard).

Armed immediately after acquiring the state-directory single-owner lock and
disarmed once the aiohttp API/UI listeners are bound and serving. If Gateway
startup deadlocks before the event loop is live, this stdlib-only daemon thread:
  1. Dumps all-thread Python stacks via ``faulthandler`` to
     ``<state_dir>/logs/gateway-startup-watchdog.log``;
  2. Writes a compact JSON forensic footer;
  3. Hard-exits with ``SERVICE_RESTART_EXIT_CODE = 75`` (via injectable
     ``exit_fn`` for tests) so a service supervisor can respawn cleanly.

Slow-but-alive startups are protected via explicit phase progress leases
(``report_progress``) and capped process-CPU progress extensions.
"""

from __future__ import annotations

import faulthandler
import json
import logging
import math
import os
from pathlib import Path
import threading
import time
from typing import Callable

logger = logging.getLogger(__name__)

DEFAULT_STARTUP_WATCHDOG_TIMEOUT_S = 180.0
MIN_STARTUP_WATCHDOG_TIMEOUT_S = 30.0
SERVICE_RESTART_EXIT_CODE = 75

ENV_STARTUP_WATCHDOG = "JAEGER_STARTUP_WATCHDOG"
ENV_STARTUP_WATCHDOG_TIMEOUT_S = "JAEGER_STARTUP_WATCHDOG_TIMEOUT_S"

_FALSEY = frozenset({"0", "false", "no", "off"})
_MAX_LEASE_S = 600.0
_MAX_CPU_EXTENSIONS = 3
_CPU_PROGRESS_MIN_S = 1.0
_POLL_SLICE_S = 2.0
_FIRE_ESCORT_TIMEOUT_S = 10.0

_STATE_ARMED = "armed"
_STATE_DISARMED = "disarmed"
_STATE_FIRING = "firing"


def startup_watchdog_disabled() -> bool:
    """True when ``JAEGER_STARTUP_WATCHDOG`` explicitly disables the watchdog."""
    return os.environ.get(ENV_STARTUP_WATCHDOG, "").strip().lower() in _FALSEY


def resolve_startup_watchdog_timeout(raw: str | None = None) -> float:
    """Resolve finite timeout in seconds; invalid/NaN/Inf values fall back safely."""
    text = (os.environ.get(ENV_STARTUP_WATCHDOG_TIMEOUT_S, "") if raw is None else raw).strip()
    if not text:
        return DEFAULT_STARTUP_WATCHDOG_TIMEOUT_S
    try:
        parsed = float(text)
    except ValueError:
        logger.warning("Invalid %s=%r; using default %.1fs", ENV_STARTUP_WATCHDOG_TIMEOUT_S, text, DEFAULT_STARTUP_WATCHDOG_TIMEOUT_S)
        return DEFAULT_STARTUP_WATCHDOG_TIMEOUT_S
    if not math.isfinite(parsed) or parsed <= 0:
        logger.warning("Non-finite/non-positive %s=%r; using default %.1fs", ENV_STARTUP_WATCHDOG_TIMEOUT_S, text, DEFAULT_STARTUP_WATCHDOG_TIMEOUT_S)
        return DEFAULT_STARTUP_WATCHDOG_TIMEOUT_S
    return max(MIN_STARTUP_WATCHDOG_TIMEOUT_S, parsed)


class StartupWatchdogHandle:
    """Atomic, race-safe startup watchdog bound to a single Gateway boot."""

    def __init__(
        self,
        *,
        state_dir: Path,
        timeout_s: float,
        poll_slice_s: float = _POLL_SLICE_S,
        clock: Callable[[], float] = time.monotonic,
        cpu_clock: Callable[[], float] = time.process_time,
        exit_fn: Callable[[int], None] = os._exit,
        escort_timeout_s: float = _FIRE_ESCORT_TIMEOUT_S,
    ) -> None:
        self._state_dir = Path(state_dir).expanduser().resolve()
        self._timeout_s = max(0.05, float(timeout_s))
        self._poll_slice_s = max(0.01, float(poll_slice_s))
        self._clock = clock
        self._cpu_clock = cpu_clock
        self._exit_fn = exit_fn
        self._escort_timeout_s = max(0.1, float(escort_timeout_s))

        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._state = _STATE_ARMED
        self._phase = "init"
        self._started_at = self._clock()
        self._deadline = self._started_at + self._timeout_s
        self._last_cpu = self._cpu_clock()
        self._cpu_extensions_used = 0
        self._thread: threading.Thread | None = None

    @property
    def dump_path(self) -> Path:
        return self._state_dir / "logs" / "gateway-startup-watchdog.log"

    @property
    def state(self) -> str:
        with self._lock:
            return self._state

    @property
    def phase(self) -> str:
        with self._lock:
            return self._phase

    def start(self) -> StartupWatchdogHandle:
        with self._lock:
            if self._thread is not None or self._state != _STATE_ARMED:
                return self
            thread = threading.Thread(
                target=self._watch_loop,
                name="jaeger-startup-watchdog",
                daemon=True,
            )
            self._thread = thread
        thread.start()
        return self

    def report_progress(self, phase: str, *, lease_s: float | None = None) -> bool:
        """Renew startup deadline for an active phase. Returns False if no longer armed."""
        extension = self._timeout_s if lease_s is None else min(_MAX_LEASE_S, max(0.05, float(lease_s)))
        with self._lock:
            if self._state != _STATE_ARMED:
                return False
            self._phase = str(phase or self._phase)
            self._deadline = max(self._deadline, self._clock() + extension)
            self._last_cpu = self._cpu_clock()
            return True

    def disarm(self, *, reason: str = "ready") -> bool:
        """Atomically disarm the watchdog. Returns False if firing already won."""
        with self._lock:
            if self._state != _STATE_ARMED:
                return False
            self._state = _STATE_DISARMED
            self._phase = reason
        self._stop.set()
        return True

    def _watch_loop(self) -> None:
        while not self._stop.is_set():
            should_fire = False
            phase_snapshot = ""
            elapsed_s = 0.0
            with self._lock:
                if self._state != _STATE_ARMED:
                    return
                now = self._clock()
                remaining = self._deadline - now
                if remaining <= 0.0:
                    cpu_now = self._cpu_clock()
                    cpu_delta = cpu_now - self._last_cpu
                    if cpu_delta >= _CPU_PROGRESS_MIN_S and self._cpu_extensions_used < _MAX_CPU_EXTENSIONS:
                        self._cpu_extensions_used += 1
                        self._last_cpu = cpu_now
                        self._deadline = now + self._timeout_s
                        remaining = self._timeout_s
                    else:
                        self._state = _STATE_FIRING
                        phase_snapshot = self._phase
                        elapsed_s = now - self._started_at
                        should_fire = True
            if should_fire:
                self._fire(phase=phase_snapshot, elapsed_s=elapsed_s)
                return
            self._stop.wait(min(self._poll_slice_s, max(0.01, remaining)))

    def _write_forensics(self, *, phase: str, elapsed_s: float) -> None:
        try:
            self.dump_path.parent.mkdir(parents=True, exist_ok=True)
            with self.dump_path.open("a", encoding="utf-8") as fh:
                header = json.dumps(
                    {
                        "event": "startup_watchdog_fired",
                        "pid": os.getpid(),
                        "phase": phase,
                        "elapsed_s": round(elapsed_s, 3),
                        "timestamp": round(time.time(), 3),
                        "exit_code": SERVICE_RESTART_EXIT_CODE,
                    },
                    ensure_ascii=False,
                )
                fh.write(f"\n=== {header} ===\n")
                faulthandler.dump_traceback(file=fh, all_threads=True)
                fh.flush()
        except OSError as exc:
            logger.error("Startup watchdog failed to write dump at %s: %s", self.dump_path, exc)

    def _fire(self, *, phase: str, elapsed_s: float) -> None:
        escort_done = threading.Event()

        def _escort() -> None:
            if not escort_done.wait(self._escort_timeout_s):
                self._exit_fn(SERVICE_RESTART_EXIT_CODE)

        escort_thread = threading.Thread(target=_escort, name="jaeger-startup-watchdog-escort", daemon=True)
        escort_thread.start()
        try:
            self._write_forensics(phase=phase, elapsed_s=elapsed_s)
        finally:
            escort_done.set()
            self._exit_fn(SERVICE_RESTART_EXIT_CODE)


def arm_startup_watchdog(
    *,
    state_dir: Path,
    timeout_s: float | None = None,
    exit_fn: Callable[[int], None] = os._exit,
) -> StartupWatchdogHandle | None:
    """Arm and start a boot watchdog unless disabled via ``JAEGER_STARTUP_WATCHDOG=0``."""
    if startup_watchdog_disabled():
        return None
    resolved = resolve_startup_watchdog_timeout() if timeout_s is None else max(0.05, float(timeout_s))
    return StartupWatchdogHandle(state_dir=state_dir, timeout_s=resolved, exit_fn=exit_fn).start()


__all__ = [
    "DEFAULT_STARTUP_WATCHDOG_TIMEOUT_S",
    "ENV_STARTUP_WATCHDOG",
    "ENV_STARTUP_WATCHDOG_TIMEOUT_S",
    "MIN_STARTUP_WATCHDOG_TIMEOUT_S",
    "SERVICE_RESTART_EXIT_CODE",
    "StartupWatchdogHandle",
    "arm_startup_watchdog",
    "resolve_startup_watchdog_timeout",
    "startup_watchdog_disabled",
]
