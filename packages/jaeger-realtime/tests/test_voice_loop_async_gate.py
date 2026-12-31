"""Regression test: use_llm_gate=True with async-generator responder raises no TypeError."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from jaeger_realtime.voice_loop import FullDuplexVoiceBridge


@pytest.mark.asyncio
async def test_async_generator_responder_with_llm_gate_speaks_reply() -> None:
    spoken: list[str] = []
    states: list[str] = []

    async def gen_chunks(prompt: str) -> AsyncIterator[str]:
        yield "Checking "
        yield f"status for {prompt}."

    async def fake_tts(text: str, _cancel_ev: object) -> None:
        spoken.append(text)

    bridge = FullDuplexVoiceBridge(
        responder=lambda _t: "",
        use_llm_gate=True,
        on_state_change=states.append,
    )
    res = await bridge.handle_utterance_async(
        "Hey Jaeger check the build",
        in_active_dialog=True,
        responder=gen_chunks,
        tts_fn=fake_tts,
    )
    assert res["action"] == "reply"
    assert "Checking status for" in res["reply"]
    assert len(spoken) == 1 and "Checking status for" in spoken[0]
    assert "thinking" in states and "speaking" in states and states[-1] == "listening"


@pytest.mark.asyncio
async def test_awaitable_returning_async_generator_and_string_responder() -> None:
    spoken: list[str] = []

    async def async_factory(prompt: str) -> AsyncIterator[str]:
        async def _inner() -> AsyncIterator[str]:
            yield "Hello "
            yield prompt
        return _inner()

    async def fake_tts(text: str, _cancel_ev: object) -> None:
        spoken.append(text)

    bridge = FullDuplexVoiceBridge(responder=lambda _t: "", use_llm_gate=True)
    res1 = await bridge.handle_utterance_async(
        "Jaeger report",
        in_active_dialog=True,
        responder=async_factory,  # type: ignore[arg-type]
        tts_fn=fake_tts,
    )
    assert res1["action"] == "reply"
    assert "Hello" in res1["reply"]

    async def str_responder(prompt: str) -> str:
        return f"Direct reply: {prompt}"

    res2 = await bridge.handle_utterance_async(
        "Jaeger ping",
        in_active_dialog=True,
        responder=str_responder,
        tts_fn=fake_tts,
    )
    assert res2["action"] == "reply"
    assert "Direct reply:" in res2["reply"]
    assert len(spoken) == 2
