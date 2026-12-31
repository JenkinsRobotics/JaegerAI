"""Acceptance tests for Lead-only user-channel message enforcement (E scenario 23)."""

from __future__ import annotations

from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.auth import GatewayAuthPolicy


@pytest.mark.asyncio
async def test_only_lead_and_user_may_write_to_user_chat_session(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    bus = GlobalEventBus()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *a, **k: {"content": "ok"})
    app = create_gateway_app(
        store=store,
        coordinator=coordinator,
        hub=hub,
        global_bus=bus,
        auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
    )
    try:
        user_sid = store.main_chat_session()["session_id"]
        async with TestClient(TestServer(app)) as client:
            for meta in (
                {"source": "worker", "agent_id": "ares", "speaker": "ares"},
                {"source": "teammate", "agent_id": "researcher"},
                {"source": "specialist", "speaker": "coder"},
                {"agent_id": "worker_7"},
            ):
                r = await client.post(
                    f"/v1/sessions/{user_sid}/messages",
                    json={"role": "assistant", "content": "UNMEDIATED_SPECIALIST_OUTPUT", "metadata": meta},
                )
                assert r.status == 403, meta
                assert (await r.json())["error"] == "lead_only_user_channel"

            assert store.list_messages(user_sid) == []

            # User writes still work
            r_user = await client.post(
                f"/v1/sessions/{user_sid}/messages",
                json={"role": "user", "content": "Hello Jaeger"},
            )
            assert r_user.status == 200

            # Lead writes still work
            r_lead = await client.post(
                f"/v1/sessions/{user_sid}/messages",
                json={"role": "assistant", "content": "Lead synthesized update", "metadata": {"agent_id": "jaeger"}},
            )
            assert r_lead.status == 200
            contents = [m["content"] for m in store.list_messages(user_sid)]
            assert contents == ["Hello Jaeger", "Lead synthesized update"]
    finally:
        coordinator.close()
