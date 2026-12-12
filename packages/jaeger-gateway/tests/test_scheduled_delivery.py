"""Routine receipts must persist once and reach only the originating local owner."""

import time

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import (
    GatewayStore,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.contracts import CANONICAL_WS_PATH
from jaeger_gateway.session_visibility import SessionVisibility


async def rpc(socket, method, sid, **kwargs):
    await socket.send_json(
        {
            "jsonrpc": "2.0",
            "id": method,
            "method": method,
            "params": {"session_id": sid, **kwargs},
        }
    )
    while True:
        frame = await socket.receive_json(timeout=4)
        if frame.get("id") == method:
            return frame


def deliver(store, hub, sid, content):
    job = store.create_scheduled_job(
        session_id=sid, prompt="fixture", due_at=time.time()
    )
    assert store.claim_due_job()["job_id"] == job["job_id"]
    for _ in range(2):
        store.settle_scheduled_job(
            job["job_id"],
            status="done",
            result={"verdict": "complete", "content": content},
            on_delivery=lambda row: hub.publish_scheduled_result(**row),
        )
    return job["job_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("audience", ["owner", "remote", "lan", "guest"])
async def test_receipts_arrive_once_across_live_replay_disconnect_and_resume(
    tmp_path, audience
):
    local = audience == "owner"
    policy = GatewayAuthPolicy(
        tokens={"guest": "guest:viewer", "remote": "owner:token"},
        allow_loopback_unauthenticated=audience != "lan",
        allow_private_network_unauthenticated=audience == "lan",
    )
    headers = (
        {"Authorization": f"Bearer {audience}"}
        if audience in ("remote", "guest")
        else {}
    )
    store, hub = GatewayStore(tmp_path / "state"), SessionEventHub()
    sid = store.create_session()["session_id"]
    other = store.create_session()["session_id"]
    ordinary = store.append_message(sid, "user", "ordinary")
    gen = hub.open_generation(sid)
    coordinator = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda *_: pytest.fail("No foreground turns expected"),
    )
    try:
        app = create_gateway_app(
            store=store, hub=hub, coordinator=coordinator, auth=policy
        )
        async with TestClient(TestServer(app), headers=headers) as client:
            async with client.ws_connect(CANONICAL_WS_PATH) as socket:
                assert (await rpc(socket, "session.resume", sid))["result"]["messages"][
                    0
                ]["id"] == ordinary
                deliver(store, hub, other, "otherjob")
                first = deliver(store, hub, sid, "firstjob")
                hub.publish(sid, "text.delta", {"delta": "sync"}, generation=gen)
                live = []
                while True:
                    event = (await socket.receive_json(timeout=4))["params"]
                    if event["event"] == "message.delta":
                        break
                    live.append(event)
                assert [event["event"] for event in live] == (
                    ["scheduled.result"] if local else []
                )
                assert hub.current_generation(sid) == gen
                messages = store.list_messages(sid)
                assert len(messages) == 2
                if local:
                    payload = live[0]["payload"]
                    assert payload == {
                        "job_id": first,
                        "message_id": messages[1]["id"],
                        "session_id": sid,
                        "content": messages[1]["content"],
                        "created_at": messages[1]["created_at"],
                    }
                    assert "firstjob" in payload["content"]
                events = (await rpc(socket, "session.events.since", sid, after_seq=0))[
                    "result"
                ]["events"]
                assert [
                    row["payload"]
                    for row in events
                    if row["event"] == "scheduled.result"
                ] == [row["payload"] for row in live]
            second = deliver(store, hub, sid, "secondjob")
            hidden_sid = f"sess_job_{second}"
            store.create_session(session_id=hidden_sid)
            store.append_message(hidden_sid, "user", "internaljob")
            async with client.ws_connect(CANONICAL_WS_PATH) as socket:
                snapshot = (await rpc(socket, "session.resume", sid))["result"]
                resumed = snapshot["messages"]
                assert [msg["metadata"].get("job_id") for msg in resumed] == (
                    [None, first, second] if local else [None]
                )
                page = (await rpc(socket, "session.history", sid, limit=1))["result"]
                assert page["total"] == len(resumed)
                assert [msg["id"] for msg in page["messages"]] == [resumed[-1]["id"]]
                assert ("error" in await rpc(socket, "session.resume", hidden_sid)) == (
                    not local
                )
                anchor = await rpc(
                    socket, "session.history", sid, around_id=messages[1]["id"]
                )
                assert ("error" in anchor) == (not local)
                for path in (
                    f"/v1/sessions/{sid}/events?once=1",
                    f"/v1/sessions/{sid}/messages",
                    f"/v1/sessions/{sid}/messages?page=latest",
                    "/v1/chat/search?q=firstjob",
                ):
                    response = await client.get(path)
                    body = await response.text()
                    assert response.status == 200, path
                    assert ("firstjob" in body) == local, path
                    assert "otherjob" not in body
                for path in (
                    "/v1/chat/search?q=internaljob",
                    "/v1/chat/topics?q=internaljob",
                ):
                    response = await client.get(path)
                    assert response.status == 200
                    assert ("internaljob" in await response.text()) == local
                assert (
                    await client.get(f"/v1/sessions/{hidden_sid}/messages")
                ).status == (200 if local else 404)
                search = store.list_sessions_with_counts(
                    search="firstjob", visibility=SessionVisibility(scheduled=local)
                )
                assert [row["session_id"] for row in search] == ([sid] if local else [])
    finally:
        coordinator.close()
