"""Exercise stable reply admission and owner-local delivery receipts."""

from __future__ import annotations

from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_channels import ChannelHub
from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.runtime_modules.channel_bridge_service import handle_channel_inbound


@pytest.mark.asyncio
async def test_replayed_inbound_resumes_one_configured_reply_without_replaying_legacy_messages(tmp_path):
    store = GatewayStore(tmp_path / "gateway.sqlite")
    store.ingest_channel_message("telegram", "thread", "old", "Fixture", "Legacy message")
    store.ingest_channel_message("telegram", "thread", "new", "Fixture", "Please reply", auto_reply_requested=True)
    reopened = GatewayStore(tmp_path / "gateway.sqlite")
    hub = SessionEventHub()
    calls = []

    def execute(_sid, prompt, *_):
        calls.append(prompt)
        return {"ok": True, "verdict": "complete", "content": "One reply"}

    coordinator = RunCoordinator(store=reopened, hub=hub, executor=execute)
    channels = ChannelHub(tmp_path)
    rt = SimpleNamespace(store=reopened, coordinator=coordinator, channels=channels,
                         governor=SimpleNamespace(snapshot=lambda: {"estop_active": False}))
    try:
        await handle_channel_inbound(rt, "telegram", "thread", "old", "Fixture", "Legacy message", True)
        for _ in range(2):
            await handle_channel_inbound(rt, "telegram", "thread", "new", "Fixture", "Please reply", True)
        assert len(calls) == 1 and "Please reply" in calls[0]
        [message] = ChannelHub(tmp_path).list_outbox()
        assert message.status == "queued_for_approval" and message.body == "One reply"
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_http_replay_and_reconciliation_use_one_delivery(tmp_path):
    store, hub = GatewayStore(tmp_path / "gateway.sqlite"), SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {})
    channels = ChannelHub(tmp_path)
    called = []
    channels.register_adapter("telegram", lambda *args: called.append(args) or {"ok": False})
    try:
        async with TestClient(TestServer(create_gateway_app(store=store, hub=hub, coordinator=coordinator,
                                                            channel_hub=channels))) as client:
            payload = {"channel": "telegram", "recipient": "Fixture", "body": "One delivery"}
            for _ in range(2):
                response = await client.post("/v1/channels/send", json=payload, headers={"Idempotency-Key": "fixture"})
                assert response.status == 201
            [message] = channels.list_outbox()
            path = f"/v1/channels/messages/{message.message_id}"
            for _ in range(2):
                receipt = await (await client.post(path + "/approve", json={})).json()
                assert receipt["message"]["status"] == "delivery_unknown"
            receipt = await (await client.post(path + "/reconcile", json={"delivered": False})).json()
            assert receipt["message"]["status"] == "reviewed_not_sent"
            assert len(called) == 1
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_channel_drafts_list_edit_discard_and_approve_flow(tmp_path):
    store, hub = GatewayStore(tmp_path / "gateway.sqlite"), SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {})
    channels = ChannelHub(tmp_path)
    sent = []
    channels.register_adapter("telegram", lambda r, b: sent.append((r, b)) or {"delivered": True})
    try:
        async with TestClient(TestServer(create_gateway_app(
            store=store, hub=hub, coordinator=coordinator, channel_hub=channels,
        ))) as client:
            r1 = await client.post("/v1/channels/send", json={"channel": "telegram", "recipient": "alice", "body": "Draft A"})
            assert r1.status == 201
            mid_a = (await r1.json())["message"]["message_id"]

            r2 = await client.post("/v1/channels/send", json={"channel": "telegram", "recipient": "bob", "body": "Draft B"})
            assert r2.status == 201
            mid_b = (await r2.json())["message"]["message_id"]

            # List pending drafts
            listed = await (await client.get("/v1/channels/drafts")).json()
            assert listed["ok"] is True and listed["pending_count"] == 2
            assert {d["message_id"] for d in listed["drafts"]} == {mid_a, mid_b}

            # Edit Draft A then approve & send
            patched = await client.patch(f"/v1/channels/messages/{mid_a}", json={"recipient": "alice2", "body": "Edited A"})
            assert patched.status == 200
            pbody = await patched.json()
            assert pbody["message"]["recipient"] == "alice2" and pbody["message"]["body"] == "Edited A"

            approved = await client.post(f"/v1/channels/messages/{mid_a}/approve", json={})
            assert approved.status == 200
            assert (await approved.json())["message"]["status"] == "sent"
            assert sent == [("alice2", "Edited A")]

            # Editing or discarding an already-sent message returns 409
            assert (await client.patch(f"/v1/channels/messages/{mid_a}", json={"body": "late"})).status == 409
            assert (await client.post(f"/v1/channels/messages/{mid_a}/discard", json={})).status == 409

            # Discard Draft B and confirm approve cannot send it
            disc = await client.post(f"/v1/channels/messages/{mid_b}/discard", json={"reason": "not needed"})
            assert disc.status == 200
            dbody = await disc.json()
            assert dbody["message"]["status"] == "discarded"
            assert dbody["message"]["receipt"]["discard_reason"] == "not needed"
            assert (await (await client.post(f"/v1/channels/messages/{mid_b}/approve", json={})).json())["message"]["status"] == "discarded"
            assert len(sent) == 1

            # Pending drafts list is now empty; unknown id returns 404
            listed_after = await (await client.get("/v1/channels/drafts")).json()
            assert listed_after["pending_count"] == 0 and listed_after["drafts"] == []
            assert (await client.patch("/v1/channels/messages/msg_unknown", json={"body": "x"})).status == 404
            assert (await client.post("/v1/channels/messages/msg_unknown/discard", json={})).status == 404
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_channel_pairing_routes_and_inbound_authorization(tmp_path):
    store, hub = GatewayStore(tmp_path / "gateway.sqlite"), SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {})
    channels = ChannelHub(tmp_path)
    try:
        async with TestClient(TestServer(create_gateway_app(
            store=store, hub=hub, coordinator=coordinator, channel_hub=channels,
        ))) as client:
            pol = await client.put("/v1/channels/pairing/policy", json={"channel": "telegram", "policy": "pairing"})
            assert pol.status == 200
            assert (await pol.json())["policy"] == "pairing"

            inb1 = await client.post("/v1/channels/inbound", json={
                "channel": "telegram",
                "external_thread_id": "chat_77",
                "external_message_id": "m1",
                "sender": "tg_stranger",
                "body": "hello",
            })
            assert inb1.status == 403
            b1 = await inb1.json()
            assert b1["error"] == "sender_not_authorized" and b1["pairing_required"] is True
            code = b1["code"]
            assert isinstance(code, str) and len(code) == 8

            ov = await (await client.get("/v1/channels/pairing?channel=telegram")).json()
            assert ov["ok"] is True and ov["pending_count"] == 1 and ov["pending"][0]["code"] == code

            appr = await client.post("/v1/channels/pairing/approve", json={"code": code, "label": "Friend"})
            assert appr.status == 200
            assert (await appr.json())["approved"]["sender_id"] == "tg_stranger"

            inb2 = await client.post("/v1/channels/inbound", json={
                "channel": "telegram",
                "external_thread_id": "chat_77",
                "external_message_id": "m2",
                "sender": "tg_stranger",
                "body": "hello again",
            })
            assert inb2.status == 201

            rev = await client.delete("/v1/channels/pairing/approved/telegram/tg_stranger")
            assert rev.status == 200
            inb3 = await client.post("/v1/channels/inbound", json={
                "channel": "telegram",
                "external_thread_id": "chat_77",
                "external_message_id": "m3",
                "sender": "tg_stranger",
                "body": "after revoke",
            })
            assert inb3.status == 403

            req_r = await client.post("/v1/channels/pairing/request", json={"channel": "slack", "sender_id": "U123", "display_name": "Bob"})
            assert req_r.status == 201
            slack_code = (await req_r.json())["request"]["code"]
            deny_r = await client.post("/v1/channels/pairing/deny", json={"code": slack_code})
            assert deny_r.status == 200
            assert (await client.post("/v1/channels/pairing/approve", json={"code": slack_code})).status == 409
            assert (await client.post("/v1/channels/pairing/approve", json={"code": "ZZZZZZZZ"})).status == 404

            assert (await client.put("/v1/channels/pairing/policy", json={"channel": "slack", "policy": "allowlist"})).status == 200
            blocked = await client.post("/v1/channels/inbound", json={
                "channel": "slack", "external_thread_id": "C1", "external_message_id": "s1", "sender": "U999", "body": "hi",
            })
            assert blocked.status == 403
            assert (await blocked.json())["pairing_required"] is False
            add_r = await client.post("/v1/channels/pairing/approved", json={"channel": "slack", "sender_id": "U999", "label": "Ops"})
            assert add_r.status == 201
            ok_r = await client.post("/v1/channels/inbound", json={
                "channel": "slack", "external_thread_id": "C1", "external_message_id": "s2", "sender": "U999", "body": "hi",
            })
            assert ok_r.status == 201
    finally:
        coordinator.close()
