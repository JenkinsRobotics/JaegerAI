"""Mac quick controls are local owner actions over the existing run coordinator."""

import asyncio
import threading

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import (
    GatewayStore,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)
from jaeger_gateway.tool_workspace import ToolWorkspace


def test_menu_summaries_are_bounded_and_never_infer_success_from_chat_text(tmp_path):
    store = GatewayStore(tmp_path / "store")
    sid = store.create_session(title="private title")["session_id"]
    for i in range(12):
        other = store.create_session()["session_id"]
        store.admit_request(other, "private", request_id=f"other{i}")
        store.settle_request(
            f"other{i}", "completed", {"ok": True, "verdict": "complete"}
        )
    for i, (status, result, expected) in enumerate(
        [
            ("completed", {"verdict": "complete", "ok": True}, "finished"),
            ("completed", {"verdict": "complete", "ok": False}, "incomplete"),
            ("completed", {"verdict": "incomplete"}, "incomplete"),
            ("failed", {"verdict": "incomplete"}, "incomplete"),
            ("failed", {"verdict": "failed"}, "failed"),
            ("interrupted", {"verdict": "interrupted"}, "stopped"),
        ]
    ):
        rid = f"task{i}"
        store.admit_request(sid, "private prompt", request_id=rid)
        store.settle_request(
            rid,
            status,
            {**result, "model_id": "served-model", "content": "private answer"},
        )
        store.set_session_status(sid, "idle")
        rows = store.awake.menu_rows()
        assert 0 < len(rows) <= 10
        assert rows[0]["session_id"] == sid and rows[0]["state"] == expected
        assert rows[0]["served_model"] == "served-model"
        assert "private" not in str(rows)
    queued = store.create_session()["session_id"]
    store.admit_request(queued, "private", request_id="waiting-for-a-worker")
    store.set_session_status(queued, "queued")
    rows = store.awake.menu_rows()
    assert rows[0]["state"] == "queued" and rows[0]["session_id"] == queued
    assert rows[0]["served_model"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "reply", ["interrupted", "loop_halted", "complete", "provider_error"]
)
async def test_menu_routes_bind_stop_to_the_selected_run_and_return_saved_record(
    tmp_path,
    reply,
):
    hub, store = SessionEventHub(), GatewayStore(tmp_path / "store")
    started, release = threading.Event(), threading.Event()
    sid = store.create_session(title="private title")["session_id"]

    def execute(session, prompt, gen, events):
        started.set()
        assert release.wait(10)
        assert coord.get_active_mailbox(session).abort_event.is_set()
        if reply == "provider_error":
            raise ConnectionAbortedError("Cancelled stream")
        return {
            "ok": reply == "complete",
            "verdict": reply,
            "content": "Late provider output",
        }

    coord = RunCoordinator(store=store, hub=hub, executor=execute)
    app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        tool_workspace=ToolWorkspace(tmp_path),
        routing_provider=lambda: {"active": "selected"},
    )
    try:
        async with TestClient(TestServer(app)) as client:
            rid, future = coord.submit(sid, "private task")
            assert await asyncio.to_thread(started.wait, 3)
            url = "/v1/desktop/menu"
            alien = {"Origin": "https://example.invalid"}
            assert (await client.get(url, headers=alien)).status == 403
            assert "assignments" not in await (await client.get("/v1/awake")).json()
            first = await (await client.get(url)).json()
            row = first["assignments"][0]
            assert first["model"] == "selected" and row["state"] == "working"
            assert row["session_id"] == sid and row["request_id"] == rid
            args = {
                k: row[k] for k in ("session_id", "request_id", "execution_generation")
            }
            approval = store.create_approval(sid, "fixture", "private question")
            waiting = await (await client.get(url)).json()
            assert waiting["assignments"][0]["state"] == "waiting"
            assert "private" not in str(waiting)
            store.resolve_approval(approval["approval_id"], decision="deny")
            stop = url + "/stop"
            assert (await client.post(stop, headers=alien, json=args)).status == 403
            for key, mismatch in (
                ("request_id", "other"),
                ("session_id", "other"),
                ("execution_generation", args["execution_generation"] + 1),
            ):
                assert (
                    await client.post(stop, json={**args, key: mismatch})
                ).status == 409
            assert (
                await client.post(stop, json={**args, "execution_generation": True})
            ).status == 400
            assert not coord.get_active_mailbox(sid).drain()
            assert (await client.post(stop, json=args)).status == 200
            release.set()
            outcome = await asyncio.to_thread(future.result, 3)
            assert outcome["verdict"] == "interrupted"
            settled = await (await client.get(url)).json()
            assert settled["assignments"][0]["state"] == "stopped"
            assert store.get_request(rid)["result"]["verdict"] == "interrupted"
            assert store.get_request(rid)["status"] == "interrupted"
            terminal = [
                e
                for e in hub.replay_after(sid)
                if e["event"] in ("run.completed", "run.failed", "run.cancelled")
            ]
            assert [e["event"] for e in terminal] == ["run.cancelled"]
            assert "Late provider output" not in str(terminal)
            assert "Late provider output" not in str(store.get_request(rid))
            assert (await client.post(stop, json=args)).status == 409
    finally:
        release.set()
        coord.close()


def test_stop_preserves_unknown_effect_and_does_not_replay(tmp_path):
    store = GatewayStore(tmp_path / "store")
    sid = store.create_session()["session_id"]
    hub = SessionEventHub(save_tool_receipt=store.save_tool_receipt)
    started, release = threading.Event(), threading.Event()
    dispatches = []

    def execute(session, prompt, gen, events):
        events.publish(
            session,
            "tool.started",
            {"call_id": "missing", "tool": "write_file"},
            generation=gen,
        )
        dispatches.append(gen)
        started.set()
        assert release.wait(5)
        return {"ok": True, "verdict": "complete", "content": "Late answer"}

    coord = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        rid, result = coord.submit(sid, "write")
        assert started.wait(5)
        assert coord.cancel_active(sid, expected_generation=dispatches[0])["cancelled"]
        release.set()
        assert result.result(timeout=5)["verdict"] == "outcome_unknown"
        saved = store.get_request(rid)
        assert saved["status"] == "failed"
        assert "missing" in saved["result"]["pending_tools"]
        assert "Late answer" not in str(saved)
        assert (
            coord.submit(sid, "write", request_id=rid)[1].result(timeout=5)["verdict"]
            == "outcome_unknown"
        )
        assert len(dispatches) == 1
    finally:
        release.set()
        coord.close()
