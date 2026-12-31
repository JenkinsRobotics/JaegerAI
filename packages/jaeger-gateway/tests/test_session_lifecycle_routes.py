"""Acceptance tests for Workstream B conversation lifecycle HTTP routes."""

from __future__ import annotations

from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.auth import GatewayAuthPolicy


def _make_app(tmp_path: Path):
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
    return store, hub, coordinator, app


@pytest.mark.asyncio
async def test_new_conversation_ends_parent_moves_home_and_exposes_fields(tmp_path: Path) -> None:
    store, hub, coordinator, app = _make_app(tmp_path)
    try:
        home = store.main_chat_session()
        old_sid = home["session_id"]
        store.append_message(old_sid, "user", "OLD_CANARY_ALPHA")

        async with TestClient(TestServer(app)) as client:
            resp = await client.post(f"/v1/sessions/{old_sid}/new-conversation", json={"title": "Fresh Start"})
            assert resp.status == 200
            body = await resp.json()
            assert body["ok"] is True
            assert body["fresh"] is True
            assert body["parent_session_id"] == old_sid
            assert body["agent_id"] == "jaeger"
            assert body["title"] == "Fresh Start"
            new_sid = body["session_id"]
            assert new_sid and new_sid != old_sid

        old_row = store.get_session(old_sid)
        new_row = store.get_session(new_sid)
        assert old_row is not None and old_row["lifecycle"] == "ended"
        assert old_row["successor_session_id"] == new_sid
        assert new_row is not None and new_row["lifecycle"] == "active"
        assert new_row["parent_session_id"] == old_sid
        assert new_row["generation"] == 1
        assert store.main_chat_session()["session_id"] == new_sid
        assert store.list_messages(new_sid) == []
        events = hub.replay_after(old_sid, after_seq=0)
        assert any(
            ev["event"] == "session.lifecycle.changed"
            and ev["payload"]["lifecycle"] == "ended"
            and ev["payload"]["successor_session_id"] == new_sid
            for ev in events
        )
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_reset_context_increments_generation_and_clears_digest(tmp_path: Path) -> None:
    store, hub, coordinator, app = _make_app(tmp_path)
    try:
        sid = store.create_session(title="ResetTarget")["session_id"]
        store.append_message(sid, "user", "RESET_CANARY_BETA")
        async with TestClient(TestServer(app)) as client:
            resp = await client.post(f"/v1/sessions/{sid}/reset-context", json={"reason": "unit"})
            assert resp.status == 200
            body = await resp.json()
            assert body["ok"] is True
            assert body["session_id"] == sid
            assert body["generation"] == 2
            assert body["context_reset_after_id"] >= 1

        row = store.get_session(sid)
        assert row is not None
        assert row["generation"] == 2
        assert row["lifecycle"] == "active"
        assert row["metadata"]["rolling_digest"] == []
        assert any(ev["event"] == "session.lifecycle.changed" for ev in hub.replay_after(sid, after_seq=0))
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_retire_archive_unarchive_and_branch_routes(tmp_path: Path) -> None:
    store, _, coordinator, app = _make_app(tmp_path)
    try:
        sid = store.create_session(title="BranchSource")["session_id"]
        m1 = store.append_message(sid, "user", "First turn")
        store.append_message(sid, "assistant", "First reply")
        store.append_message(sid, "user", "Second turn")

        async with TestClient(TestServer(app)) as client:
            r_branch = await client.post(f"/v1/sessions/{sid}/branch", json={"message_id": m1, "title": "Side Quest"})
            assert r_branch.status == 200
            b_body = await r_branch.json()
            assert b_body["parent_session_id"] == sid
            assert b_body["branch_point_message_id"] == m1
            assert len(store.list_messages(b_body["session_id"])) == 1
            assert store.get_session(sid)["lifecycle"] == "active"

            r_arch = await client.post(f"/v1/sessions/{sid}/archive", json={})
            assert r_arch.status == 200
            assert store.get_session(sid)["lifecycle"] == "archived"

            r_unarch = await client.post(f"/v1/sessions/{sid}/unarchive", json={})
            assert r_unarch.status == 200
            assert store.get_session(sid)["lifecycle"] == "active"

            r_ret = await client.post(f"/v1/sessions/{sid}/retire", json={"reason": "done"})
            assert r_ret.status == 200
            assert store.get_session(sid)["lifecycle"] == "retired"

            r_unarch_retired = await client.post(f"/v1/sessions/{sid}/unarchive", json={})
            assert r_unarch_retired.status == 409
    finally:
        coordinator.close()
