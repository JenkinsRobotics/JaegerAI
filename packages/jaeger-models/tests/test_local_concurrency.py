"""Local Ollama interactive-priority concurrency gate."""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest

from jaeger_models import local_concurrency as lc
from jaeger_models.local_concurrency import (
    BACKGROUND,
    LocalOllamaBusyError,
    LocalOllamaGate,
    background_local_calls,
    current_local_priority,
    mark_background_local_model,
)
from jaeger_models.providers import OllamaModel


def _wait_until(pred, timeout: float = 2.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.005)
    return pred()


def test_background_is_bounded_and_cannot_take_reserved_slot() -> None:
    gate = LocalOllamaGate(max_slots=2, reserved_interactive=1)
    assert gate.background_limit == 1
    assert gate.acquire(BACKGROUND) == BACKGROUND
    # Second background call cannot take the slot reserved for interactive chat.
    with pytest.raises(LocalOllamaBusyError):
        gate.acquire(BACKGROUND, timeout_s=0.05)
    assert gate.snapshot()["background_active"] == 1
    gate.release(BACKGROUND)
    assert gate.snapshot()["background_active"] == 0


def test_interactive_acquires_immediately_while_background_runs_and_waits() -> None:
    gate = LocalOllamaGate(max_slots=2, reserved_interactive=1)
    gate.acquire(BACKGROUND)
    started = time.monotonic()
    assert gate.acquire("interactive", timeout_s=1.0) == "interactive"
    assert time.monotonic() - started < 0.5
    assert gate.snapshot()["interactive_active"] == 1

    # A queued background call must not start while interactive chat is active.
    result: dict[str, Any] = {}

    def bg() -> None:
        try:
            gate.acquire(BACKGROUND, timeout_s=0.2)
            result["acquired"] = True
            gate.release(BACKGROUND)
        except LocalOllamaBusyError:
            result["acquired"] = False

    t = threading.Thread(target=bg)
    t.start()
    t.join(2)
    assert result["acquired"] is False
    gate.release("interactive")
    gate.release(BACKGROUND)


def test_waiting_interactive_gets_next_freed_slot_before_background() -> None:
    gate = LocalOllamaGate(max_slots=2, reserved_interactive=1)
    gate.acquire(BACKGROUND)  # background slot
    gate.acquire("interactive")  # reserved slot; runner now full
    order: list[str] = []

    def interactive() -> None:
        gate.acquire("interactive", timeout_s=3)
        order.append("interactive")

    def background() -> None:
        try:
            gate.acquire(BACKGROUND, timeout_s=0.3)
            order.append("background")
            gate.release(BACKGROUND)
        except LocalOllamaBusyError:
            order.append("background_deferred")

    ti = threading.Thread(target=interactive)
    ti.start()
    assert _wait_until(lambda: gate.snapshot()["interactive_waiting"] == 1)
    tb = threading.Thread(target=background)
    tb.start()
    gate.release(BACKGROUND)
    ti.join(3)
    tb.join(3)
    assert order[0] == "interactive"
    assert "background" not in order
    gate.release("interactive")
    gate.release("interactive")


def test_slots_released_on_success_and_exception() -> None:
    gate = LocalOllamaGate(max_slots=2, reserved_interactive=1)
    with gate.slot("interactive"):
        assert gate.snapshot()["interactive_active"] == 1
    assert gate.snapshot()["interactive_active"] == 0
    with pytest.raises(ValueError):
        with gate.slot(BACKGROUND):
            assert gate.snapshot()["background_active"] == 1
            raise ValueError("boom")
    assert gate.snapshot()["background_active"] == 0


class _Inner:
    name = "inner"
    model_id = "qwen"

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.seen: list[str] = []

    def complete(self, messages, **kwargs):
        self.seen.append(current_local_priority())
        if self.fail:
            raise RuntimeError("provider failed")
        return {"content": "ok"}


def test_background_marker_sets_priority_only_during_call() -> None:
    inner = _Inner()
    wrapped = mark_background_local_model(inner)
    assert wrapped is inner
    assert type(wrapped) is _Inner
    assert mark_background_local_model(wrapped) is wrapped
    assert wrapped.model_id == "qwen"
    assert current_local_priority() == "interactive"
    assert wrapped.complete([]) == {"content": "ok"}
    assert inner.seen == [BACKGROUND]
    assert current_local_priority() == "interactive"
    with background_local_calls():
        assert current_local_priority() == BACKGROUND
    assert current_local_priority() == "interactive"


def test_ollama_local_complete_holds_and_releases_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    gate = LocalOllamaGate(max_slots=2, reserved_interactive=1)
    monkeypatch.setattr(lc, "_gate", gate)
    model = OllamaModel("qwen2.5:7b", base_url="http://127.0.0.1:11434")
    observed: list[dict[str, int]] = []

    def ok_once(self, messages, **kwargs):
        observed.append(gate.snapshot())
        return {"content": "hi"}

    monkeypatch.setattr(OllamaModel, "_complete_once", ok_once)
    assert model.complete([{"role": "user", "content": "hi"}]) == {"content": "hi"}
    assert observed[0]["interactive_active"] == 1
    assert gate.snapshot()["interactive_active"] == 0

    def boom(self, messages, **kwargs):
        observed.append(gate.snapshot())
        raise ValueError("bad request")

    monkeypatch.setattr(OllamaModel, "_complete_once", boom)
    with background_local_calls():
        with pytest.raises(ValueError):
            model.complete([{"role": "user", "content": "hi"}])
    assert observed[1]["background_active"] == 1
    assert gate.snapshot()["background_active"] == 0


def test_cloud_ollama_is_not_gated(monkeypatch: pytest.MonkeyPatch) -> None:
    gate = LocalOllamaGate(max_slots=2, reserved_interactive=1)
    monkeypatch.setattr(lc, "_gate", gate)
    model = OllamaModel("gpt-oss:cloud", base_url="http://127.0.0.1:11434")
    seen: list[int] = []

    def ok_once(self, messages, **kwargs):
        seen.append(gate.snapshot()["interactive_active"])
        return {"content": "cloud"}

    monkeypatch.setattr(OllamaModel, "_complete_once", ok_once)
    model.complete([{"role": "user", "content": "hi"}])
    assert seen == [0]
