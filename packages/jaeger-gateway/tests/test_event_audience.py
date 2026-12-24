"""Exercise the same approval audiences over live, replay, HTTP and SSE on loopback."""

from types import SimpleNamespace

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


async def rpc(socket, method, params):
    await socket.send_json(
        {"jsonrpc": "2.0", "id": method, "method": method, "params": params}
    )
    while True:
        frame = await socket.receive_json(timeout=4)
        if frame.get("id") == method:
            return frame


@pytest.mark.asyncio
@pytest.mark.parametrize("audience", ["owner", "remote", "lan", "guest"])
async def test_prompt_audience_is_consistent_during_live_replay_and_resolution(
    tmp_path, audience
):
    # The uncredentialed private-network policy also classifies a loopback
    # connection as LAN when the owner-loopback exemption is disabled.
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
    owner = audience in ("owner", "remote")
    local = audience == "owner"
    store, hub = GatewayStore(tmp_path / "state"), SessionEventHub()
    sid = store.create_session()["session_id"]
    generation = hub.open_generation(sid)
    coordinator = RunCoordinator(
        store=store, hub=hub, executor=lambda *_: pytest.fail("No turns expected")
    )
    try:
        app = create_gateway_app(
            store=store,
            hub=hub,
            coordinator=coordinator,
            auth=policy,
            global_bus=SimpleNamespace(
                recent=lambda **_: hub.replay_after(sid, after_seq=0),
                latest_seq=lambda: hub.latest_seq(sid),
            ),
        )
        # Create live approvals AFTER gateway startup recovery runs.
        tool = store.create_approval(
            sid, "fixture", "Ordinary approval", execution_generation=generation
        )
        schedule = store.create_approval(
            sid, "schedule-proposal", "Schedule approval", execution_generation=generation
        )
        regular, proposal = tool["approval_id"], schedule["approval_id"]
        visible = {regular, proposal} if local else {regular} if owner else set()
        async with (
            TestClient(TestServer(app)) as client,
            client.ws_connect(CANONICAL_WS_PATH, headers=headers) as socket,
        ):
            snapshot = (await rpc(socket, "session.resume", {"session_id": sid}))[
                "result"
            ]
            assert {row["prompt_id"] for row in snapshot["open_requests"]} == visible
            for row in (tool, schedule):
                hub.publish(sid, "approval.requested", row, generation=generation)
            hub.publish(sid, "text.delta", {"delta": "sync"}, generation=generation)
            live = set()
            while True:
                params = (await socket.receive_json(timeout=4))["params"]
                if params["event"] == "message.delta":
                    break
                if params["event"] == "request.open":
                    live.add(params["payload"]["prompt"]["prompt_id"])
            assert live == visible
            replay = (
                await rpc(
                    socket, "session.events.since", {"session_id": sid, "after_seq": 0}
                )
            )["result"]
            assert {
                row["payload"]["prompt"]["prompt_id"]
                for row in replay["events"]
                if row["event"] == "request.open"
            } == visible
            for path in (f"/v1/sessions/{sid}/events?once=1", "/v1/events/recent"):
                response = await client.get(path, headers=headers)
                text = await response.text()
                assert response.status == 200 and "sync" in text
                assert (regular in text) == owner
                assert (proposal in text) == local
            response = await client.get("/v1/approvals", headers=headers)
            assert response.status == (200 if owner else 403)
            if owner:
                assert {
                    row["approval_id"] for row in (await response.json())["approvals"]
                } == visible
            else:
                response = await client.post(
                    f"/v1/approvals/{regular}/resolve",
                    headers=headers,
                    json={"decision": "approve"},
                )
                assert response.status == 403
            answer = await rpc(
                socket,
                "request.respond",
                {
                    "prompt_id": regular,
                    "session_id": sid,
                    "execution_generation": generation,
                    "payload": {"decision": "approve"},
                },
            )
            if owner:
                assert answer["result"]["ok"] is True
            else:
                assert answer["error"]["code"] == 4003
            assert store.get_approval(regular)["status"] == (
                "approved" if owner else "pending"
            )
            denial = await client.post(
                f"/v1/approvals/{proposal}/resolve",
                headers=headers,
                json={"decision": "deny"},
            )
            assert denial.status == (200 if local else 404 if owner else 403)
            assert store.get_approval(proposal)["status"] == (
                "denied" if local else "pending"
            )
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_peer_receives_mutated_preferences_live_and_in_replay(tmp_path):
    store, hub = GatewayStore(tmp_path / "state"), SessionEventHub()
    sid = store.create_session()["session_id"]
    coordinator = RunCoordinator(
        store=store, hub=hub, executor=lambda *_: pytest.fail("No turns expected")
    )
    try:
        app = create_gateway_app(store=store, hub=hub, coordinator=coordinator)
        async with (
            TestClient(TestServer(app)) as client,
            client.ws_connect(CANONICAL_WS_PATH) as observer,
            client.ws_connect(CANONICAL_WS_PATH) as writer,
        ):
            snapshot = (await rpc(observer, "session.resume", {"session_id": sid}))[
                "result"
            ]
            saved = (
                await rpc(
                    writer,
                    "session.mutate",
                    {
                        "session_id": sid,
                        "expected_revision": snapshot["handle"]["revision"],
                        "title": "Updated elsewhere",
                        "pinned": True,
                        "unread": True,
                    },
                )
            )["result"]
            update = (await observer.receive_json(timeout=4))["params"]
            assert update["event"] == "session.updated"
            for key in (
                "title",
                "pinned",
                "unread",
                "revision",
                "session_id",
                "archived",
                "workspace",
            ):
                assert update["payload"][key] == saved[key]
            replay = (
                await rpc(
                    observer,
                    "session.events.since",
                    {"session_id": sid, "after_seq": snapshot["latest_seq"]},
                )
            )["result"]["events"]
            assert [row["payload"] for row in replay] == [update["payload"]]
    finally:
        coordinator.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("audience", ["owner", "remote", "lan", "guest"])
