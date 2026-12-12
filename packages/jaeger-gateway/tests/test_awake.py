"""The companion can observe work but can never start or interrupt it."""

import threading
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import (
    GatewayStore,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)
from jaeger_gateway.awake import AwakeConflict
from jaeger_gateway.tool_workspace import ToolWorkspace


def command(action, revision, **settings):
    return {
        "action": action,
        "operation_id": str(uuid4()),
        "revision": revision,
        **settings,
    }


def test_first_wake_is_atomic_across_connections_and_retries(tmp_path):
    path = tmp_path / "store"
    a, b = GatewayStore(path).awake, GatewayStore(path).awake
    op = command("wake", 0)
    assert a.snapshot()["first_wake"] is None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda repo: repo.apply(op), [a, b]))
    assert results[0] == results[1]
    assert results[0]["revision"] == 1
    born = results[0]["first_wake"]
    assert born is not None
    with pytest.raises(AwakeConflict):
        a.apply({**op, "action": "sleep"})
    with pytest.raises(AwakeConflict):
        b.apply(command("sleep", 0))
    b.apply(command("sleep", 1))
    assert a.apply(op) == results[0]
    assert a.snapshot()["state"] == "asleep"
    restored = GatewayStore(path).awake
    assert restored.apply(command("wake", 2))["first_wake"] == born
    assert restored.snapshot(now=born + 80_000)["lifetime_s"] == 80_000
    assert restored.snapshot(now=born - 60)["lifetime_s"] == 0


def test_settings_journal_and_deletion(tmp_path):
    store = GatewayStore(tmp_path / "store")
    repo = store.awake
    sid = store.create_session()["session_id"]

    def record(rid):
        store.admit_request(sid, "private prompt", request_id=rid)
        store.settle_request(
            rid, "completed", {"verdict": "complete", "content": "private answer"}
        )

    defaults = repo.snapshot()["settings"]
    with pytest.raises(ValueError):
        repo.apply(command("configure", 0, settings={"menu": "true"}))
    with pytest.raises(ValueError):
        repo.apply(command("configure", 0, settings={"auto_approve": True}))
    result = repo.apply(
        command(
            "configure",
            0,
            settings={"journal_work": True, "desktop": True, "workspace": False},
        )
    )
    assert result["first_wake"] is None
    assert result["settings"]["menu"] == defaults["menu"]
    record("asleep")
    repo.apply(command("wake", 1))
    record("awake")
    store.settle_request("awake", "completed", {"verdict": "complete"})
    repo.apply(command("sleep", 2))
    record("asleep_again")
    journal = repo.journal()
    assert [row["request_id"] for row in journal] == ["awake"]
    assert "private" not in str(journal)
    assert repo.apply(command("defaults", 3))["settings"] == defaults
    assert repo.snapshot()["state"] == "asleep"
    store.delete_session(sid)
    assert not repo.journal()


@pytest.mark.asyncio
async def test_owner_api_never_dispatches_and_stale_control_cannot_target_next_run(
    tmp_path,
):
    hub, store = SessionEventHub(), GatewayStore(tmp_path / "store")
    started, release = threading.Event(), threading.Event()

    def execute(sid, prompt, gen, events):
        started.set()
        assert release.wait(5)
        return {"verdict": "complete", "content": "done"}

    coord = RunCoordinator(store=store, hub=hub, executor=execute)
    app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        tool_workspace=ToolWorkspace(tmp_path),
        routing_provider=lambda: {"active": "fixture"},
    )
    try:
        async with TestClient(TestServer(app)) as client:
            op = command("wake", 0)
            url = "/v1/awake"
            assert (
                await client.post(
                    url, headers={"Origin": "https://example.invalid"}, json=op
                )
            ).status == 403
            assert (await client.post(url, json=op)).status == 200
            assert (await client.post(url, json=command("sleep", 0))).status == 409
            assert (await client.post(url, json=command("destroy", 1))).status == 400
            assert not started.is_set()
            assert not store.list_scheduled_jobs()
            assert (await (await client.get("/v1/workspace/head")).json())[
                "sha"
            ] is None
            sid = store.create_session()["session_id"]
            _, future = coord.submit(sid, "private task")
            import asyncio

            assert await asyncio.to_thread(started.wait, 2)
            snapshot = await (await client.get(url)).json()
            assert snapshot["model"] == "fixture" and snapshot["running"] == 1
            assert "private task" not in str(snapshot)
            assert snapshot["observed"] == "paused"
            assert (await client.post(url, json=command("sleep", 1))).status == 200
            stale = coord.active_generation(sid) + 1
            assert not coord.steer(
                sid, "wrong", existing_only=True, expected_generation=stale
            )["steered"]
            assert not coord.cancel_active(sid, expected_generation=stale)["cancelled"]
            assert not coord.get_active_mailbox(sid).drain()
            release.set()
            assert future.result(3)["verdict"] == "complete"
    finally:
        release.set()
        coord.close()
