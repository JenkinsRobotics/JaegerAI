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
