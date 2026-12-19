"""Tests for P1-2 / M4 Gateway reliability wiring (RunCoordinator, runtime, and HTTP routes)."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.delivery_ledger import DeliveryLedger
from jaeger_gateway.idle_restart import IdleRestartController
from jaeger_gateway.routes_reliability import DELIVERY_LEDGER_KEY, IDLE_RESTART_KEY
from jaeger_gateway.runtime_lock import RuntimeLock
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub


def _make_coordinator(tmp_path: Path, executor: Any, *, idle_restart: IdleRestartController | None = None) -> tuple[GatewayStore, RunCoordinator]:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(store=store, hub=hub, executor=executor, idle_restart=idle_restart)
    return store, coord


def test_coordinator_tracks_active_turn_and_drains_for_restart(tmp_path: Path) -> None:
    started = threading.Event()
    release = threading.Event()

    def executor(sid: str, prompt: str, gen: int, hub: SessionEventHub, images: Any = None) -> dict[str, Any]:
        started.set()
        assert release.wait(timeout=5.0)
        return {"ok": True, "content": f"echo:{prompt}"}

    idle = IdleRestartController(poll_interval_seconds=0.01)
    store, coord = _make_coordinator(tmp_path, executor, idle_restart=idle)
    try:
        sess = store.create_session(title="drain-test")
        rid, fut = coord.submit(sess["session_id"], "hello")
        assert started.wait(timeout=3.0)
        assert idle.status()["active"]["turn"] == [rid]

        async def _run_drain() -> Any:
            drain_task = asyncio.create_task(idle.request_restart(reason="test_drain", drain_timeout_seconds=3.0))
            await asyncio.sleep(0.05)
            assert not drain_task.done()
            assert idle.state == "draining"
            # New turns are rejected while draining
            with pytest.raises(RuntimeError, match="draining"):
                coord.submit(sess["session_id"], "blocked while draining")
            # Replay of already-admitted request_id still returns the live future
            replay_id, replay_fut, is_replay = coord.submit_with_receipt(sess["session_id"], "hello", request_id=rid)
            assert is_replay is True
            assert replay_id == rid
            assert replay_fut is fut
            release.set()
            return await drain_task

        drain_res = asyncio.run(_run_drain())
        assert drain_res.drained is True
        assert drain_res.timed_out is False
        assert fut.result(timeout=2.0)["content"] == "echo:hello"
        assert idle.active_count() == 0
    finally:
        release.set()
        coord.close()


def test_coordinator_interrupt_releases_dropped_turn_from_idle_restart(tmp_path: Path) -> None:
    started = threading.Event()
    release = threading.Event()

    def executor(sid: str, prompt: str, gen: int, hub: SessionEventHub, images: Any = None) -> dict[str, Any]:
        if prompt == "first":
            started.set()
            release.wait(timeout=5.0)
        return {"ok": True, "content": prompt}

    idle = IdleRestartController(poll_interval_seconds=0.01)
    store, coord = _make_coordinator(tmp_path, executor, idle_restart=idle)
    try:
        sess = store.create_session(title="interrupt-test")
        _r1, f1 = coord.submit(sess["session_id"], "first")
        assert started.wait(timeout=3.0)
        r2, f2 = coord.submit(sess["session_id"], "queued-to-drop")
        assert r2 in idle.status()["active"]["turn"]
        _r3, f3 = coord.submit(sess["session_id"], "superseding", multitask_strategy="interrupt")
        assert f2.result(timeout=2.0)["verdict"] == "interrupted"
        assert r2 not in idle.status()["active"]["turn"]
        release.set()
        assert f1.result(timeout=3.0)["ok"] is True
        assert f3.result(timeout=3.0)["content"] == "superseding"
        assert idle.active_count() == 0
    finally:
        release.set()
        coord.close()


def test_reliability_routes_status_drain_cancel_and_ledger_recover(tmp_path: Path) -> None:
    async def _scenario() -> None:
        idle = IdleRestartController(poll_interval_seconds=0.01)
        ledger = DeliveryLedger(tmp_path / "delivery_ledger.sqlite3")
        store = GatewayStore(tmp_path / "gateway.sqlite3")
        hub = SessionEventHub()
        coord = RunCoordinator(
            store=store,
            hub=hub,
            executor=lambda sid, prompt, gen, hub, images=None: {"ok": True, "content": prompt},
            idle_restart=idle,
        )
        app = create_gateway_app(
            store=store,
            coordinator=coord,
            hub=hub,
            idle_restart=idle,
            delivery_ledger=ledger,
        )
        assert app[IDLE_RESTART_KEY] is idle
        assert app[DELIVERY_LEDGER_KEY] is ledger

        headers: dict[str, str] = {}
        try:
            with RuntimeLock(tmp_path, instance_id="gw-test"):
                async with TestClient(TestServer(app)) as client:
                    # Enqueue + claim an obligation so it sits in_flight
                    ob, _created = ledger.enqueue(channel="matrix", target="!room:example", direction="outbound", dedupe_key="k1", payload={"text": "hi"})
                    claimed = ledger.claim_due(limit=5, owner="worker-old")
                    assert len(claimed) == 1
                    assert claimed[0].obligation_id == ob.obligation_id

                    # GET /v1/system/reliability reports idle_restart, ledger stats, and runtime_lock owner
                    r = await client.get("/v1/system/reliability", headers=headers)
                    assert r.status == 200
                    data = await r.json()
                    assert data["ok"] is True
                    assert data["idle_restart"]["state"] == "running"
                    assert data["delivery_ledger"]["in_flight"] == 1
                    assert data["runtime_lock"]["instance_id"] == "gw-test"
                    assert isinstance(data["runtime_lock"]["pid"], int)

                    # GET /v1/system/delivery-ledger filters and lists obligations
                    r = await client.get("/v1/system/delivery-ledger?status=in_flight&channel=matrix", headers=headers)
                    assert r.status == 200
                    ld = await r.json()
                    assert len(ld["obligations"]) == 1
                    assert ld["obligations"][0]["obligation_id"] == ob.obligation_id

                    # Invalid status returns 400
                    r = await client.get("/v1/system/delivery-ledger?status=bogus", headers=headers)
                    assert r.status == 400

                    # POST /v1/system/delivery-ledger/recover moves in_flight -> pending
                    r = await client.post("/v1/system/delivery-ledger/recover", json={"owner": "worker-old"}, headers=headers)
                    assert r.status == 200
                    rec = await r.json()
                    assert rec["recovered"] == 1
                    assert rec["stats"]["pending"] == 1
                    assert rec["stats"]["in_flight"] == 0

                    # Drain times out with 409 when active work remains, then cancel restores running
                    idle.begin_work("subagent", "sub-1")
                    r = await client.post("/v1/system/restart/drain", json={"reason": "upgrade", "drain_timeout_seconds": 0.05}, headers=headers)
                    assert r.status == 409
                    dr = await r.json()
                    assert dr["drained"] is False
                    assert dr["timed_out"] is True
                    assert dr["remaining"]["subagent"] == ["sub-1"]

                    r = await client.post("/v1/system/restart/cancel", headers=headers)
                    assert r.status == 200
                    cn = await r.json()
                    assert cn["cancelled"] is True
                    assert cn["status"]["state"] == "running"

                    # Once work completes, drain succeeds with 200
                    idle.end_work("subagent", "sub-1")
                    r = await client.post("/v1/system/restart/drain", json={"reason": "upgrade", "drain_timeout_seconds": 1.0}, headers=headers)
                    assert r.status == 200
                    dr2 = await r.json()
                    assert dr2["drained"] is True
                    assert dr2["status"]["state"] == "ready"
        finally:
            coord.close()
            ledger.close()
    
    asyncio.run(_scenario())


def test_reliability_routes_reject_non_owner_actor(tmp_path: Path) -> None:
    async def _scenario() -> None:
        store = GatewayStore(tmp_path / "gateway.sqlite3")
        hub = SessionEventHub()
        coord = RunCoordinator(
            store=store,
            hub=hub,
            executor=lambda sid, prompt, gen, hub, images=None: {"ok": True, "content": prompt},
        )
        app = create_gateway_app(
            store=store,
            coordinator=coord,
            hub=hub,
        )
        # Override actor to a non-owner remote principal
        from aiohttp import web
        from jaeger_gateway.routes_helpers import ACTOR_KEY
        @web.middleware
        async def _force_guest(req: web.Request, handler: Any) -> web.StreamResponse:
            req[ACTOR_KEY] = "guest:remote"
            return await handler(req)
        app.middlewares.append(_force_guest)
        headers: dict[str, str] = {}
        try:
            async with TestClient(TestServer(app)) as client:
                for method, path in (
                    ("GET", "/v1/system/reliability"),
                    ("POST", "/v1/system/restart/drain"),
                    ("POST", "/v1/system/restart/cancel"),
                    ("GET", "/v1/system/delivery-ledger"),
                    ("POST", "/v1/system/delivery-ledger/recover"),
                ):
                    r = await client.request(method, path, headers=headers)
                    assert r.status == 403, f"{method} {path} returned {r.status}"
        finally:
            coord.close()
    
    asyncio.run(_scenario())
