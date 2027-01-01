"""Stage 3 fault-injection proofs: fail-isolated optional subsystems never wedge core chat."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
import threading
import time
from typing import Any

from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.contracts import CANONICAL_WS_PATH
from jaeger_gateway.runtime_modules.subsystem_supervisor import (
    OPTIONAL_SUBSYSTEMS,
    SubsystemSpec,
    SubsystemSupervisor,
)


async def _rpc_call(ws: Any, req_id: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
    await ws.send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
    while True:
        frame = await ws.receive_json(timeout=5.0)
        if frame.get("id") == req_id:
            return frame


@pytest.mark.asyncio
@pytest.mark.parametrize("fault_mode", ["disabled", "crashed", "hung"])
async def test_gateway_boots_fast_and_chat_stays_under_50ms_under_optional_worker_faults(
    tmp_path: Path,
    fault_mode: str,
) -> None:
    """Core Gateway boots <1.0s and serves /v1/rpc/ws <50ms even when all 3 optional workers fail/hang."""
    is_contended = bool(
        os.environ.get("CI") or os.environ.get("GITHUB_ACTIONS") or os.environ.get("PYTEST_XDIST_WORKER")
    )
    boot_budget_s = 3.0 if is_contended else 1.0
    rpc_budget_ms = 500.0 if is_contended else 50.0
    hang_gates: list[threading.Event] = []
    sup = SubsystemSupervisor()

    def _make_start(name: str) -> Any:
        def _start() -> None:
            if fault_mode == "hung":
                gate = threading.Event()
                hang_gates.append(gate)
                gate.wait(timeout=30.0)
            elif fault_mode == "crashed":
                raise RuntimeError(f"injected crash in {name}")

        return _start

    for name in OPTIONAL_SUBSYSTEMS:
        sup.register(
            SubsystemSpec(
                name=name,
                start_fn=_make_start(name),
                stop_fn=lambda: None,
                enabled=(fault_mode != "disabled"),
                startup_timeout_s=0.1,
            )
        )

    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()

    def execute(sid: str, prompt: str, gen: int, ev_hub: SessionEventHub) -> dict[str, Any]:
        ev_hub.publish(sid, "text.delta", {"delta": f"ok:{prompt}"}, generation=gen)
        return {"ok": True, "content": f"ok:{prompt}"}

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        t_boot_start = time.monotonic()
        app = create_gateway_app(
            store=store,
            coordinator=coordinator,
            hub=hub,
            subsystem_supervisor=sup,
        )
        async with TestClient(TestServer(app)) as client:
            health_res = await client.get("/health")
            boot_s = time.monotonic() - t_boot_start
            assert health_res.status == 200
            assert boot_s < boot_budget_s, f"Core Gateway boot exceeded {boot_budget_s:.1f}s ({boot_s:.3f}s) in mode={fault_mode}"

            # Wait for fast timeout/crash detection in the isolated supervisor threads
            sup.wait_settled(timeout_s=1.0)
            health = await (await client.get("/v1/health")).json()
            assert health["all_green"] is (fault_mode == "disabled")
            assert all(item["enabled"] is (fault_mode != "disabled") for item in health["subsystems"])
            details_res = await client.get("/v1/system/subsystems")
            assert details_res.status == 200
            details_body = await details_res.json()
            for name in OPTIONAL_SUBSYSTEMS:
                rec = details_body["subsystems"][name]
                assert rec["isolated"] is True
                assert rec["healthy"] is False
                assert rec["state"] == fault_mode

            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                ready = await ws.receive_json(timeout=2.0)
                assert ready["params"]["event"] == "gateway.ready"

                # Measure runtime.describe + session.create latency over /v1/rpc/ws (<50ms)
                t0 = time.monotonic()
                desc = await _rpc_call(ws, "r_desc", "runtime.describe", {})
                describe_ms = (time.monotonic() - t0) * 1000.0
                assert describe_ms < rpc_budget_ms, f"runtime.describe took {describe_ms:.1f}ms (budget {rpc_budget_ms:.0f}ms)"
                sub_map = {s["name"]: s for s in desc["result"]["subsystems"]}
                assert sub_map["sqlite_store"]["healthy"] is True
                assert sub_map["run_coordinator"]["healthy"] is True
                for name in OPTIONAL_SUBSYSTEMS:
                    assert sub_map[name]["isolated"] is True
                    assert sub_map[name]["healthy"] is False
                    assert sub_map[name]["enabled"] is (fault_mode != "disabled")

                created = await _rpc_call(ws, "r_create", "session.create", {"title": f"Stage3-{fault_mode}"})
                sid = created["result"]["handle"]["session_id"]

                t1 = time.monotonic()
                ack = await _rpc_call(
                    ws,
                    "r_sub",
                    "prompt.submit",
                    {"session_id": sid, "input_id": f"in_{fault_mode}", "prompt": "ping"},
                )
                submit_ms = (time.monotonic() - t1) * 1000.0
                assert ack["result"]["admitted"] is True
                assert submit_ms < rpc_budget_ms, f"prompt.submit took {submit_ms:.1f}ms (budget {rpc_budget_ms:.0f}ms)"

                # Verify full stream completion
                completed_content = ""
                while True:
                    ev = await ws.receive_json(timeout=3.0)
                    if ev.get("params", {}).get("event") == "message.complete":
                        completed_content = ev["params"]["payload"]["content"]
                        break
                assert completed_content == "ok:ping"
    finally:
        for gate in hang_gates:
            gate.set()
        coordinator.close()


@pytest.mark.asyncio
async def test_individual_worker_stop_and_hung_shutdown_never_deadlock_core(tmp_path: Path) -> None:
    """Stopping a hung worker whose stop hook also blocks still returns promptly without wedging chat."""
    stop_gate = threading.Event()
    sup = SubsystemSupervisor()

    sup.register(
        SubsystemSpec(
            name="embodiment",
            start_fn=lambda: None,
            stop_fn=lambda: stop_gate.wait(timeout=30.0),
            enabled=True,
            startup_timeout_s=0.5,
        )
    )
    sup.register(
        SubsystemSpec(
            name="autonomy",
            start_fn=lambda: None,
            stop_fn=lambda: None,
            enabled=True,
            startup_timeout_s=0.5,
        )
    )
    sup.register(
        SubsystemSpec(
            name="integrations",
            start_fn=lambda: None,
            stop_fn=lambda: None,
            enabled=True,
            startup_timeout_s=0.5,
        )
    )

    sup.start_all_nonblocking()
    sup.wait_settled(timeout_s=1.0)
    assert all(item["healthy"] for item in sup.snapshot())

    # Bounded stop must finish promptly even though embodiment's stop_fn hangs
    t0 = time.monotonic()
    sup.stop_subsystem("embodiment", timeout_s=0.15)
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0
    assert sup.detailed_status()["embodiment"]["state"] == "stopped"
    assert sup.detailed_status()["autonomy"]["state"] == "running"
    assert sup.detailed_status()["integrations"]["state"] == "running"

    stop_gate.set()
    sup.stop_all(timeout_s=0.2)
    assert all(v["state"] == "stopped" for v in sup.detailed_status().values())


def test_modular_runtime_isolates_all_optional_workers_when_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ModularGatewayRuntime registers all 3 canonical optional groups and respects disable flags."""
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    from jaeger_gateway.runtime import ModularGatewayRuntime

    t0 = time.monotonic()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    try:
        rt.subsystem_supervisor.start_all_nonblocking()
        boot_s = time.monotonic() - t0
        assert boot_s < 5.0
        rt.subsystem_supervisor.wait_settled(timeout_s=1.0)
        status = rt.subsystem_supervisor.detailed_status()
        assert set(status) == {*OPTIONAL_SUBSYSTEMS, "scheduler"}
        assert status["scheduler"]["state"] == "running"
        for name in OPTIONAL_SUBSYSTEMS:
            assert status[name]["state"] == "disabled"
            assert status[name]["isolated"] is True
            assert status[name]["healthy"] is False
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_new_install_can_run_a_routine_with_optional_workers_disabled(tmp_path, monkeypatch):
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_models import ReplayModel

    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.model = ReplayModel([{"content": "Routine completed."}], model_id="local/test")
    path = "/v1/sessions/sess_jaeger_chat/jobs"
    try:
        async with TestClient(TestServer(rt.build_app())) as client:
            response = await client.get(path)
            assert response.status == 200
            assert (await response.json())["jobs"] == []
            response = await client.post(path, json={"prompt": "Return the routine result.", "due_at": time.time() + 0.1})
            assert response.status == 201
            job_id = (await response.json())["job"]["job_id"]
            async with asyncio.timeout(5):
                while True:
                    response = await client.get(f"{path}/{job_id}")
                    job = (await response.json())["job"]
                    if job["status"] not in {"pending", "claimed", "running"}:
                        break
                    await asyncio.sleep(0.1)
            assert job["status"] == "done"
    finally:
        rt.close()
