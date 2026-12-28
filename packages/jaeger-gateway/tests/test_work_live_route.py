"""GET /v1/work/live and coordinator active_runs()."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.runtime_modules.live_work_wiring import install_live_work


def _runtime(tmp_path: Path):
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    bus = GlobalEventBus()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *a, **k: {"content": "ok", "verdict": "complete"})
    rt = SimpleNamespace(
        store=store,
        hub=hub,
        global_bus=bus,
        coordinator=coordinator,
        state_dir=tmp_path,
        module_status=None,
        task_board=None,
        subagents=None,
    )
    install_live_work(rt)
    app = create_gateway_app(
        store=store,
        coordinator=coordinator,
        hub=hub,
        global_bus=bus,
        auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
    )
    return rt, coordinator, app


@pytest.mark.asyncio
async def test_work_live_route_returns_schema_and_cursor(tmp_path: Path) -> None:
    rt, coordinator, app = _runtime(tmp_path)
    try:
        rt.global_bus.publish("seed", {"n": 1})
        before = rt.global_bus.latest_seq()
        async with TestClient(TestServer(app)) as client:
            resp = await client.get("/v1/work/live")
            assert resp.status == 200
            body = await resp.json()
        assert body["ok"] is True
        snap = body["snapshot"]
        assert snap["schema"] == "jaeger.work.live.v1"
        assert snap["cursor"] == before
        assert snap["health"]["enabled"] is False
        assert isinstance(snap["runs"], list)
        assert isinstance(snap["plans"], list)
        assert isinstance(snap["receipts"], list)
        assert not (tmp_path / "self_repair").exists()
    finally:
        coordinator.close()


def test_active_runs_matches_active_sessions(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *a, **k: {"content": "ok"})
    try:
        assert coordinator.active_runs() == []
        sid = store.create_session(title="A")["session_id"]
        with coordinator._doorbell:
            coordinator._active_sessions.add(sid)
            coordinator._active_requests[sid] = "req_a"
            coordinator._active_generations[sid] = 3
        rows = coordinator.active_runs()
        assert rows == [{"session_id": sid, "request_id": "req_a", "generation": 3}]
        assert {row["session_id"] for row in rows} == set(coordinator._active_sessions)
    finally:
        coordinator.close()
