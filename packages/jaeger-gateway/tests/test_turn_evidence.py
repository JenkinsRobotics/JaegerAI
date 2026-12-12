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


def test_value_only_stream_checkpoint_and_replay_agree(tmp_path):
    from jaeger_gateway.sse_middleware import _SseLoopMiddleware
    from jaeger_memory import SqliteStateMemory
    from jaeger_models import CallableModel
    from jaeger_models.providers import _emit_delta
    from jaeger_tools import register_builtin_tools

    store = GatewayStore(tmp_path / "state.sqlite3")
    memory = SqliteStateMemory(tmp_path / "memory")
    tools = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(tools, workspace=tmp_path, include_macos=False)
    hub = SessionEventHub()
    sid = store.create_session(title="Receipt")["session_id"]
    (tmp_path / "release.txt").write_text("Tag: QX-347\n")
    request = "Read release.txt. Respond with only the value after Tag:."
    calls = []

    def provider(messages, _options):
        calls.append(messages[-1]["role"])
        if len(calls) == 1:
            return {"tool_calls": [{"name": "read_file", "arguments": {"path": "release.txt"}}]}
        _emit_delta("text", "The value is ")
        _emit_delta("text", "**QX-347**")
        return {"content": "The value is **QX-347**", "streamed": True}

    def execute(session_id, prompt, gen, events):
        loop = AgentLoop(
            tools=tools, model=CallableModel("fixture/value", provider), memory=memory,
            session_id=session_id, workspace=tmp_path,
            middlewares=[_SseLoopMiddleware(session_id, gen, events)],
        )
        return loop.run_turn(prompt)

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        rid, future = coordinator.submit(sid, request)
        result = future.result(timeout=5)
        assert result["verdict"] == "complete" and result["content"] == "QX-347"
        assert memory.load_checkpoint(result["checkpoint_id"])["messages"][-1]["content"] == "QX-347"
        events = hub.replay_after(sid)
        names = [e["event"] for e in events]
        assert "text.delta" not in names
        assert names.index("tool.started") < names.index("tool.completed") < names.index("run.completed")
        assert events[names.index("run.completed")]["payload"]["content"] == "QX-347"
        assistant = store.list_messages(sid)[-1]
        assert assistant["content"] == "QX-347" and "The value is" not in str(assistant)
        _, replay = coordinator.submit(sid, request, request_id=rid)
        assert replay.result(timeout=5)["content"] == "QX-347"
        assert calls == ["user", "tool"]
    finally:
        coordinator.close()
