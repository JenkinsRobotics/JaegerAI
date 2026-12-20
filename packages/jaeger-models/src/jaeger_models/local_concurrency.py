"""Interactive-priority concurrency gate for local Ollama (127.0.0.1:11434) calls.

Background routines and subagents share the local runner with live chat. Without a gate,
a burst of background work can occupy every Ollama slot and make interactive chat wait.

Policy (process-wide, thread-safe):
- ``max_slots`` concurrent local Ollama calls in total (default 2, ``JAEGER_OLLAMA_MAX_CONCURRENT``).
- ``reserved_interactive`` slots are kept for interactive chat (default 1,
  ``JAEGER_OLLAMA_RESERVED_INTERACTIVE``), so background work may hold at most
  ``max_slots - reserved_interactive`` slots.
- Background calls also wait while any interactive call is running or waiting, so queued
  background work yields to live chat.
- Interactive calls take any free slot and are never blocked by the background cap.
- Both classes wait at most a bounded time, then raise ``LocalOllamaBusyError``.
- Slots are always released when the call returns or raises.

Callers mark background work with :func:`background_local_calls`; everything else is
treated as interactive.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import os
import threading
import time
from typing import Any, Iterator, Mapping, Sequence

INTERACTIVE = "interactive"
BACKGROUND = "background"

_priority_var: ContextVar[str] = ContextVar("jaeger_local_ollama_priority", default=INTERACTIVE)


class LocalOllamaBusyError(RuntimeError):
    """Raised when a local Ollama slot could not be acquired within the bounded wait."""


def _env_int(name: str, default: int, *, minimum: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        value = int(raw) if raw else default
    except ValueError:
        value = default
    return max(minimum, value)


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name, "").strip()
    try:
        value = float(raw) if raw else default
    except ValueError:
        value = default
    return max(0.0, value)


class LocalOllamaGate:
    """Bounded, interactive-priority slot gate for one local model runner."""

    def __init__(
        self,
        *,
        max_slots: int = 2,
        reserved_interactive: int = 1,
        background_timeout_s: float = 120.0,
        interactive_timeout_s: float = 300.0,
    ) -> None:
        self.max_slots = max(1, int(max_slots))
        self.reserved_interactive = min(max(0, int(reserved_interactive)), self.max_slots - 1) if self.max_slots > 1 else 0
        self.background_timeout_s = float(background_timeout_s)
        self.interactive_timeout_s = float(interactive_timeout_s)
        self._cond = threading.Condition()
        self._interactive_active = 0
        self._background_active = 0
        self._interactive_waiting = 0

    @classmethod
    def from_env(cls) -> "LocalOllamaGate":
        return cls(
            max_slots=_env_int("JAEGER_OLLAMA_MAX_CONCURRENT", 2, minimum=1),
            reserved_interactive=_env_int("JAEGER_OLLAMA_RESERVED_INTERACTIVE", 1, minimum=0),
            background_timeout_s=_env_float("JAEGER_OLLAMA_BACKGROUND_WAIT_S", 120.0),
            interactive_timeout_s=_env_float("JAEGER_OLLAMA_INTERACTIVE_WAIT_S", 300.0),
        )

    @property
    def background_limit(self) -> int:
        return self.max_slots - self.reserved_interactive

    def _active(self) -> int:
        return self._interactive_active + self._background_active

    def _interactive_can_enter(self) -> bool:
        return self._active() < self.max_slots

    def _background_can_enter(self) -> bool:
        return (
            self._background_active < self.background_limit
            and self._active() < self.max_slots
            and self._interactive_active == 0
            and self._interactive_waiting == 0
        )

    def acquire(self, priority: str = INTERACTIVE, *, timeout_s: float | None = None) -> str:
        background = priority == BACKGROUND
        limit = timeout_s if timeout_s is not None else (
            self.background_timeout_s if background else self.interactive_timeout_s
        )
        deadline = time.monotonic() + max(0.0, float(limit))
        with self._cond:
            if background:
                while not self._background_can_enter():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise LocalOllamaBusyError(
                            "Local Ollama is busy with interactive or other background work; "
                            "background call deferred."
                        )
                    self._cond.wait(remaining)
                self._background_active += 1
                return BACKGROUND
            self._interactive_waiting += 1
            try:
                while not self._interactive_can_enter():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise LocalOllamaBusyError("Local Ollama slots stayed busy; interactive call timed out.")
                    self._cond.wait(remaining)
            finally:
                self._interactive_waiting -= 1
                self._cond.notify_all()
            self._interactive_active += 1
            return INTERACTIVE

    def release(self, priority: str) -> None:
        with self._cond:
            if priority == BACKGROUND:
                self._background_active = max(0, self._background_active - 1)
            else:
                self._interactive_active = max(0, self._interactive_active - 1)
            self._cond.notify_all()

    @contextmanager
    def slot(self, priority: str | None = None, *, timeout_s: float | None = None) -> Iterator[str]:
        prio = priority or current_local_priority()
        held = self.acquire(prio, timeout_s=timeout_s)
        try:
            yield held
        finally:
            self.release(held)

    def snapshot(self) -> dict[str, int]:
        with self._cond:
            return {
                "max_slots": self.max_slots,
                "reserved_interactive": self.reserved_interactive,
                "background_limit": self.background_limit,
                "interactive_active": self._interactive_active,
                "background_active": self._background_active,
                "interactive_waiting": self._interactive_waiting,
            }


_gate_lock = threading.Lock()
_gate: LocalOllamaGate | None = None


def shared_local_ollama_gate() -> LocalOllamaGate:
    global _gate
    with _gate_lock:
        if _gate is None:
            _gate = LocalOllamaGate.from_env()
        return _gate


def current_local_priority() -> str:
    return _priority_var.get()


@contextmanager
def background_local_calls() -> Iterator[None]:
    """Mark local model calls made in this context as background (routines, subagents)."""
    token = _priority_var.set(BACKGROUND)
    try:
        yield
    finally:
        _priority_var.reset(token)


def mark_background_local_model(model: Any) -> Any:
    """Mark a ModelPort so its complete() calls count as background local-runner work.

    Binds a delegating complete on the instance instead of wrapping it, so type checks
    such as isinstance(model, PreflightGuardedModel) keep working. Falls back to a
    wrapper only if the instance does not accept attributes.
    """
    if model is None or getattr(model, "_jaeger_background_local", False):
        return model
    original = getattr(model, "complete", None)
    if not callable(original):
        return model

    def complete(messages: Sequence[Mapping[str, Any]], **kwargs: Any) -> Any:
        with background_local_calls():
            return original(messages, **kwargs)

    try:
        model.complete = complete
        model._jaeger_background_local = True
    except (AttributeError, TypeError):
        return BackgroundLocalModel(model)
    return model


class BackgroundLocalModel:
    """Fallback ModelPort wrapper marking complete() as background work."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self._jaeger_background_local = True

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)

    @property
    def name(self) -> str:
        return getattr(self._inner, "name", "background_local")

    def complete(self, messages: Sequence[Mapping[str, Any]], **kwargs: Any) -> Any:
        with background_local_calls():
            return self._inner.complete(messages, **kwargs)


__all__ = [
    "BACKGROUND",
    "INTERACTIVE",
    "BackgroundLocalModel",
    "LocalOllamaBusyError",
    "LocalOllamaGate",
    "background_local_calls",
    "current_local_priority",
    "mark_background_local_model",
    "shared_local_ollama_gate",
]
