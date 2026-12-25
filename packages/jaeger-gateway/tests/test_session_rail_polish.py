"""Tests for session rail polish: machine name, session enrichment, idle hide & auto-archive settings."""

from __future__ import annotations

import json
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayAuthPolicy, GatewayStore, RunCoordinator, SessionEventHub
from jaeger_gateway.routes_system_admin import _resolve_machine_name
from jaeger_gateway.routes_worktree_pool import WORKTREE_POOL_KEY
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.session_listing_policy import auto_archive_sessions, default_auto_archive_days


def test_resolve_machine_name_darwin_and_fallback(monkeypatch):
    _resolve_machine_name.cache_clear()
    monkeypatch.setattr("jaeger_gateway.machine_identity.sys.platform", "darwin")
    monkeypatch.setattr(
        "jaeger_gateway.machine_identity.subprocess.run",
        lambda *args, **kwargs: subprocess.CompletedProcess(args, 0, stdout="Studio Workstation\n", stderr=""),
    )
    assert _resolve_machine_name() == "Studio Workstation"

    _resolve_machine_name.cache_clear()
    monkeypatch.setattr(
        "jaeger_gateway.machine_identity.subprocess.run",
        lambda *args, **kwargs: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd="scutil", timeout=0.5)),
    )
    monkeypatch.setattr("jaeger_gateway.machine_identity.socket.gethostname", lambda: "dev-host.local")
    assert _resolve_machine_name() == "dev-host"

    _resolve_machine_name.cache_clear()
    monkeypatch.setattr("jaeger_gateway.machine_identity.sys.platform", "linux")
    monkeypatch.setattr("jaeger_gateway.machine_identity.socket.gethostname", lambda: "linux-box.example.com")
    assert _resolve_machine_name() == "linux-box"
    _resolve_machine_name.cache_clear()


@pytest.mark.asyncio
async def test_health_endpoints_expose_machine_name(tmp_path):
    store = GatewayStore(tmp_path / "gateway.db")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {})
    app = create_gateway_app(store=store, hub=hub, coordinator=coordinator)

    async with TestClient(TestServer(app)) as client:
        for path in ("/health", "/v1/health"):
            resp = await client.get(path)
            assert resp.status == 200, await resp.text()
            data = await resp.json()
            assert data["ok"] is True
            assert isinstance(data.get("machine_name"), str)
            assert data["machine_name"].strip() != ""


@pytest.mark.asyncio
async def test_sessions_enriched_with_worktree_agent_and_dispatcher(tmp_path):
    store = GatewayStore(tmp_path / "gateway.db")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {})

    main_sess = store.main_chat_session()
    ws_dir = tmp_path / "wt-workspace"
    ws_dir.mkdir()
    s_by_id = store.create_session(
        title="Feature branch work",
        metadata={"agent_id": "coder-bot"},
    )
    s_by_ws = store.create_session(
        title="Workspace matched work",
        workspace=str(ws_dir),
    )
    s_plain = store.create_session(title="Plain chat")

    fake_leases = [
        SimpleNamespace(
            branch="feat/session-rail",
            path=str(tmp_path / "wt-a"),
            owner_run="run_1",
            metadata={"session_id": s_by_id["session_id"]},
        ),
        SimpleNamespace(
            branch="",
            path=str(ws_dir),
            owner_run="run_2",
            metadata={},
        ),
    ]

    class FakePool:
        def list_leases(self, *, state=None):
            assert state == "active"
            return fake_leases

    app = create_gateway_app(store=store, hub=hub, coordinator=coordinator)
    app[WORKTREE_POOL_KEY] = FakePool()

    async with TestClient(TestServer(app)) as client:
        resp = await client.get("/v1/sessions")
        assert resp.status == 200, await resp.text()
        payload = await resp.json()
        assert payload["ok"] is True
        by_id = {row["session_id"]: row for row in payload["sessions"]}

        assert by_id[main_sess["session_id"]]["is_dispatcher"] is True
        assert by_id[main_sess["session_id"]]["agent_id"] == "jaeger"
        assert by_id[main_sess["session_id"]]["worktree"] is None

        assert by_id[s_by_id["session_id"]]["worktree"] == "feat/session-rail"
        assert by_id[s_by_id["session_id"]]["agent_id"] == "coder-bot"
        assert by_id[s_by_id["session_id"]]["is_dispatcher"] is False

        assert by_id[s_by_ws["session_id"]]["worktree"] == "wt-workspace"
        assert by_id[s_by_ws["session_id"]]["agent_id"] == "jaeger"
        assert by_id[s_by_ws["session_id"]]["is_dispatcher"] is False

        assert by_id[s_plain["session_id"]]["worktree"] is None
        assert by_id[s_plain["session_id"]]["agent_id"] == "jaeger"
        assert by_id[s_plain["session_id"]]["is_dispatcher"] is False