async def test_agent_and_delegate_transcripts_do_not_leak_to_restricted_observers(
    tmp_path, audience
):
    import asyncio

    from jaeger_gateway.global_events import GlobalEventBus

    owner = audience in {"owner", "remote"}
    policy = GatewayAuthPolicy(
        tokens={"guest": "guest:observer", "remote": "owner:token"},
        allow_loopback_unauthenticated=audience != "lan",
        allow_private_network_unauthenticated=audience == "lan",
    )
    headers = (
        {"Authorization": f"Bearer {audience}"}
        if audience in {"guest", "remote"}
        else {}
    )
    store, hub, bus = (
        GatewayStore(tmp_path / "state"),
        SessionEventHub(),
        GlobalEventBus(),
    )
    normal = store.create_session()["session_id"]
    store.append_message(normal, "user", "shared")
    store.append_message(
        normal, "assistant", "hiddenmarker", metadata={"source": "bot_dm"}
    )
    store.append_message(
        normal, "assistant", "hiddenmarker", metadata={"source": "subagent_handoff"}
    )
    internal = ["sess_jaeger_agents", "sess_bot_planner", "sess_subagent_one"]
    for sid in internal:
        store.create_session(session_id=sid)
        store.append_message(sid, "user", "hiddenmarker")
    coordinator = RunCoordinator(
        store=store, hub=hub, executor=lambda *_: pytest.fail("No turns expected")
    )
    try:
        app = create_gateway_app(
            store=store, hub=hub, coordinator=coordinator, auth=policy, global_bus=bus
        )
        async with (
            TestClient(TestServer(app), headers=headers) as client,
            client.ws_connect(CANONICAL_WS_PATH) as socket,
        ):
            listed = (await rpc(socket, "session.list", {}))["result"]["sessions"]
            assert {row["session_id"] for row in listed}.intersection(internal) == (
                set(internal) if owner else set()
            )
            assert next(
                row["message_count"] for row in listed if row["session_id"] == normal
            ) == (3 if owner else 1)
            search = await rpc(socket, "session.list", {"search": "hiddenmarker"})
            assert bool(search["result"]["sessions"]) == owner
            for sid in internal:
                for method in ("session.history", "session.resume", "session.create"):
                    frame = await rpc(socket, method, {"session_id": sid})
                    assert ("result" in frame) == owner, method
                for suffix in ("messages", "queue", "events?once=1"):
                    response = await client.get(f"/v1/sessions/{sid}/{suffix}")
                    assert response.status == (200 if owner else 404), suffix
            for path in (
                "/v1/chat/search?q=hiddenmarker",
                "/v1/chat/topics?q=hiddenmarker",
                f"/v1/sessions/{normal}/messages",
            ):
                response = await client.get(path)
                assert response.status == 200
                assert ("hiddenmarker" in await response.text()) == owner
            generation = hub.open_generation(normal)
            async with client.get("/v1/events/global") as live:
                await asyncio.wait_for(live.content.readuntil(b"\n\n"), timeout=3)
                for kind, sid in (
                    ("subagent.report", normal),
                    ("agent_session.message", normal),
                    ("bot.dm", "sess_bot_planner"),
                    ("session.updated", "sess_jaeger_agents"),
                ):
                    payload = {"session_id": sid, "text": "hiddenmarker"}
                    bus.publish(kind, payload)
                    hub.publish(normal, kind, payload, generation=generation)
                bus.publish("fixture.synced")
                assert (
                    b"hiddenmarker"
                    in await asyncio.wait_for(
                        live.content.readuntil(b"fixture.synced"), timeout=3
                    )
                ) == owner
            for path in ("/v1/events/recent", f"/v1/sessions/{normal}/events?once=1"):
                response = await client.get(path)
                body = await response.text()
                assert response.status == 200
                for kind in ("subagent.report", "agent_session.message", "bot.dm"):
                    assert (kind in body) == owner, kind
    finally:
        coordinator.close()
