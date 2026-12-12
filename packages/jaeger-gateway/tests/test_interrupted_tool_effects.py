"""A process can die after a write and before the final tool receipt."""

import json
import subprocess
import sys

import pytest
from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub
from jaeger_gateway.sse_middleware import _SseLoopMiddleware
from jaeger_loop import TurnContext

CRASH_WRITE = """
import os
import sys
from pathlib import Path

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub
from jaeger_gateway.sse_middleware import _SseLoopMiddleware
from jaeger_loop import TurnContext
from jaeger_tools.builtins import register_builtin_tools
from jaeger_tools.registry import ToolRegistry

root = Path(sys.argv[1])
store = GatewayStore(root / "gateway.db")
hub = SessionEventHub(save_tool_receipt=store.save_tool_receipt)
registry = ToolRegistry(workspace=root)
register_builtin_tools(registry, workspace=root, include_macos=False, include_process_tools=False)

def dispatch(name, arguments):
    result = registry.execute(name, arguments)
    assert result.ok, result.error
    os._exit(73)

def execute(sid, prompt, generation, events):
    middleware = _SseLoopMiddleware(sid, generation, events)
    middleware.on_tool_call(TurnContext(sid, [], step=1), "write_file",
                            {"path": "output.txt", "content": "synthetic-marker"}, dispatch)
    raise AssertionError("must exit after the actual write")

owner = RunCoordinator(store=store, hub=hub, executor=execute)
owner.submit("s", "write", request_id="same")[1].result(timeout=8)
"""


@pytest.mark.parametrize("recovery", ["restart", "stale"])
def test_crash_after_real_file_write_surfaces_unknown_outcome_and_never_replays(
    tmp_path, recovery
):
    store = GatewayStore(tmp_path / "gateway.db")
    store.create_session(session_id="s", workspace=str(tmp_path))
    process = subprocess.run(
        [sys.executable, "-B", "-c", CRASH_WRITE, str(tmp_path)],
        check=False,
        timeout=15,
    )
    assert process.returncode == 73
    target = tmp_path / "output.txt"
    assert target.read_text() == "synthetic-marker"
    reopened = GatewayStore(tmp_path / "gateway.db")
    dispatch = reopened.get_request("same")["result"]
    assert "synthetic-marker" not in json.dumps(dispatch)
    assert "write_file" in json.dumps(dispatch)
    if recovery == "stale":
        with reopened._connect() as conn:
            conn.execute("UPDATE requests SET updated_at=1 WHERE request_id='same'")
        assert reopened.reconcile_stale_requests(max_age_s=1) == ["same"]
    reopened.recover_interrupted_runs()
    reopened.recover_interrupted_runs()
    (assistant,) = [m for m in reopened.list_messages("s") if m["role"] == "assistant"]
    assert assistant["metadata"]["verdict"] == "outcome_unknown"
    assert (
        "write_file" in assistant["content"]
        and "review" in assistant["content"].lower()
    )
    target.write_text("subsequent owner edit")
    owner = RunCoordinator(
        store=reopened,
        hub=SessionEventHub(),
        executor=lambda *_: pytest.fail("replayed"),
    )
    try:
        _, future, replay = owner.submit_with_receipt("s", "write", request_id="same")
        assert replay
        result = future.result(timeout=5)
        assert (
            result["verdict"] == "outcome_unknown"
            and result["needs_owner"]
            and not result["ok"]
        )
        assert target.read_text() == "subsequent owner edit"
    finally:
        owner.close()


