"""Full wiring, ChassisProfile, E-Stop fail-closed, HIL honesty, and Core-only degradation tests."""

from __future__ import annotations

import ast
import importlib
from pathlib import Path
from typing import Any

import pytest
from jaeger_gateway.runtime_modules.embodiment_drivers_bridge import (
    OPTIONAL_EMBODIMENT_PACKAGES,
    EmbodimentDriverRegistry,
    build_embodiment_driver_registry,
)

BRIDGE_SOURCE_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "jaeger_gateway"
    / "runtime_modules"
    / "embodiment_drivers_bridge.py"
)


def test_bridge_has_zero_top_level_optional_package_imports() -> None:
    """Portable Core rule: optional packages must NEVER be imported at module top level."""
    tree = ast.parse(BRIDGE_SOURCE_PATH.read_text(encoding="utf-8"))
    forbidden = {"jaeger_hardware", "jaeger_droid", "jaeger_choreography", "jaeger_satellite"}
    found: set[str] = set()
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom) and not stmt.level and stmt.module:
            root = stmt.module.split(".")[0]
            if root in forbidden:
                found.add(root)
        elif isinstance(stmt, ast.Import):
            for alias in stmt.names:
                root = alias.name.split(".")[0]
                if root in forbidden:
                    found.add(root)
    assert not found, f"Forbidden top-level optional imports found: {sorted(found)}"


def test_default_wiring_is_dry_run_fail_closed_and_honestly_unverified() -> None:
    from jaeger_hardware import (
        ChassisProfile,
        DeviceRegistry,
        EStopLatch,
        SafetySupervisorDaemon,
        SerialTransportPort,
    )

    profile = ChassisProfile.from_mapping(
        {
            "profile_name": "desk-prototype",
            "node_id": "node-desk-01",
            "chassis_class": "gimbal",
            "bust_passive_shell": True,
            "mobility_enabled": False,
        }
    )
    latch = EStopLatch(auto_arm=False)
    sup = SafetySupervisorDaemon(estop_latch=latch)
    dev_reg = DeviceRegistry(profile=profile, boot_id=latch.boot_id)

    reg = build_embodiment_driver_registry(
        chassis_profile=profile,
        estop_latch=latch,
        safety_supervisor=sup,
        device_registry=dev_reg,
    )
    try:
        st = reg.status()
        assert st["dry_run"] is True
        assert st["hardware_verified"] is False
        assert st["hil_proof"] is None
        assert st["degraded"] is False
        assert st["missing_packages"] == []
        assert st["profile_name"] == "desk-prototype"

        # All 6 slots wired cleanly
        for slot_name in ("serial_transport", "bust", "mobility", "led_ring", "choreography", "satellite"):
            assert st["drivers"][slot_name]["available"] is True
            assert st["drivers"][slot_name]["dry_run"] is True
            assert st["drivers"][slot_name]["hardware_verified"] is False

        assert isinstance(reg.serial_transport, SerialTransportPort)
        assert reg.bust is not None
        assert reg.mobility is not None
        assert reg.led_ring is not None
        assert reg.choreography_player is not None
        assert reg.satellite is not None

        # Bust passive_shell=True and mobility_enabled=False fail closed by default
        assert st["drivers"]["bust"]["enabled"] is False
        assert st["drivers"]["bust"]["reason"] == "passive_shell_unverified"
        assert st["drivers"]["mobility"]["enabled"] is False
        assert st["drivers"]["mobility"]["reason"] == "disabled_by_profile"

        sup.arm(source="operator")
        bust_res = reg.dispatch_bust_pose({"head_pan": 10.0})
        assert bust_res["ok"] is False
        assert bust_res["reason"] == "passive_shell_unverified"

        mob_res = reg.dispatch_twist(0.2, 0.0)
        assert mob_res["ok"] is False
        assert mob_res["error"] == "mobility_disabled_by_profile"

        # Registered into SafetySupervisorDaemon and DeviceRegistry
        assert reg.bust.descriptor.device_id in sup.status()["registered_actuators"]
        assert reg.mobility.device_id in sup.status()["registered_mobility"]
        assert dev_reg.get_actuator(reg.bust.descriptor.device_id) is reg.bust
    finally:
        reg.close()


