"""Tests for H18 global E-Stop status, event emission, and dispatch/routine pause gating."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_orchestration import ResourceGovernor


class _RecordingBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        self.events.append((event_type, dict(payload)))


@pytest.mark.asyncio
async def test_estop_get_and_pauses_dispatch_and_routines(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.db")
    hub = SessionEventHub()
    async def _noop_exec(*_args: Any, **_kwargs: Any) -> str:
        return 'ok'

    coordinator = RunCoordinator(store=store, hub=hub, executor=_noop_exec)
    governor = ResourceGovernor(memory_cap_gb=24.0, idle_cooldown_s=60.0)
    bus = _RecordingBus()
    dispatched: list[dict[str, Any]] = []
    routine_runs: list[tuple[str, Any]] = []
    webhook_runs: list[tuple[str, str, Any]] = []

    def _subagents(action: str, body: dict[str, Any]) -> dict[str, Any]:
        if action == "dispatch":
            dispatched.append(dict(body))
            return {"ok": True, "dispatched": True}
        return {"ok": True}

    def _run_routine(rid: str, payload: Any = None) -> dict[str, Any]:
        routine_runs.append((rid, payload))
        return {"ok": True, "routine_id": rid}

    def _trigger_webhook(rid: str, token: str, payload: Any = None) -> dict[str, Any]:
        webhook_runs.append((rid, token, payload))
        return {"ok": True, "routine_id": rid}

    app = create_gateway_app(
        store=store,
        hub=hub,
        coordinator=coordinator,
        governor=governor,
        global_bus=bus,
        autonomy_subagents_handler=_subagents,
        grokbot_team={
            "run_routine_now": _run_routine,
            "trigger_routine_webhook": _trigger_webhook,
        },
    )

    async with TestServer(app) as server, TestClient(server) as client:
        # Initially clear
        r0 = await client.get("/v1/system/estop")
        assert r0.status == 200
        d0 = await r0.json()
        assert d0["ok"] is True
        assert d0["active"] is False
        assert d0["dispatch_paused"] is False
        assert d0["reason"] == ""

        # Dispatch & routine run work before E-Stop
        ok_disp = await client.post("/v1/autonomy/dispatch", json={"goal": "check status"})
        assert ok_disp.status == 200
        assert len(dispatched) == 1

        ok_rt = await client.post("/v1/routines/rt-1/run", json={"note": "manual"})
        assert ok_rt.status == 200
        assert len(routine_runs) == 1

        ok_wh = await client.post("/v1/routines/rt-1/webhook?token=tok", json={"ev": 1})
        assert ok_wh.status == 200
        assert len(webhook_runs) == 1

        # Engage E-Stop
        on = await client.post("/v1/system/estop", json={"active": True, "reason": "operator_halt"})
        assert on.status == 200
        on_data = await on.json()
        assert on_data["ok"] is True
        assert on_data["active"] is True
        assert on_data["dispatch_paused"] is True
        assert on_data["reason"] == "operator_halt"
        assert any(
            ev == "system.estop_changed" and pl.get("active") is True and pl.get("reason") == "operator_halt"
            for ev, pl in bus.events
        )

        # GET /v1/system/estop reflects active state & reason
        r1 = await client.get("/v1/system/estop")
        assert r1.status == 200
        d1 = await r1.json()
        assert d1["active"] is True
        assert d1["dispatch_paused"] is True
        assert d1["reason"] == "operator_halt"

        # Dispatch, manual routine run, and webhook routine trigger all refused with 409 estop_active
        blk_disp = await client.post("/v1/autonomy/dispatch", json={"goal": "should block"})
        assert blk_disp.status == 409
        assert (await blk_disp.json())["error"] == "estop_active"
        assert len(dispatched) == 1

        blk_rt = await client.post("/v1/routines/rt-1/run", json={"note": "should block"})
        assert blk_rt.status == 409
        assert (await blk_rt.json())["error"] == "estop_active"
        assert len(routine_runs) == 1

        blk_wh = await client.post("/v1/routines/rt-1/webhook?token=tok", json={"ev": 2})
        assert blk_wh.status == 409
        assert (await blk_wh.json())["error"] == "estop_active"
        assert len(webhook_runs) == 1

        # Release E-Stop
        off = await client.post("/v1/system/estop", json={"active": False})
        assert off.status == 200
        off_data = await off.json()
        assert off_data["active"] is False
        assert off_data["dispatch_paused"] is False
        assert off_data["reason"] == ""
        assert bus.events[-1] == (
            "system.estop_changed",
            {"active": False, "dispatch_paused": False, "reason": ""},
        )

        # GET reflects cleared state and dispatch/routines resume
        r2 = await client.get("/v1/system/estop")
        assert (await r2.json())["active"] is False

        resumed = await client.post("/v1/autonomy/dispatch", json={"goal": "after release"})
        assert resumed.status == 200
        assert len(dispatched) == 2

        resumed_rt = await client.post("/v1/routines/rt-1/run", json={"note": "after release"})
        assert resumed_rt.status == 200
        assert len(routine_runs) == 2
