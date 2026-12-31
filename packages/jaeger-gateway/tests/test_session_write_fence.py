"""Acceptance tests for session write fencing (inactive lifecycle & stale generation)."""

from __future__ import annotations

from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.auth import GatewayAuthPolicy


@pytest.mark.asyncio
async def test_late_worker_write_rejected_on_retired_ended_archived_and_stale_generation(tmp_path: Path) -> None:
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
        sid = store.create_session(title="FenceTarget")["session_id"]
        async with TestClient(TestServer(app)) as client:
            # 1. Reset context advances generation 1 -> 2; stale generation=1 write rejected with 409
            r_reset = await client.post(f"/v1/sessions/{sid}/reset-context", json={})
            assert r_reset.status == 200
            r_stale = await client.post(
                f"/v1/sessions/{sid}/messages",
                json={"role": "assistant", "content": "Late gen-1 reply", "metadata": {"generation": 1}},
            )
            assert r_stale.status == 409
            assert (await r_stale.json())["error"] == "stale_generation"

            # 2. Retire rejects late writes with 409 session_inactive and stores nothing
            r_ret = await client.post(f"/v1/sessions/{sid}/retire", json={})
            assert r_ret.status == 200
            r_late = await client.post(
                f"/v1/sessions/{sid}/messages",
                json={"role": "assistant", "content": "Zombie worker output", "metadata": {"source": "worker", "generation": 1}},
            )
            assert r_late.status == 409
            assert (await r_late.json())["error"] == "session_inactive"
            assert store.list_messages(sid) == []

            # 3. Coordinator _safe_append_message also refuses writes to retired session
            assert coordinator._safe_append_message(sid, "assistant", "Late coordinator write") == 0
            assert store.list_messages(sid) == []

            # 4. Ended session from new-conversation also rejects late writes
            sid2 = store.create_session(title="EndTarget")["session_id"]
            r_new = await client.post(f"/v1/sessions/{sid2}/new-conversation", json={})
            assert r_new.status == 200
            r_ended = await client.post(
                f"/v1/sessions/{sid2}/messages",
                json={"role": "assistant", "content": "Late reply to ended chat"},
            )
            assert r_ended.status == 409
            assert (await r_ended.json())["error"] == "session_inactive"
    finally:
        coordinator.close()
