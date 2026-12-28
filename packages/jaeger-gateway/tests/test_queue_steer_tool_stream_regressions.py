"""Regression tests for tool-call streaming, reload persistence, queuing, and steering."""

from __future__ import annotations

import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.sse_middleware import _SseLoopMiddleware
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub


def test_sse_middleware_publishes_tool_failed_on_uncaught_exception() -> None:
    hub = SessionEventHub()
    bus = GlobalEventBus()
    gen = hub.open_generation("sess_err", request_id="req_err")
    mw = _SseLoopMiddleware("sess_err", gen, hub, global_bus=bus)
    ctx = SimpleNamespace(step=1, metadata={})

    def boom(_name: str, _args: object) -> object:
        raise RuntimeError("tool crashed unexpectedly")

    with pytest.raises(RuntimeError, match="tool crashed unexpectedly"):
        mw.on_tool_call(ctx, "shell", {"command": "echo hi"}, boom)

    events = hub.replay_after("sess_err")
    names = [e["event"] for e in events]
    assert names == ["tool.started", "tool.failed"]
    started, failed = events[0]["payload"], events[1]["payload"]
    assert started["call_id"] == failed["call_id"]
    assert failed["tool"] == "shell"
    assert failed["ok"] is False
    assert "RuntimeError: tool crashed unexpectedly" in failed["error"]
    assert isinstance(failed["duration_ms"], int) and failed["duration_ms"] >= 0


def test_transcript_parts_accepts_tool_name_fallback() -> None:
    hub = SessionEventHub()
    gen = hub.open_generation("sess_tn", request_id="req_tn")
    hub.publish("sess_tn", "tool.started", {"call_id": "tc_1", "tool_name": "read_file", "step": 1}, generation=gen)
    hub.publish(
        "sess_tn",
        "tool.completed",
        {"call_id": "tc_1", "tool_name": "read_file", "ok": True, "output": "hello", "duration_ms": 14},
        generation=gen,
    )
    parts = hub.transcript_parts("sess_tn", "req_tn", "Done.")
    tool_parts = [p for p in parts if p["type"] == "tool"]
    assert len(tool_parts) == 1
    assert tool_parts[0]["toolName"] == "read_file"
    assert tool_parts[0]["status"] == "completed"
    assert tool_parts[0]["output"] == "hello"
    assert tool_parts[0]["durationMs"] == 14


def test_coordinator_stopped_turn_marks_running_tools_failed_and_emits_message_id(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "sessions.db")
    hub = SessionEventHub()
    sid = store.create_session(title="Stop Test")["session_id"]
    tool_started = threading.Event()
    allow_exit = threading.Event()

    def executor(session_id: str, prompt: str, gen: int, ev_hub: SessionEventHub) -> dict[str, object]:
        ev_hub.publish(session_id, "tool.started", {"call_id": "tc_hung", "tool": "shell", "step": 1}, generation=gen)
        tool_started.set()
        allow_exit.wait(timeout=5.0)
        return {"ok": True, "verdict": "complete", "content": "should be overridden by stop"}

    coord = RunCoordinator(store=store, hub=hub, executor=executor)
    try:
        _rid, fut = coord.submit(sid, "run long shell")
        assert tool_started.wait(timeout=5.0)
        cancel_res = coord.cancel_active(sid, reason="Owner clicked Stop")
        assert cancel_res["ok"] is True
        assert cancel_res["cancelled"] is True
        allow_exit.set()
        res = fut.result(timeout=5.0)
        assert res["verdict"] == "interrupted"

        # Check persisted assistant message presentation has no lingering "running" tool
        msgs = store.list_messages(sid)
        asst = [m for m in msgs if m["role"] == "assistant"][-1]
        presentation = asst["metadata"]["presentation"]
        tool_parts = [p for p in presentation if p.get("type") == "tool"]
        assert len(tool_parts) == 1
        assert tool_parts[0]["status"] == "failed"
        assert "Stopped" in tool_parts[0]["error"]

        # Check run.cancelled carries the persisted assistant message_id
        events = hub.replay_after(sid)
        cancelled = [e for e in events if e["event"] == "run.cancelled"]
        assert len(cancelled) == 1
        assert cancelled[0]["payload"].get("message_id") == asst["id"]
    finally:
        coord.close()


def test_coordinator_enqueue_drain_and_steer_receipt(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "sessions.db")
    hub = SessionEventHub()
    sid = store.create_session(title="Queue Steer Test")["session_id"]
    first_started = threading.Event()
    release_first = threading.Event()
    seen_prompts: list[str] = []
    steered_texts: list[str] = []

    coord_holder: dict[str, RunCoordinator] = {}

    def executor(session_id: str, prompt: str, gen: int, ev_hub: SessionEventHub) -> dict[str, object]:
        seen_prompts.append(prompt)
        if prompt == "turn 1":
            first_started.set()
            assert release_first.wait(timeout=5.0)
            mb = coord_holder["coord"].get_active_mailbox(session_id)
            assert mb is not None
            for msg in mb.drain():
                steered_texts.append(msg.content)
                msg.acknowledge()
        return {"ok": True, "verdict": "complete", "content": f"done: {prompt}"}

    coord = RunCoordinator(store=store, hub=hub, executor=executor)
    coord_holder["coord"] = coord
    try:
        _rid1, fut1 = coord.submit(sid, "turn 1", multitask_strategy="enqueue")
        assert first_started.wait(timeout=5.0)

        rid2, fut2 = coord.submit(sid, "turn 2", multitask_strategy="enqueue")
        assert coord.queue_state(sid)["count"] == 1

        steer_res = coord.steer(sid, "focus on tests", existing_only=True)
        assert steer_res["ok"] is True
        assert steer_res["steered"] is True

        release_first.set()
        res1 = fut1.result(timeout=5.0)
        res2 = fut2.result(timeout=5.0)
        assert res1["content"] == "done: turn 1"
        assert res2["content"] == "done: turn 2"
        assert seen_prompts == ["turn 1", "turn 2"]
        assert steered_texts == ["focus on tests"]

        # Verify completed turns also emit message_id
        completed = [e for e in hub.replay_after(sid) if e["event"] == "run.completed"]
        assert len(completed) == 2
        assert all(isinstance(e["payload"].get("message_id"), int) and e["payload"]["message_id"] > 0 for e in completed)
        assert rid2
    finally:
        coord.close()
