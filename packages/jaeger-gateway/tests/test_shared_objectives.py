from types import SimpleNamespace

import pytest

from jaeger_gateway import SessionEventHub
from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.runtime_modules.live_work_sources import active_runs
from jaeger_gateway.runtime_modules.live_work_wiring import install_live_work
from jaeger_gateway.runtime_modules.shared_objectives import brief, current, register
from jaeger_gateway.tools.tools_core_chat import register_core_chat_tools


@pytest.fixture
def runtime(tmp_path):
    meta = {"a": {"bot_id": "alpha"}, "b": {}}
    rt = SimpleNamespace(
        state_dir=tmp_path,
        store=SimpleNamespace(get_session=lambda sid: {"metadata": meta[sid]}),
        coordinator=SimpleNamespace(
            active_runs=lambda: [{"session_id": "a", "request_id": "r"}]
        ),
        global_bus=GlobalEventBus(),
        hub=SessionEventHub(),
        portable_core=True,
        task_board=None,
        module_status=None,
        subagents=None,
    )
    install_live_work(rt)
    return rt


def context(sid):
    return {"session_id": sid, "request_id": "r", "owner_authenticated": True}


@pytest.mark.parametrize(
    "event,status",
    [
        ("run.completed", "turn_finished"),
        ("run.failed", "failed"),
        ("run.cancelled", "cancelled"),
    ],
)
def test_public_work(runtime, event, status):
    rt = runtime
    tools = {}
    register_core_chat_tools(
        rt, lambda name, desc, schema, fn, **kw: tools.update({name: fn})
    )
    ctx = context("a")
    gen = ctx["generation"] = rt.hub.open_generation("a", request_id="r")
    assert brief(rt, ctx, "alpha", "fix audio markerXYZ", False)
    token = ACTIVE_RUN_CONTEXT.set(ctx)
    try:
        result = tools["update_steps"](
            {
                "public_objective": "Repair audio playback",
                "steps": [
                    {"title": "internal markerABC", "status": s}
                    for s in ["done", "in_progress", "pending"]
                ],
            }
        )
        assert result["objective_shared"]
    finally:
        ACTIVE_RUN_CONTEXT.reset(token)
    row = active_runs(rt)[0]
    assert row["task"] == "Repair audio playback" and row["agent"] == "alpha"
    assert not current(rt, "a", "other")
    rt.hub.publish("a", "approval.requested", {"request_id": "r"}, generation=gen)

    def peer():
        return brief(rt, context("b"), "", "status", False)

    data = peer()
    assert (
        all(k in data for k in ("waiting_approval", "Repair audio playback", "1/3"))
        and "marker" not in data
    )
    rt.hub.publish("a", event, {"request_id": "r"}, generation=gen)
    assert status in peer() and not current(rt, "a", "r")
    rt.store.get_session("a")["metadata"]["local_only"] = True
    assert "Repair audio playback" not in peer()


@pytest.mark.parametrize(
    "flag",
    ["restricted", "local_only", "private", "temporary", "ephemeral", "incognito"],
)
def test_hidden(runtime, flag):
    runtime.store.get_session("a")["metadata"][flag] = True
    ctx = context("a")
    assert not brief(runtime, ctx, "alpha", "hello", False)
    assert not register(runtime, ctx, "Some title", [])


def test_gates(runtime):
    ctx = context("b")
    for opts in ({"owner_authenticated": False}, {"reactive_wake": True}):
        assert not brief(runtime, {**ctx, **opts}, "", "hello", False)
    assert not brief(runtime, ctx, "", "keep this private", False)
    assert not brief(runtime, ctx, "", "sensitive", True)
    assert not brief(runtime, ctx, "other", "hello", False)
    assert brief(runtime, ctx, "", "hello", False)
    assert not register(runtime, ctx, "sk-" + "x" * 30, [])
    assert not register(runtime, ctx, "Secret budget", [])
    assert not current(runtime, "b", "r")
    assert register(runtime, ctx, "Fix microphone", [])
    assert "Fix microphone" not in brief(
        runtime, context("a"), "alpha", "status", False
    )
    runtime.coordinator.active_runs = lambda: [{"session_id": "b", "request_id": "r"}]
    assert "Fix microphone" in brief(runtime, context("a"), "alpha", "status", False)


