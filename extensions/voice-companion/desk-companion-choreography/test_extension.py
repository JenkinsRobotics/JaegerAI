"""Isolated pytest suite for extensions/voice-companion/desk-companion-choreography."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any


class _StubContext:
    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = dict(config or {})
        self.tools: dict[str, Any] = {}
        self.slots: list[tuple[str, str, Any, dict[str, Any]]] = []

    def register_tool(self, name: str, handler: Any = None, **_kwargs: Any) -> None:
        self.tools[name] = handler

    def register_slot(self, slot_type: str, name: str, impl: Any, **kwargs: Any) -> None:
        self.slots.append((slot_type, name, impl, kwargs))


def _load_module():
    entry = Path(__file__).parent / "extension.py"
    spec = importlib.util.spec_from_file_location("vc_desk_choreography_test", str(entry))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_fail_closed_defaults_and_explicit_unlock() -> None:
    mod = _load_module()
    planner = mod.DeskCompanionChoreographer()

    # Default call: estop_latched=True, motion_enabled=False -> blocked
    res_default = planner.compute_pose("listening_tilt", elapsed_s=0.6)
    assert res_default["actuate"] is False
    assert res_default["blocked_reason"] == "estop_latched"
    assert "preview_pose" in res_default
    assert "pose" not in res_default

    # Motion enabled but E-Stop still latched -> still blocked by estop_latched
    res_estop = planner.compute_pose("thinking_gaze", motion_enabled=True, estop_latched=True)
    assert res_estop["actuate"] is False
    assert res_estop["blocked_reason"] == "estop_latched"

    # E-Stop released but motion disabled -> blocked by motion_disabled
    res_disabled = planner.compute_pose("acknowledgment_nod", elapsed_s=0.2, motion_enabled=False, estop_latched=False)
    assert res_disabled["actuate"] is False
    assert res_disabled["blocked_reason"] == "motion_disabled"
    assert "preview_pose" in res_disabled

    # Explicit unlock: motion_enabled=True AND estop_latched=False -> actuate=True
    res_ok = planner.compute_pose("idle_breathe", elapsed_s=2.5, motion_enabled=True, estop_latched=False)
    assert res_ok["actuate"] is True
    assert res_ok["blocked_reason"] is None
    assert "pose" in res_ok
    assert res_ok["safety"]["hardware_active"] is False


def test_angular_bounds_clamping() -> None:
    mod = _load_module()
    planner = mod.DeskCompanionChoreographer()
    res = planner.compute_pose(
        "neutral_park",
        overrides={
            "yaw_deg": 999.0,
            "pitch_deg": -999.0,
            "roll_deg": 180.0,
            "antenna_left_deg": -120.0,
            "antenna_right_deg": 120.0,
            "body_yaw_deg": -90.0,
            "z_mm": 50.0,
        },
        motion_enabled=True,
        estop_latched=False,
    )
    pose = res["pose"]
    assert pose["yaw_deg"] == 35.0
    assert pose["pitch_deg"] == -20.0
    assert pose["roll_deg"] == 18.0
    assert pose["antenna_left_deg"] == -30.0
    assert pose["antenna_right_deg"] == 30.0
    assert pose["body_yaw_deg"] == -25.0
    assert pose["z_mm"] == 8.0


def test_register_and_teardown() -> None:
    mod = _load_module()
    ctx = _StubContext()
    mod.register(ctx)
    assert set(ctx.tools) == {"companion_compute_pose", "companion_choreography_status"}
    assert len(ctx.slots) == 1
    slot_type, slot_name, _impl, kw = ctx.slots[0]
    assert slot_type == "orchestrator"
    assert slot_name == "voice-desk-choreography"
    assert kw["priority"] == 40

    status = ctx.tools["companion_choreography_status"]({})
    assert status["default_motion_enabled"] is False
    assert status["default_estop_latched"] is True
    mod.teardown()