def test_chassis_profile_active_bust_mobility_led_choreography_and_satellite_wiring() -> None:
    from jaeger_hardware import ChassisProfile, EStopLatch, SafetySupervisorDaemon
    from jaeger_satellite import ServoTelemetry

    profile = ChassisProfile.from_mapping(
        {
            "profile_name": "jp01-bench-sim",
            "node_id": "jp01-sim-1",
            "chassis_class": "animatronic_bust",
            "bust_passive_shell": False,
            "mobility_enabled": True,
            "safety": {"min_obstacle_m": 0.50, "max_linear_mps": 0.55, "max_angular_rps": 1.0},
            "devices": [
                {"device_id": "bust_main", "kind": "bust", "label": "JP01 Bust", "passive": False},
                {"device_id": "base_diff", "kind": "mobility", "label": "JP01 Base"},
                {"device_id": "rings_dual", "kind": "led_ring", "led_count": 24, "ring_ids": ["left", "right"]},
            ],
        }
    )
    latch = EStopLatch(auto_arm=False)
    sup = SafetySupervisorDaemon(estop_latch=latch)
    sat_frames: list[Any] = []

    reg = EmbodimentDriverRegistry(
        chassis_profile=profile,
        estop_latch=latch,
        safety_supervisor=sup,
        dry_run=True,
        satellite_tokens={"sat-head-1": "secret-tok"},
    )
    try:
        sup.arm(source="operator")

        # 1. Bust pose dispatches cleanly through SafetySupervisor + DryRunSerialTransport
        bust_res = reg.dispatch_bust_pose({"head_pan": 20.0, "jaw": 0.5})
        assert bust_res["ok"] is True
        assert bust_res["dispatched_pose"]["head_pan"] == 20.0
        assert len(reg.serial_transport.sent_receipts()) >= 1

        # 2. Mobility dispatches velocity when clear and vetoes when obstacle < 0.50m
        ok_twist = reg.dispatch_twist(0.30, 0.10)
        assert ok_twist["ok"] is True
        assert ok_twist["confirmed_pose"]["linear_x_mps"] == 0.30

        veto = reg.mobility.update_proximity(min_distance_m=0.20)
        assert veto["vetoed"] is True
        blocked_twist = reg.dispatch_twist(0.30, 0.0)
        assert blocked_twist["ok"] is False
        assert "reflex_obstacle_too_close" in blocked_twist["reason"]

        # 3. LED ring emits frames over SerialLEDTransport -> DryRunSerialTransport
        led_res = reg.apply_led_state("thinking", tick=2, brightness=0.8)
        assert led_res["ok"] is True
        assert len(led_res["frames"]) == 2
        assert all(f["frame"]["state"] == "thinking" and not f["frame"]["estop_override"] for f in led_res["frames"])

        # 4. Choreography selects BUST_4DOF_LIMITS for animatronic_bust and plays custom clip cleanly
        from jaeger_choreography import TimelineClip, TimelineKeyframe

        assert "head_pan_deg" in reg.choreography_player.limits
        clip = TimelineClip(
            name="bust_greet",
            keyframes=(
                TimelineKeyframe(t_s=0.0, targets={"head_pan_deg": 12.0, "head_tilt_deg": 5.0}, cue="greet"),
                TimelineKeyframe(t_s=0.4, targets={"head_pan_deg": 0.0, "head_tilt_deg": 0.0}),
            ),
        )
        reg.choreography_library.register(clip)
        play_res = reg.play_choreography_clip("bust_greet", realtime=False)
        assert play_res["ok"] is True
        assert play_res["dispatched"] == 2
        assert len(reg.dry_run_choreography_log()) == 2

        # 5. Satellite pairing + command dispatch + closed-loop stall guard tripping global E-Stop!
        reg.satellite.register_connection(
            node_id="sat-head-1",
            token="secret-tok",
            kind="bust_mcu",
            sender=sat_frames.append,
        )
        sat_ok = reg.dispatch_satellite_command("sat-head-1", "actuator_cmd", {"pan": 10})
        assert sat_ok["ok"] is True and sat_ok["dispatched"] is True

        # Over-current stall sample MUST trip registry E-Stop fail-closed and broadcast estop frame!
        healthy, reason = reg.satellite.ingest_servo_telemetry(
            "sat-head-1",
            ServoTelemetry(servo_id="pan", requested_deg=10.0, confirmed_deg=0.0, current_ma=1400.0),
        )
        assert healthy is False
        assert "over_current" in reason
        assert reg.is_estop_active() is True
        assert any(f.kind == "estop" for f in sat_frames)
    finally:
        reg.close()


