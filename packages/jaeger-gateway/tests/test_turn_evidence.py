"""Durability and replay must agree with the actual evidence for the turn."""

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub
from jaeger_loop import AgentLoop
from jaeger_models import ReplayModel
from jaeger_tools import ToolRegistry


def test_missing_output_settles_incomplete_and_replays_without_success(tmp_path):
    store = GatewayStore(tmp_path / "state.sqlite3")
    hub = SessionEventHub()
    sid = store.create_session(title="Check")["session_id"]

    def execute(session_id, prompt, gen, events):
        events.publish(session_id, "text.delta", {"delta": "Saved!"}, generation=gen)
        loop = AgentLoop(
            tools=ToolRegistry(workspace=tmp_path), model=ReplayModel([{"content": "Saved!"}] * 3),
            session_id=session_id, workspace=tmp_path,
        )
        return loop.run_turn(prompt)

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        rid, future = coordinator.submit(sid, "Write result.json.")
        outcome = future.result(timeout=5)
        record = store.get_request(rid)
        assert record["status"] == "failed" and record["result"]["verdict"] == "incomplete"
        assert record["result"]["verification"]["issues"] and not outcome["ok"]
        message = store.list_messages(sid)[-1]
        assert message["metadata"]["verification"] == outcome["verification"]
        assert "Saved!" not in str(message["metadata"]["presentation"])
        terminal = [e for e in hub.replay_after(sid) if e["event"] in {"run.completed", "run.failed"}]
        assert [e["event"] for e in terminal] == ["run.failed"]
        assert terminal[0]["payload"]["error"] == outcome["content"]
        _, duplicate = coordinator.submit(sid, "Write result.json.", request_id=rid)
        assert duplicate.result(timeout=5)["verdict"] == "incomplete"
    finally:
        coordinator.close()


def test_stream_does_not_emit_false_success_during_repair(tmp_path):
    from jaeger_gateway.sse_middleware import _SseLoopMiddleware

    hub = SessionEventHub()
    generation = hub.open_generation("stream")
    result = AgentLoop(
        tools=ToolRegistry(workspace=tmp_path), model=ReplayModel([{"content": "Saved!"}] * 3),
        session_id="stream", workspace=tmp_path,
        middlewares=[_SseLoopMiddleware("stream", generation, hub)],
    ).run_turn("Write output.txt.")
    assert result["verdict"] == "incomplete"
    assert not [event for event in hub.replay_after("stream") if event["event"] == "text.delta"]


def test_exhausted_or_halted_work_never_publishes_success(tmp_path):
    for verdict in ("loop_halted", "budget_exhausted", "error"):
        store = GatewayStore(tmp_path / (verdict + ".sqlite3"))
        hub = SessionEventHub()
        sid = store.create_session(title="Verify")["session_id"]

        def execute(session_id, prompt, gen, events, images=None, code=verdict):
            return {"verdict": code, "content": "Stopped while editing."}

        owner = RunCoordinator(store=store, hub=hub, executor=execute)
        try:
            rid, future = owner.submit(sid, "Finish the edit.")
            result = future.result(timeout=5)
            assert store.get_request(rid)["status"] == "failed" and result["ok"] is False
            assert result["verdict"] == verdict
            events = [e["event"] for e in hub.replay_after(sid)]
            assert "run.failed" in events and "run.completed" not in events
        finally:
            owner.close()
