"""Isolated pytest suite for extensions/voice-companion/duplex-bargein-pipeline."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any


class _StubContext:
    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = dict(config or {})
        self.tools: dict[str, Any] = {}
        self.slots: list[tuple[str, str, Any, dict[str, Any]]] = []

    def register_tool(self, name: str, handler: Any = None, **_kwargs: Any) -> None:
        self.tools[name] = handler

    def register_slot(self, slot_type: str, name: str, impl: Any, **kwargs: Any) -> None:
        self.slots.append((slot_type, name, impl, kwargs))


def _load_module():
    entry = Path(__file__).parent / "extension.py"
    spec = importlib.util.spec_from_file_location("vc_duplex_bargein_test", str(entry))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_vad_onset_silence_timeout_and_bargein_flush() -> None:
    mod = _load_module()
    now = [10.0]
    fsm = mod.DuplexTurnStateMachine(
        clock=lambda: now[0],
        min_speech_onset_ms=100.0,
        bargein_onset_ms=80.0,
        silence_timeout_ms=500.0,
    )
    assert fsm.state == "idle"

    # Speech onset transitions idle -> listening
    fsm.process_event("vad_frame", {"energy": 0.6, "duration_ms": 60.0})
    assert fsm.state == "idle"
    now[0] += 0.06
    fsm.process_event("vad_frame", {"energy": 0.6, "duration_ms": 60.0})
    assert fsm.state == "listening"

    # Silence timeout transitions listening -> thinking
    now[0] += 0.1
    fsm.process_event("vad_frame", {"energy": 0.05, "duration_ms": 100.0})
    assert fsm.state == "listening"
    now[0] += 0.6
    fsm.process_event("vad_frame", {"energy": 0.02, "duration_ms": 100.0})
    assert fsm.state == "thinking"

    # Assistant starts speaking with generation 1
    speaking = fsm.process_event("assistant_start_speaking")
    assert speaking["state"] == "speaking"
    assert speaking["active_tts_generation_id"] == 1

    # User barges in -> flushes generation 1 in < 5ms
    now[0] += 0.1
    interrupted = fsm.process_event("vad_frame", {"energy": 0.8, "duration_ms": 100.0})
    assert interrupted["state"] == "interrupted"
    assert interrupted["active_tts_generation_id"] is None
    assert interrupted["flushed_generation_id"] == 1
    assert 1 in interrupted["flushed_generation_ids"]
    assert interrupted["generation_id"] == 2
    assert interrupted["bargein_latency_ms"] < 5.0


def test_local_stop_intent_matcher() -> None:
    mod = _load_module()
    matcher = mod.LocalStopIntentMatcher()

    cases = [
        ("Please stop listening right now!", "stop_audio"),
        ("Stop watching.", "stop_vision"),
        ("STOP EVERYTHING", "stop_all"),
        ("pause please", "pause"),
        ("Mute yourself", "stop_audio"),
        ("Cancel that", "stop_all"),
    ]
    for phrase, expected_action in cases:
        res = matcher.match(phrase)
        assert res["matched"] is True, phrase
        assert res["action"] == expected_action, (phrase, res)
        assert res["latency_ms"] < 5.0

    clean = matcher.match("Tell me about the weather tomorrow.")
    assert clean["matched"] is False
    assert clean["action"] is None


def test_register_and_teardown() -> None:
    mod = _load_module()
    ctx = _StubContext()
    mod.register(ctx)
    assert set(ctx.tools) == {"voice_duplex_state", "voice_duplex_event", "voice_check_stop_intent"}
    assert len(ctx.slots) == 1
    slot_type, slot_name, _impl, kw = ctx.slots[0]
    assert slot_type == "speech"
    assert slot_name == "voice-duplex-bargein"
    assert kw["priority"] == 60

    state = ctx.tools["voice_duplex_state"]({})
    assert state["state"] == "idle"
    ctx.tools["voice_duplex_event"]({"event": "mute"})
    assert ctx.tools["voice_duplex_state"]({})["muted"] is True
    mod.teardown()
    assert mod._PROVIDER.snapshot()["state"] == "idle"