def test_estop_fail_closed_blocks_every_driver_and_dims_led_rings() -> None:
    from jaeger_hardware import ChassisProfile, EStopLatch, SafetySupervisorDaemon

    profile = ChassisProfile.from_mapping(
        {
            "profile_name": "estop-verify",
            "chassis_class": "gimbal",
            "bust_passive_shell": False,
            "mobility_enabled": True,
        }
    )
    latch = EStopLatch(auto_arm=False)
    sup = SafetySupervisorDaemon(estop_latch=latch)
    reg = build_embodiment_driver_registry(
        chassis_profile=profile,
        estop_latch=latch,
        safety_supervisor=sup,
        satellite_tokens={"sat-1": "tok-1"},
    )
    sat_frames: list[Any] = []
    try:
        sup.arm(source="operator")
        reg.satellite.register_connection(node_id="sat-1", token="tok-1", sender=sat_frames.append)

        estop_res = reg.engage_estop("bench_safety_test", source="operator")
        assert estop_res["ok"] is True
        assert estop_res["estop_engaged"] is True
        assert estop_res["satellites_notified"] == 1
        assert any(f.kind == "estop" for f in sat_frames)

        # Every actuation path MUST fail closed while E-Stop is engaged
        assert reg.dispatch_bust_pose({"head_pan": 5.0})["error"] == "estop_latched"
        assert reg.dispatch_twist(0.2, 0.0)["error"] == "estop_latched"
        assert reg.play_choreography_clip("nod")["error"] == "estop_latched"
        assert reg.dispatch_satellite_command("sat-1", "actuator_cmd", {"pan": 5})["error"] == "estop_latched"

        serial_rec = reg.serial_transport.write_frame(b"\x01\x02", opcode=0x05)
        assert serial_rec.ok is False and serial_rec.blocked_by_estop is True

        # LED ring MUST override any bright state to dimmed red estop (brightness <= 0.25)
        led_res = reg.apply_led_state("happy", brightness=1.0)
        assert led_res["ok"] is True
        assert led_res["estop_active"] is True
        for entry in led_res["frames"]:
            assert entry["frame"]["state"] == "estop"
            assert entry["frame"]["estop_override"] is True
            assert entry["frame"]["brightness"] <= 0.25

        # Non-operator release MUST be denied
        with pytest.raises(PermissionError):
            reg.release_estop(source="agent")
        assert reg.is_estop_active() is True

        # Operator release succeeds cleanly
        rel = reg.release_estop(source="operator")
        assert rel["ok"] is True and rel["estop_engaged"] is False
    finally:
        reg.close()


