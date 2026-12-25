"""Isolated pytest suite for extensions/voice-companion/streaming-speech-queue."""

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
    spec = importlib.util.spec_from_file_location("vc_streaming_speech_test", str(entry))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_chunker_abbreviations_decimals_markdown_and_code_blocks() -> None:
    mod = _load_module()
    chunker = mod.StreamingSentenceChunker()

    deltas = [
        "## Update\nDr. Smith measured **3.14** volts ",
        "with Mr. Lee. Ready for launch! ",
        "```python\nprint('secret')\n```\n",
        "Check [the docs](https://example.com) now.",
    ]
    emitted: list[str] = []
    for d in deltas:
        emitted.extend(chunker.feed(d))
    emitted.extend(chunker.flush())

    assert emitted == [
        "Update Dr. Smith measured 3.14 volts with Mr. Lee.",
        "Ready for launch!",
        "Code block omitted.",
        "Check the docs now.",
    ]


def test_interruptible_utterance_queue_generation_invalidation() -> None:
    mod = _load_module()
    q = mod.InterruptibleUtteranceQueue()
    assert q.generation_id == 1

    r1 = q.enqueue("First sentence.")
    r2 = q.enqueue("Second sentence.")
    assert r1["accepted"] is True and r2["accepted"] is True
    assert q.status()["queued_count"] == 2

    # Interrupt bumps generation_id and drops queued items immediately
    intr = q.interrupt(reason="user_barge_in")
    assert intr["previous_generation_id"] == 1
    assert intr["generation_id"] == 2
    assert intr["dropped_count"] == 2
    assert q.dequeue() is None

    # Stale generation 1 chunk is rejected
    stale = q.enqueue("Late chunk from gen 1.", generation_id=1)
    assert stale["accepted"] is False
    assert stale["reason"] == "stale_generation"

    # Fresh generation 2 chunk is accepted and dequeued
    fresh = q.enqueue("Fresh response.")
    assert fresh["accepted"] is True
    popped = q.dequeue()
    assert popped is not None
    assert popped["text"] == "Fresh response."
    assert popped["generation_id"] == 2


def test_register_and_teardown() -> None:
    mod = _load_module()
    ctx = _StubContext()
    mod.register(ctx)
    assert set(ctx.tools) == {"voice_chunk_text", "voice_queue_status"}
    assert len(ctx.slots) == 1
    slot_type, slot_name, _impl, kw = ctx.slots[0]
    assert slot_type == "speech"
    assert slot_name == "voice-streaming-tts-queue"
    assert kw["priority"] == 50

    res = ctx.tools["voice_chunk_text"]({"text": "Hello world. Second sentence.", "enqueue": True})
    assert res["chunk_count"] == 2
    assert ctx.tools["voice_queue_status"]({})["queued_count"] == 2
    mod.teardown()
    assert mod._PROVIDER.status()["queued_count"] == 0
