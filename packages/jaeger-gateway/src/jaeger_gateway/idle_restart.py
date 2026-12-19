"""P1-2 / M4: drain-before-restart controller for the gateway.

Tracks active work in three categories (turn, subagent, notice).
request_restart() stops admitting new work, waits for all active work to
finish (or a drain timeout), and only then reports the gateway ready to exit.
cancel_restart() aborts a drain and resumes accepting work. Thread-safe and
asyncio-friendly (waiters are woken across threads via the event loop). Stdlib only.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import threading
import time
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field
from typing import Any, Literal

RestartState = Literal["running", "draining", "ready"]
WorkKind = Literal["turn", "subagent", "notice"]
WORK_KINDS: tuple[str, ...] = ("turn", "subagent", "notice")

OnReady = Callable[[], "Awaitable[Any] | Any"]


@dataclass
class RestartDrainResult:
    drained: bool
    timed_out: bool
    reason: str
    elapsed_seconds: float
    remaining_ids: dict[str, list[str]] = field(default_factory=dict)


class IdleRestartController:
    def __init__(self, *, poll_interval_seconds: float = 0.05) -> None:
        self._lock = threading.RLock()
        self._state: RestartState = "running"
        self._active: dict[str, set[str]] = {k: set() for k in WORK_KINDS}
        self._reason = ""
        self._poll = max(0.005, float(poll_interval_seconds))
        self._waiters: list[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = []
        self._restart_in_progress = False

    # -- state -------------------------------------------------------------
    @property
    def state(self) -> RestartState:
        with self._lock:
            return self._state

    @property
    def is_accepting_work(self) -> bool:
        with self._lock:
            return self._state == "running"

    def _check_kind(self, kind: str) -> None:
        if kind not in self._active:
            raise ValueError(f"unknown work kind {kind!r}; expected one of {WORK_KINDS}")

    def _remaining_locked(self) -> dict[str, list[str]]:
        return {k: sorted(v) for k, v in self._active.items()}

    def _active_total_locked(self) -> int:
        return sum(len(v) for v in self._active.values())

    def _notify(self) -> None:
        with self._lock:
            waiters, self._waiters = self._waiters, []
        for loop, event in waiters:
            try:
                loop.call_soon_threadsafe(event.set)
            except RuntimeError:
                closed = True  # loop closed; waiter can no longer be woken
                del closed

    # -- work tracking -----------------------------------------------------
    def begin_work(self, kind: str, work_id: str, *, allow_while_draining: bool = False) -> None:
        self._check_kind(kind)
        with self._lock:
            if self._state != "running" and not allow_while_draining:
                raise RuntimeError(f"gateway is {self._state}; not accepting new {kind} work")
            self._active[kind].add(str(work_id))

    def end_work(self, kind: str, work_id: str) -> bool:
        self._check_kind(kind)
        with self._lock:
            existed = str(work_id) in self._active[kind]
            self._active[kind].discard(str(work_id))
        self._notify()
        return existed

    @contextlib.contextmanager
    def track(self, kind: str, work_id: str, *, allow_while_draining: bool = False) -> Iterator[None]:
        self.begin_work(kind, work_id, allow_while_draining=allow_while_draining)
        try:
            yield
        finally:
            self.end_work(kind, work_id)

    def active_count(self) -> int:
        with self._lock:
            return self._active_total_locked()

    # -- restart -----------------------------------------------------------
    async def _wait_idle(self, deadline: float) -> bool:
        loop = asyncio.get_running_loop()
        while True:
            event = asyncio.Event()
            with self._lock:
                if self._active_total_locked() == 0:
                    return True
                if self._state != "draining":
                    return False  # cancelled
                self._waiters.append((loop, event))
            remaining = deadline - loop.time()
            if remaining <= 0:
                return self.active_count() == 0
            with contextlib.suppress(asyncio.TimeoutError):  # poll tick; loop re-checks state
                await asyncio.wait_for(event.wait(), timeout=min(remaining, self._poll))

    async def request_restart(
        self,
        *,
        reason: str = "requested",
        drain_timeout_seconds: float = 30.0,
        on_ready: OnReady | None = None,
    ) -> RestartDrainResult:
        started = time.monotonic()
        loop = asyncio.get_running_loop()
        with self._lock:
            if self._state == "ready":
                return RestartDrainResult(True, False, reason, 0.0, self._remaining_locked())
            if self._restart_in_progress:
                raise RuntimeError("a restart drain is already in progress")
            self._restart_in_progress = True
            self._state = "draining"
            self._reason = reason
        self._notify()
        try:
            drained = await self._wait_idle(loop.time() + max(0.0, float(drain_timeout_seconds)))
            with self._lock:
                cancelled = self._state != "draining"
                if drained and not cancelled:
                    self._state = "ready"
                remaining = self._remaining_locked()
            elapsed = time.monotonic() - started
            if cancelled:
                return RestartDrainResult(False, False, f"{reason}: cancelled", elapsed, remaining)
            if not drained:
                return RestartDrainResult(False, True, reason, elapsed, remaining)
            if on_ready is not None:
                result = on_ready()
                if inspect.isawaitable(result):
                    await result
            return RestartDrainResult(True, False, reason, time.monotonic() - started, remaining)
        finally:
            with self._lock:
                self._restart_in_progress = False

    def cancel_restart(self) -> bool:
        with self._lock:
            if self._state != "draining":
                return False
            self._state = "running"
        self._notify()
        return True

    def status(self) -> dict[str, Any]:
        with self._lock:
            remaining = self._remaining_locked()
            return {
                "state": self._state,
                "accepting_work": self._state == "running",
                "reason": self._reason,
                "active": remaining,
                "active_counts": {k: len(v) for k, v in remaining.items()},
                "active_total": sum(len(v) for v in remaining.values()),
            }