@pytest.mark.asyncio
async def test_sessions_enrichment_survives_broken_worktree_pool(tmp_path):
    store = GatewayStore(tmp_path / "gateway.db")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {})
    s_plain = store.create_session(title="Resilient chat")

    class BrokenPool:
        def list_leases(self, *, state=None):
            raise RuntimeError("pool sqlite locked")

    app = create_gateway_app(store=store, hub=hub, coordinator=coordinator)
    app[WORKTREE_POOL_KEY] = BrokenPool()

    async with TestClient(TestServer(app)) as client:
        resp = await client.get("/v1/sessions")
        assert resp.status == 200
        by_id = {row["session_id"]: row for row in (await resp.json())["sessions"]}
        assert by_id[s_plain["session_id"]]["worktree"] is None
        assert by_id[s_plain["session_id"]]["agent_id"] == "jaeger"
        assert by_id[s_plain["session_id"]]["is_dispatcher"] is False


@pytest.mark.asyncio
async def test_settings_idle_hide_hours_and_archive_days(tmp_path):
    store = GatewayStore(tmp_path / "gateway.db")
    app = create_gateway_app(
        store=store,
        coordinator=Mock(),
        hub=Mock(),
        auth=GatewayAuthPolicy(tokens={"owner-tok": "owner:test"}),
    )
    headers = {"Authorization": "Bearer owner-tok", "Content-Type": "application/json"}

    async with TestClient(TestServer(app)) as client:
        # Defaults include idle_hide_hours=24 and archive_days=0
        r = await client.post("/v1/settings/read", json={"tab": "sessions"}, headers=headers)
        assert r.status == 200
        res = (await r.json())["result"]
        assert res == {"archive_days": 0, "idle_hide_hours": 24, "start_view": "new"}

        # All valid idle_hide_hours values are accepted
        for hours in (12, 48, 168, 0, 24):
            r = await client.post(
                "/v1/settings/save",
                json={"tab": "sessions", "patch": {"idle_hide_hours": hours}},
                headers=headers,
            )
            assert r.status == 200
            assert (await r.json())["result"]["idle_hide_hours"] == hours

        # All valid archive_days values are accepted
        for days in (1, 3, 7, 30, 60, 90, 0):
            r = await client.post(
                "/v1/settings/save",
                json={"tab": "sessions", "patch": {"archive_days": days}},
                headers=headers,
            )
            assert r.status == 200
            assert (await r.json())["result"]["archive_days"] == days

        # Invalid values are rejected
        for bad_patch in (
            {"idle_hide_hours": 36},
            {"idle_hide_hours": False},
            {"idle_hide_hours": "24"},
            {"archive_days": 2},
            {"archive_days": True},
        ):
            r = await client.post(
                "/v1/settings/save",
                json={"tab": "sessions", "patch": bad_patch},
                headers=headers,
            )
            assert r.status == 400


def test_auto_archive_honors_persisted_archive_days_and_exemptions(tmp_path):
    store = GatewayStore(tmp_path / "gateway.db")
    now = time.time()
    two_days_ago = now - 2 * 86400.0

    main_sess = store.main_chat_session()
    stale = store.create_session(title="Stale 2d chat")
    pinned = store.create_session(title="Pinned 2d chat", metadata={"pinned": True})
    running = store.create_session(title="Running 2d chat")
    group = store.create_session(title="Group room", metadata={"kind": "group"})

    for s in (main_sess, stale, pinned, running, group):
        store.append_message(s["session_id"], "user", "hello")
        with store._connect() as conn:  # noqa: SLF001
            conn.execute(
                "UPDATE sessions SET updated_at = ? WHERE session_id = ?",
                (two_days_ago, s["session_id"]),
            )
    with store._connect() as conn:  # noqa: SLF001
        conn.execute("UPDATE sessions SET status = 'running' WHERE session_id = ?", (running["session_id"],))

    # Persist archive_days = 1 in nexus_preferences
    prefs = {
        "appearance": {"theme": "dark", "font_size": 14, "reduced_motion": False},
        "sessions": {"archive_days": 1, "idle_hide_hours": 24, "start_view": "new"},
        "notifications": {"sound": False, "desktop": False},
    }
    with store._connect() as conn:  # noqa: SLF001
        conn.execute("INSERT OR REPLACE INTO nexus_preferences(id, payload) VALUES(1, ?)", (json.dumps(prefs),))

    assert default_auto_archive_days(store) == 1.0
    archived = auto_archive_sessions(store, now=now)
    assert archived == [stale["session_id"]]

    # Verify exemptions remain unarchived
    for exempt in (main_sess, pinned, running, group):
        row = store.get_session(exempt["session_id"])
        assert row is not None
        assert row["status"] != "archived"
