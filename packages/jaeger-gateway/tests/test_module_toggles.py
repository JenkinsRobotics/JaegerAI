"""Tests for persisted hot-toggle ModuleToggleRegistry and /v1/system/modules routes."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, ModuleToggleRegistry, RunCoordinator, SessionEventHub, create_gateway_app


def test_module_registry_defaults_persistence_and_corrupt_recovery(tmp_path: Path) -> None:
    reg = ModuleToggleRegistry(tmp_path)
    snap = reg.snapshot()
    assert snap["ok"] is True
    assert snap["preset"] == "assistant"
    # Fresh Assistant Mode keeps hardware inputs OFF and standard interfaces ON
    assert snap["modules"]["voice_duplex"]["enabled"] is False
    assert snap["modules"]["camera_gimbal"]["enabled"] is False
    assert snap["modules"]["live_vision"]["enabled"] is False
    assert snap["modules"]["stream_deck"]["enabled"] is True
    assert snap["modules"]["webui_surface"]["enabled"] is True

    # Apply Droid preset and verify persistence across restart
    snap2, changed = reg.apply_preset("droid")
    assert snap2["preset"] == "droid"
    assert changed["voice_duplex"] is True
    assert changed["camera_gimbal"] is True
    assert reg.path.is_file()

    reloaded = ModuleToggleRegistry(tmp_path)
    assert reloaded.snapshot()["preset"] == "droid"
    assert reloaded.is_enabled("voice_duplex") is True
    assert reloaded.is_enabled("camera_gimbal") is True

    # Cycle preset: droid -> privacy -> assistant -> voice
    s_priv, _ = reloaded.cycle_preset()
    assert s_priv["preset"] == "privacy"
    assert s_priv["modules"]["camera_gimbal"]["enabled"] is False
    assert s_priv["modules"]["voice_duplex"]["enabled"] is False

    s_asst, _ = reloaded.cycle_preset()
    assert s_asst["preset"] == "assistant"

    # Corrupt file falls back cleanly without crashing
    reg.path.write_text("{corrupt json", encoding="utf-8")
    recovered = ModuleToggleRegistry(tmp_path)
    assert recovered.snapshot()["preset"] == "assistant"


@pytest.mark.asyncio
async def test_gateway_system_modules_routes_side_effects_and_estop_guard(tmp_path: Path) -> None:
    from jaeger_orchestration import ResourceGovernor

    store = GatewayStore(tmp_path / "gw_mods.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda sid, prompt, gen, h: {"verdict": "complete", "content": prompt},
    )
    governor = ResourceGovernor()
    registry = ModuleToggleRegistry(tmp_path)

    events: list[tuple[str, dict]] = []

    class FakeBus:
        def publish(self, name: str, payload: dict) -> None:
            events.append((name, payload))

    droid_calls: list[str] = []

    class FakeDroid:
        def __init__(self) -> None:
            self._awake = False

        def status(self) -> dict:
            return {"awake": self._awake, "sleeping": not self._awake}

        def wake(self, reason: str = "") -> dict:
            droid_calls.append(f"wake:{reason}")
            self._awake = True
            return {"ok": True, "awake": True}

        def sleep(self, reason: str = "") -> dict:
            droid_calls.append(f"sleep:{reason}")
            self._awake = False
            return {"ok": True, "awake": False, "sleeping": True}

    vision_state = {"running": False}
    lv_calls: list[str] = []
    lv_ctrl = {
        "status": lambda: {"status": {"running": vision_state["running"]}},
        "start": lambda: (lv_calls.append("start"), vision_state.update(running=True), {"ok": True})[2],
        "stop": lambda: (lv_calls.append("stop"), vision_state.update(running=False), {"ok": True})[2],
    }

    app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        governor=governor,
        modules_registry=registry,
        global_bus=FakeBus(),
        droid_embodiment=FakeDroid(),
        live_vision_controller=lv_ctrl,
    )
    try:
        async with TestClient(TestServer(app)) as client:
            r0 = await client.get("/v1/system/modules")
            assert r0.status == 200
            d0 = await r0.json()
            assert d0["preset"] == "assistant"
            assert d0["modules"]["camera_gimbal"]["available"] is True
            assert d0["modules"]["camera_gimbal"]["running"] is False

            # Grant camera_enabled opt-in, then switch to Droid preset -> wakes camera + starts live vision + emits SSE event
            assert (await client.put("/v1/perception/policy", json={"camera_enabled": True})).status == 200
            r1 = await client.post("/v1/system/modules", json={"preset": "droid"})
            assert r1.status == 200
            d1 = await r1.json()
            assert d1["preset"] == "droid"
            assert d1["modules"]["camera_gimbal"]["enabled"] is True
            assert d1["modules"]["camera_gimbal"]["running"] is True
            assert d1["modules"]["live_vision"]["running"] is True
            assert "wake:module_enabled" in droid_calls
            assert "start" in lv_calls
            assert any(name == "module.state_changed" for name, _ in events)

            # Disable camera_gimbal individually -> parks gimbal cleanly
            r2 = await client.post("/v1/system/modules/camera_gimbal", json={"enabled": False})
            assert r2.status == 200
            d2 = await r2.json()
            assert d2["modules"]["camera_gimbal"]["enabled"] is False
            assert d2["modules"]["camera_gimbal"]["running"] is False
            assert "sleep:module_disabled" in droid_calls

            # Latch E-Stop -> enabling camera_gimbal refuses physical wake (fail-closed)
            governor.trigger_estop("test_safety")
            r3 = await client.post("/v1/system/modules/camera_gimbal", json={"enabled": True})
            assert r3.status == 200
            d3 = await r3.json()
            assert d3["side_effects"]["camera_gimbal"]["error"] == "estop_active"
            assert d3["modules"]["camera_gimbal"]["running"] is False

            # Unknown module returns 400 cleanly
            r4 = await client.post("/v1/system/modules/nonexistent", json={"enabled": True})
            assert r4.status == 400
    finally:
        coord.close()