def test_missing_result_survives_rotating_receipts_without_reviving_resolved_tools(
    tmp_path,
):
    store = GatewayStore(tmp_path / "gateway.db")
    store.create_session(session_id="s")
    store.admit_request("s", "run", request_id="r")
    store.settle_request("r", "running", {})
    hub = SessionEventHub(save_tool_receipt=store.save_tool_receipt)
    gen = hub.open_generation("s", request_id="r")
    hub.publish(
        "s", "tool.started", {"call_id": "pending", "tool": "edit_file"}, generation=gen
    )
    for i in range(55):
        data = {"call_id": str(i), "tool": "read_file"}
        hub.publish("s", "tool.started", data, generation=gen)
        hub.publish(
            "s", "tool.completed" if i % 2 else "tool.failed", data, generation=gen
        )
    store.recover_interrupted_runs()
    result = store.get_request("r")["result"]
    assert list(result["pending_tools"]) == ["pending"]
    assert len(result["tool_receipts"]) == 50
    assert result["verdict"] == "outcome_unknown"


def test_executor_failure_after_dispatch_preserves_the_unconfirmed_result(tmp_path):
    store = GatewayStore(tmp_path / "gateway.db")
    store.create_session(session_id="s")
    hub = SessionEventHub(save_tool_receipt=store.save_tool_receipt)

    def execute(sid, prompt, gen, events):
        def lost_reply(*_):
            raise RuntimeError("missing reply")

        _SseLoopMiddleware(sid, gen, events).on_tool_call(
            TurnContext(sid, []), "write_file", {}, lost_reply
        )

    owner = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        rid, future = owner.submit("s", "write")
        future.exception(timeout=5)
        assert store.get_request(rid)["result"]["verdict"] == "outcome_unknown"
        assert store.list_messages("s")[-1]["metadata"]["verdict"] == "outcome_unknown"
    finally:
        owner.close()


@pytest.mark.parametrize("stale", [False, True])
def test_unconfirmed_call_overrides_false_success_or_lost_generation(tmp_path, stale):
    from jaeger_events import StaleWriterError

    store = GatewayStore(tmp_path / "gateway.db")
    store.create_session(session_id="s")
    hub = SessionEventHub(save_tool_receipt=store.save_tool_receipt)

    def execute(sid, prompt, gen, events):
        events.publish(
            sid,
            "tool.started",
            {"tool": "edit_file", "call_id": "unconfirmed"},
            generation=gen,
        )
        if stale:
            raise StaleWriterError("no terminal receipt")
        return {"ok": True, "verdict": "complete", "content": "Done."}

    owner = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        rid, future = owner.submit("s", "write")
        result = future.result(timeout=5)
        assert not result["ok"] and result["verdict"] == "outcome_unknown"
        assert "edit_file" in result["content"]
        assert store.get_request(rid)["status"] == "failed"
        assert store.list_messages("s")[-1]["metadata"]["verdict"] == "outcome_unknown"
    finally:
        owner.close()


def test_received_result_clears_pending_call_and_blocked_dispatch_never_runs(tmp_path):
    from jaeger_events import StaleWriterError
    from jaeger_tools.builtins import register_builtin_tools
    from jaeger_tools.registry import ToolRegistry

    store = GatewayStore(tmp_path / "gateway.db")
    store.create_session(session_id="s")
    store.admit_request("s", "run", request_id="r")
    store.settle_request("r", "running", {})
    hub = SessionEventHub(save_tool_receipt=store.save_tool_receipt)
    gen = hub.open_generation("s", request_id="r")
    tools = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(
        tools, workspace=tmp_path, include_macos=False, include_process_tools=False
    )
    middleware = _SseLoopMiddleware("s", gen, hub)
    args = {"path": "output.txt", "content": "first"}
    middleware.on_tool_call(TurnContext("s", []), "write_file", args, tools.execute)
    store.recover_interrupted_runs()
    saved = store.get_request("r")["result"]
    assert not saved.get("pending_tools")
    assert saved["tool_receipts"][0]["status"] == "completed"
    assert "Outcome unknown" not in saved["error"]
    with pytest.raises(StaleWriterError):
        middleware.on_tool_call(
            TurnContext("s", []),
            "write_file",
            {**args, "content": "second"},
            tools.execute,
        )
    assert (tmp_path / "output.txt").read_text() == "first"