def test_hardware_verified_honesty_and_no_auto_open_serial() -> None:
    from jaeger_hardware import ChassisProfile

    profile = ChassisProfile.from_mapping({"profile_name": "jp01-hil", "chassis_class": "animatronic_bust"})

    # Even with a valid HIL proof, dry_run=True MUST keep hardware_verified=False
    valid_proof = {
        "verified": True,
        "bench_id": "hil-bench-a1",
        "verified_at": "2026-12-24T20:00:00Z",
        "profile_name": "jp01-hil",
    }
    reg_dry = build_embodiment_driver_registry(chassis_profile=profile, dry_run=True, hil_proof=valid_proof)
    assert reg_dry.hardware_verified is False
    assert reg_dry.status()["hardware_verified"] is False
    reg_dry.close()

    # dry_run=False WITHOUT proof -> hardware_verified=False AND PySerialTransport stays CLOSED (zero physical activation)
    reg_no_proof = build_embodiment_driver_registry(chassis_profile=profile, dry_run=False, hil_proof=None)
    assert reg_no_proof.hardware_verified is False
    assert reg_no_proof.serial_transport.is_open is False
    reg_no_proof.close()

    # dry_run=False WITH mismatched profile proof -> still hardware_verified=False
    bad_proof = {**valid_proof, "profile_name": "other-chassis"}
    reg_bad = build_embodiment_driver_registry(chassis_profile=profile, dry_run=False, hil_proof=bad_proof)
    assert reg_bad.hardware_verified is False
    reg_bad.close()

    # dry_run=False WITH valid matching HIL proof -> hardware_verified=True, serial STILL closed until explicitly opened
    reg_verified = build_embodiment_driver_registry(chassis_profile=profile, dry_run=False, hil_proof=valid_proof)
    assert reg_verified.hardware_verified is True
    assert reg_verified.status()["hardware_verified"] is True
    assert reg_verified.serial_transport.is_open is False
    reg_verified.close()


def test_core_only_graceful_degradation_when_optional_packages_absent() -> None:
    """In --profile core installs, missing optional packages must degrade gracefully without crashing."""

    def _core_only_loader(name: str) -> Any:
        if name.split(".")[0] in OPTIONAL_EMBODIMENT_PACKAGES:
            raise ImportError(f"Simulated Core-only install: {name} not installed")
        return importlib.import_module(name)

    reg = build_embodiment_driver_registry(
        chassis_profile={"profile_name": "core-macbook", "chassis_class": "desktop"},
        package_loader=_core_only_loader,
    )
    st = reg.status()
    assert st["dry_run"] is True
    assert st["hardware_verified"] is False
    assert st["degraded"] is True
    assert set(st["missing_packages"]) == set(OPTIONAL_EMBODIMENT_PACKAGES)
    assert st["installed_packages"] == []

    for slot_name in ("serial_transport", "bust", "mobility", "led_ring", "choreography", "satellite"):
        slot = st["drivers"][slot_name]
        assert slot["available"] is False
        assert slot["enabled"] is False
        assert slot["hardware_verified"] is False
        assert slot["reason"] == "package_not_installed"

    # All dispatch helpers return structured error dicts instead of raising
    assert reg.dispatch_bust_pose({"head_pan": 5.0})["ok"] is False
    assert reg.dispatch_twist(0.1, 0.0)["ok"] is False
    assert reg.apply_led_state("idle")["ok"] is False
    assert reg.play_choreography_clip("nod")["ok"] is False
    assert reg.dispatch_satellite_command("sat-1", "ping")["ok"] is False

    # Local E-Stop still latches and enforces fail-closed cleanly without jaeger-hardware
    reg.engage_estop("core_test", source="operator")
    assert reg.is_estop_active() is True
    assert reg.dispatch_bust_pose({"head_pan": 5.0})["error"] == "estop_latched"
    reg.release_estop(source="operator")
    assert reg.is_estop_active() is False


def test_partial_optional_package_degradation() -> None:
    """Only missing packages degrade; installed packages remain fully wired."""

    def _no_choreo_or_sat(name: str) -> Any:
        if name.split(".")[0] in ("jaeger_choreography", "jaeger_satellite"):
            raise ImportError(f"{name} absent")
        return importlib.import_module(name)

    reg = build_embodiment_driver_registry(package_loader=_no_choreo_or_sat)
    try:
        st = reg.status()
        assert st["degraded"] is True
        assert st["missing_packages"] == ["jaeger_choreography", "jaeger_satellite"]
        assert st["drivers"]["serial_transport"]["available"] is True
        assert st["drivers"]["bust"]["available"] is True
        assert st["drivers"]["mobility"]["available"] is True
        assert st["drivers"]["led_ring"]["available"] is True
        assert st["drivers"]["choreography"]["available"] is False
        assert st["drivers"]["satellite"]["available"] is False
    finally:
        reg.close()