def test_trigger(runtime):
    rt = runtime
    ctx = context("a")
    gen = rt.hub.open_generation("a", request_id="r")

    def emit(event, **data):
        rt.hub.publish("a", event, data, generation=gen)

    def peer():
        return brief(rt, context("b"), "ares", "status", False)

    token = ACTIVE_RUN_CONTEXT.set(ctx)
    try:
        brief(rt, ctx, "alpha", "private", False)
        emit("tool.started", tool="shell")
        assert not current(rt, "a", "r")
        brief(rt, ctx, "alpha", "check markerXYZ", False)
        emit("tool.started", tool="shell", request_id="other")
        assert not current(rt, "a", "other")
        emit("tool.started", tool="shell", arguments={"command": "markerABC"})
        assert "Command execution" in peer() and "marker" not in peer()
        emit("approval.requested", approval_id="id1")
        rt.store.list_pending_approvals = lambda *, session_id: []
        assert "waiting_approval" not in peer()
        assert active_runs(rt)[0].get("status") != "waiting_approval"
        assert register(rt, ctx, "Check audio", [])
        emit("tool.started", tool="read_file")
        assert "Check audio" in peer()
        emit("run.completed")
        emit("tool.started", tool="shell")
        assert "turn_finished" in peer() and not current(rt, "a", "r")
    finally:
        ACTIVE_RUN_CONTEXT.reset(token)


@pytest.mark.parametrize(
    "actor,sid,other,peer", [("alpha", "a", "ares", "b"), ("ares", "b", "alpha", "a")]
)
def test_automatic_owner_request(runtime, actor, sid, other, peer):
    rt = runtime
    ctx = context(sid)
    rt.coordinator.active_runs = lambda: [{"session_id": sid, "request_id": "r"}]
    gen = rt.hub.open_generation(sid, request_id="r")
    brief(
        rt,
        ctx,
        actor,
        "Could you please review remote reliability and independent operations for markerXYZ?",
        False,
    )

    def report():
        return brief(rt, context(peer), other, "status", False)

    expected = "Inferred: Review remote reliability and independent operations"
    assert expected in report() and "markerXYZ" not in report()
    token = ACTIVE_RUN_CONTEXT.set(ctx)
    try:
        rt.hub.publish(sid, "tool.started", {"tool": "shell"}, generation=gen)
        assert current(rt, sid, "r") == expected
        assert register(rt, ctx, "Verify connectivity", [])
        assert "Verify connectivity" in report() and expected not in report()
        rt.hub.publish(sid, "run.completed", {}, generation=gen)
        assert "turn_finished" in report()
    finally:
        ACTIVE_RUN_CONTEXT.reset(token)


@pytest.mark.parametrize(
    "text",
    [
        "What is audio playback?",
        "Do not fix audio",
        "Fix audio privately",
        "Fix audio but do not tell Ares",
        "Fix audio offline",
        "Fix audio local-only",
        "Review whether audio works",
        "Review markerXYZ",
    ],
)
def test_no_automatic_label(runtime, text):
    brief(runtime, context("a"), "alpha", text, False)
    assert not current(runtime, "a", "r")


def test_no_tool_needed(runtime):
    gen = runtime.hub.open_generation("a", request_id="r")
    brief(runtime, context("a"), "alpha", "Test audio playback", False)
    runtime.hub.publish("a", "run.completed", {}, generation=gen)
    report = brief(runtime, context("b"), "ares", "status", False)
    assert "Inferred: Test audio" in report and "turn_finished" in report
