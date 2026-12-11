"""End-to-end tests bridging _SseLoopMiddleware, SessionEventHub, and AgentLoop AutoRecoveryLadder."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

import pytest

from jaeger_contracts import ToolResult
from jaeger_gateway.sse_middleware import _SseLoopMiddleware
from jaeger_gateway.stream import SessionEventHub
from jaeger_loop import AgentLoop, TurnVerdict
from jaeger_models.providers import _emit_delta, bind_stream_sink


class _Transient503(RuntimeError):
    status_code = 503


class _EmptyTools:
    def list_tools(self) -> list[dict[str, Any]]:
        return []

    def execute(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
        return ToolResult(tool_name=name, ok=True, output="ok")


class _StreamingModel:
    name = "stream-test"
    model_id = "stream-test"

    def __init__(self, handlers: list[Any]) -> None:
        self._handlers = list(handlers)
        self.calls = 0

    def profile(self, _model_id: str) -> Any:
        return type("P", (), {"context_window": 32_000})()

    def complete(self, messages: Sequence[Mapping[str, Any]], *, tools: Sequence[Mapping[str, Any]] = (), **kw: Any) -> Mapping[str, Any]:
        self.calls += 1
        fn = self._handlers.pop(0)
        return fn()


def test_sse_middleware_allows_recovery_after_thinking_only_and_publishes_wait() -> None:
    hub = SessionEventHub()
    sid = "sess_rec_think"
    gen = hub.open_generation(sid, request_id="req_1")

    def _fail_after_thinking() -> Mapping[str, Any]:
        _emit_delta("thinking", "planning...")
        raise _Transient503("503 overloaded")

    def _succeed() -> Mapping[str, Any]:
        _emit_delta("text", "Recovered cleanly.")
        return {"content": "Recovered cleanly.", "tool_calls": [], "streamed": True}

    model = _StreamingModel([_fail_after_thinking, _succeed])
    mw = _SseLoopMiddleware(sid, gen, hub, model=model)
    loop = AgentLoop(
        model=model,
        tools=_EmptyTools(),
        middlewares=[mw],
        session_id=sid,
        auto_recovery_cycles=2,
        auto_recovery_schedule=(0.01, 0.01),
        liveness_timeout_s=0,
    )
    res = loop.run_turn("hello")
    assert res["verdict"] == TurnVerdict.COMPLETE.value
    assert res["content"] == "Recovered cleanly."
    assert model.calls == 2

    replayed = hub.replay_after(sid, after_seq=0)
    event_names = [ev["event"] for ev in replayed]
    assert "turn.recovery_wait" in event_names
    assert "text.delta" in event_names


def test_sse_middleware_blocks_recovery_once_answer_text_streamed() -> None:
    hub = SessionEventHub()
    sid = "sess_rec_answer"
    gen = hub.open_generation(sid, request_id="req_2")

    def _fail_mid_answer() -> Mapping[str, Any]:
        _emit_delta("text", "Halfway answer ")
        raise _Transient503("503 dropped mid-answer")

    model = _StreamingModel([_fail_mid_answer])
    mw = _SseLoopMiddleware(sid, gen, hub, model=model)
    loop = AgentLoop(
        model=model,
        tools=_EmptyTools(),
        middlewares=[mw],
        session_id=sid,
        auto_recovery_cycles=3,
        auto_recovery_schedule=(0.01, 0.01, 0.01),
        liveness_timeout_s=0,
    )
    with pytest.raises(_Transient503):
        loop.run_turn("hello")
    assert model.calls == 1
    replayed = hub.replay_after(sid, after_seq=0)
    assert all(ev["event"] != "turn.recovery_wait" for ev in replayed)


def test_direct_loop_blocks_recovery_after_publishing_partial_answer() -> None:
    def _fail_mid_answer() -> Mapping[str, Any]:
        _emit_delta("text", "Partial answer")
        raise _Transient503("503 dropped mid-answer")

    model = _StreamingModel([_fail_mid_answer])
    loop = AgentLoop(
        model=model,
        tools=_EmptyTools(),
        auto_recovery_cycles=2,
        auto_recovery_schedule=(0.01, 0.01),
        liveness_timeout_s=0,
    )
    deltas: list[str] = []
    with bind_stream_sink(lambda _kind, delta: deltas.append(delta)), pytest.raises(_Transient503):
        loop.run_turn("hello")
    assert model.calls == 1
    assert deltas == ["Partial answer"]
