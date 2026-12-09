"""Comprehensive end-to-end Droid OS acceptance test suite (Gates A01-A10, T0-T4 & Gateway/WS).

Runs 100% deterministically in headless CI using simulated drivers and isolated ``tmp_path``
state directories without touching any live Gateway or physical hardware.
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_authority import PolicyEngine
from jaeger_cognition import SpatialWorldStore, analyze_assistant_affect
from jaeger_contracts import (
    ActionProposal,
    ActuatorCommand,
    ActuatorCommandState,
    AutonomyMode,
    DecisionKind,
    DeviceHealthState,
    DroidPowerTier,
    HiveEnvelope,
    NodeIdentity,
    SensorPacket,
    SpatialObject,
    ToolResult,
    TransformStamped,
)
from jaeger_droid import (
    ExpressionSynchronizer,
    HeadlessVoiceService,
    HostDroidEmbodiment,
    LayeredMotionBlender,
    SimulatedAudioDuplex,
    SoundDoATracker,
)
from jaeger_gateway import GatewayAuthPolicy, ModularGatewayRuntime
from jaeger_hardware import (
    AnimatronicBustDriver,
    ChassisProfile,
    DeviceRegistry,
    EStopLatch,
    LoopbackSerialTransport,
    MobilityController,
    PowerManager,
    ReflexSafetyConfig,
    SafetySupervisorDaemon,
    SafetySupervisorSocketServer,
    SimulatedAnimatronicBustDriver,
    SimulatedDiffDriveDriver,
    SimulatedPowerDriver,
    send_supervisor_rpc,
)
from jaeger_loop import AgentLoop, CancelScope, TurnContext
from jaeger_orchestration import PriorityTier, ResourceGovernor
from jaeger_protocols import HiveMeshNode, InMemoryROS2Transport, ROS2ZenohBridge, sign_envelope
from jaeger_vision import LiveVisionReasoner, RollingFrameBuffer, SharedCameraHub, SimulatedCameraProducer

REPO_ROOT = Path(__file__).resolve().parents[2]


# ---------------------------------------------------------------------------
# A01 — Chassis independence, stable DeviceRegistry & cold-boot safety
# ---------------------------------------------------------------------------


def test_a01_chassis_profile_stable_device_ids_and_cold_boot_safety() -> None:
    sim_profile = ChassisProfile.load(REPO_ROOT / "examples" / "chassis" / "simulated-droid.yaml")
    hw_profile = ChassisProfile.load(REPO_ROOT / "examples" / "chassis" / "droid-001.yaml")

    assert sim_profile.profile_name == "simulated-droid"
    assert sim_profile.motion_default_armed is False
    assert hw_profile.motion_default_armed is False
    assert hw_profile.bust_passive_shell is True

    reg = DeviceRegistry(profile=hw_profile)
    # Before host probe: non-passive devices are offline, passive shell is passive (never ready!)
    bust = reg.get_device("animatronic_bust")
    assert bust is not None
    assert bust.status == DeviceHealthState.PASSIVE

    # Reconcile host probe in order A vs reversed order B — stable device IDs must match identically
    cam_a = {"unique_id": "uvc-cam-1", "name": "Front USB Camera", "model_id": "uvc_main"}
    cam_b = {"unique_id": "uvc-cam-2", "name": "Rear USB Camera", "model_id": "uvc_aux"}
    reg.reconcile_host_probe({"cameras": [cam_a, cam_b]})
    first_snap = {d.device_id: d.metadata.get("resolved_hw", {}).get("unique_id") for d in reg.list_devices()}

    reg.reconcile_host_probe({"cameras": [cam_b, cam_a]})
    second_snap = {d.device_id: d.metadata.get("resolved_hw", {}).get("unique_id") for d in reg.list_devices()}
    assert first_snap == second_snap

    # Removing hardware immediately marks device offline (never optimistically ready)
    reg.reconcile_host_probe({"cameras": []})
    cam_desc = reg.get_device("primary_camera")
    assert cam_desc is not None
    assert cam_desc.status == DeviceHealthState.OFFLINE


# ---------------------------------------------------------------------------
# A02 — Privacy & unified lifecycle stop
# ---------------------------------------------------------------------------


def test_a02_unified_privacy_stop_releases_handles_and_drops_stale_results() -> None:
    buf = RollingFrameBuffer(max_frames=6, max_total_mb=24.0)
    producer = SimulatedCameraProducer(device_id="cam_sim", frame_factory=lambda seq: f"scene_{seq}".encode())
    hub = SharedCameraHub(device_id="cam_sim", buffer=buf, producer=producer, poll_interval_s=0.02)

    published: list[tuple[str, dict[str, Any]]] = []
    entered_describe = threading.Event()
    release_slow = threading.Event()

    def _slow_describe(raw: bytes) -> str:
        entered_describe.set()
        release_slow.wait(timeout=0.35)
        return f"saw:{raw.decode(errors='ignore')}"

    reasoner = LiveVisionReasoner(
        buffer=buf,
        camera_hub=hub,
        publish=lambda ev, p: published.append((ev, dict(p))),
        describe_fn=_slow_describe,
        poll_interval_s=0.2,
        min_scene_gap_s=0.0,
    )
    duplex = SimulatedAudioDuplex()
    voice = HeadlessVoiceService(duplex=duplex)

    assert hub.start()["ok"] is True
    assert reasoner.start()["running"] is True
    assert voice.start()["ok"] is True
    entered_describe.wait(timeout=1.5)

    t0 = time.monotonic()
    # Signal slow describe right after stop sets stop_epoch so stop completes swiftly and drops late output
    threading.Timer(0.05, release_slow.set).start()
    reasoner.stop(reason="privacy_off")
    hub.stop(reason="privacy_off")
    voice.stop(reason="privacy_off")
    elapsed = time.monotonic() - t0

    assert elapsed < 2.0
    assert hub.running is False
    assert hub.active_owners == 0
    assert producer.handle_open is False
    assert buf.stats()["resident_frames"] == 0
    assert voice.running is False
    assert duplex.handle_open is False
    post_stop_obs = [p for ev, p in published if ev == "vision.observation" and p.get("label", "").startswith("saw:")]
    assert len(post_stop_obs) == 0


# ---------------------------------------------------------------------------
# A03 — Durable E-Stop, boot/arm fencing, zero queue replay & Authority gate
# ---------------------------------------------------------------------------


def test_a03_durable_estop_fencing_zero_movement_and_authority(tmp_path: Path) -> None:
    lock_path = tmp_path / "estop.lock"
    receipt_path = tmp_path / "receipts.jsonl"

    latch1 = EStopLatch(state_path=lock_path, receipt_log_path=receipt_path)
    assert latch1.engaged is False
    assert latch1.armed is False  # cold boot disarmed

    latch1.arm(source="operator")
    old_boot = latch1.boot_id
    old_epoch = latch1.arm_epoch
    assert latch1.armed is True

    # Engage durable E-Stop
    latch1.engage("hardware_fault", source="operator")
    assert latch1.engaged is True
    assert latch1.armed is False
    assert lock_path.is_file()

    # Simulated crash/restart: fresh EStopLatch MUST boot latched & disarmed
    latch2 = EStopLatch(state_path=lock_path, receipt_log_path=receipt_path)
    assert latch2.engaged is True
    assert latch2.armed is False
    assert latch2.boot_id != old_boot

    # Non-operator release MUST fail
    with pytest.raises(PermissionError):
        latch2.release(source="agent")
    assert latch2.engaged is True

    # HostDroidEmbodiment.sleep() under E-Stop dispatches ZERO gimbal commands
    hw_calls: list[list[str]] = []
    droid = HostDroidEmbodiment(
        probe_on_init=False,
        estop_latch=latch2,
        motion_enabled=True,
    )
    droid._dispatch_gimbal_hw = lambda *a, **kw: (hw_calls.append(list(map(str, a))), True)[1]  # type: ignore[method-assign]
    sleep_res = droid.sleep(reason="operator")
    assert sleep_res["ok"] is True
    assert sleep_res["hardware_dispatched"] is False
    assert sleep_res["park_skipped_reason"] == "estop_latched"
    assert hw_calls == []

    # Operator release leaves actuators DISARMED until explicit arm()
    latch2.release(source="operator")
    assert latch2.engaged is False
    assert latch2.armed is False

    # Stale command from previous boot/epoch MUST be rejected even after re-arm
    latch2.arm(source="operator")
    stale_boot_cmd = ActuatorCommand(
        device_id="bust_0",
        capability="set_pose",
        params={"head_pan": 10.0},
        boot_id=old_boot,
        arm_epoch=old_epoch,
    )
    rej = latch2.validate_command(stale_boot_cmd)
    assert rej is not None and rej.state == ActuatorCommandState.REJECTED
    assert "boot_id_mismatch" in rej.reason

    expired_cmd = ActuatorCommand(
        device_id="bust_0",
        capability="set_pose",
        params={"head_pan": 10.0},
        boot_id=latch2.boot_id,
        arm_epoch=latch2.arm_epoch,
        expires_at=time.time() - 5.0,
    )
    exp = latch2.validate_command(expired_cmd)
    assert exp is not None and exp.state == ActuatorCommandState.EXPIRED

    # Corrupt estop.lock fails CLOSED
    corrupt_path = tmp_path / "corrupt.lock"
    corrupt_path.write_text("{bad json", encoding="utf-8")
    latch_corrupt = EStopLatch(state_path=corrupt_path)
    assert latch_corrupt.engaged is True
    assert latch_corrupt.armed is False

    # Authority HardwareSafetyInspector cannot be bypassed by FULL_ACCESS or untrusted peers
    engine = PolicyEngine(embodiment_enabled=True)
    peer_res = engine.evaluate(
        ActionProposal(
            tool_name="droid_act",
            arguments={"action": "look_at", "pan_delta": 10},
            actor="peer:node-b",
            autonomy_mode=AutonomyMode.FULL_ACCESS,
        )
    )
    assert peer_res.decision == DecisionKind.DENY

    pwm_res = engine.evaluate(
        ActionProposal(
            tool_name="bust_act",
            arguments={"raw_pwm": 200},
            actor="owner:loopback",
            autonomy_mode=AutonomyMode.FULL_ACCESS,
        )
    )
    assert pwm_res.decision == DecisionKind.DENY

    motor_unapproved = engine.evaluate(
        ActionProposal(
            tool_name="mobility_cmd_vel",
            arguments={"linear_x_mps": 0.3},
            actor="owner:loopback",
            autonomy_mode=AutonomyMode.FULL_ACCESS,
            context={"owner_approved": False},
        )
    )
    assert motor_unapproved.decision == DecisionKind.REQUIRE_APPROVAL


# ---------------------------------------------------------------------------
# A04 — Single-owner camera hub & governed vision observations
# ---------------------------------------------------------------------------


def test_a04_single_owner_camera_hub_and_ten_scene_changes() -> None:
    now = [2000.0]
    buf = RollingFrameBuffer(max_frames=6, max_total_mb=24.0)
    producer = SimulatedCameraProducer(device_id="cam_0")
    hub = SharedCameraHub(device_id="cam_0", buffer=buf, producer=producer, poll_interval_s=1.0, clock=lambda: now[0])

    unsub_ui = hub.subscribe("ui_preview", kind="preview")

    observed: list[dict[str, Any]] = []
    reasoner = LiveVisionReasoner(
        buffer=buf,
        camera_hub=hub,
        publish=lambda ev, p: observed.append(dict(p)) if ev == "vision.observation" else None,
        describe_fn=lambda raw: f"observed:{raw.decode(errors='ignore')}",
        node_id="droid-test",
        boot_id="boot-test",
        observation_ttl_s=2.0,
        min_scene_gap_s=0.0,
        poll_interval_s=0.2,
        clock=lambda: now[0],
    )

    assert hub.start()["ok"] is True
    assert hub.active_owners == 1
    assert producer.open_count == 1

    # Push 10 distinct scenes — close UI preview after scene 4 and keep headless perception running
    for idx in range(10):
        if idx == 4:
            unsub_ui()
        now[0] += 0.25
        frame = hub.push_external_frame(f"scene_{idx}_payload".encode())
        assert frame is not None
        assert reasoner.step_once("0") is not None

    assert hub.active_owners == 1
    assert producer.open_count == 1
    assert len(observed) == 10
    assert buf.stats()["resident_frames"] <= 6
    assert observed[-1]["node_id"] == "droid-test"
    assert observed[-1]["boot_id"] == "boot-test"
    assert observed[-1]["privacy_class"] == "derived"
    assert reasoner.latest_observation()["stale"] is False

    now[0] += 5.0
    assert reasoner.latest_observation()["stale"] is True
    hub.stop()


# ---------------------------------------------------------------------------
# A05 — Headless voice, 10 turns, 20 barge-ins p95 <= 500ms, echo & mute
# ---------------------------------------------------------------------------


def test_a05_headless_voice_turns_barge_in_echo_and_mute() -> None:
    duplex = SimulatedAudioDuplex()
    turns: list[tuple[str, str]] = []
    prompts = [
        "Jaeger check the workshop lights",
        "Jaeger what is on the workbench",
        "Jaeger remind me to charge the battery pack",
        "Jaeger summarize today's telemetry",
        "Jaeger how much memory is available",
        "Jaeger list connected cameras",
        "Jaeger verify emergency stop status",
        "Jaeger check our scheduled build tasks",
        "Jaeger read the latest room observation",
        "Jaeger confirm voice session continuity",
    ]
    replies = [
        "Workshop illumination sensors are nominal.",
        "Detected soldering iron and multimeter.",
        "Battery reminder logged to local memory.",
        "All subsystem health indicators remain green.",
        "Twenty-two gigabytes of unified RAM free.",
        "Primary optical camera is online and streaming.",
        "Safety latch is clear and actuators disarmed.",
        "No overdue cron jobs remain in queue.",
        "The desk area has been quiet for two minutes.",
        "Continuous headless voice session confirmed.",
    ]
    voice = HeadlessVoiceService(
        duplex=duplex,
        session_id="sess_droid_headless",
        turn_runner=lambda sid, txt: (turns.append((sid, txt)), replies[len(turns) - 1])[1],
    )
    assert voice.start()["ok"] is True

    # 10 alternating user/assistant turns on the same session with UI closed
    for prompt in prompts:
        res = voice.handle_transcript(prompt, addressed=True)
        assert res["accepted"] is True, res
        assert res["session_id"] == "sess_droid_headless"
        assert res["spoken"] is True
        duplex.finish_playback(generation=duplex._active_playback_gen)
    assert len(turns) == 10

    # 10 unaddressed room chatter / own-playback echo rejections (including OwnVoiceGuard text match!)
    echo_text = voice.handle_transcript("Continuous headless voice session confirmed.", addressed=True)
    assert echo_text["accepted"] is False and "echo_rejected" in echo_text["reason"]
    echo_ref = voice.handle_transcript("Any playback leak", addressed=True, from_own_playback=True)
    assert echo_ref["accepted"] is False
    for i in range(8):
        chatter = voice.handle_transcript(f"background tv dialogue {i}", addressed=False)
        assert chatter["accepted"] is False
    assert len(turns) == 10

    # 20 repeated barge-in cancellations — p95 must be <= 500 ms
    for i in range(20):
        pb_gen = duplex.begin_playback_generation()
        duplex.enqueue_playback(f"Long assistant explanation number {i}", generation=pb_gen)
        assert duplex.playing is True
        res = voice.interrupt(reason=f"barge_{i}")
        assert res["ok"] is True
        assert duplex.playing is False
    st = voice.status()
    assert st["barge_ins"] >= 20
    assert st["barge_in_p95_ms"] <= 500.0

    # Explicit mute blocks live transcription
    voice.set_muted(True)
    muted_res = voice.handle_transcript("Jaeger can you hear me", addressed=True)
    assert muted_res["accepted"] is False
    assert muted_res["reason"] == "mic_muted"

    voice.stop()
    assert duplex.handle_open is False


# ---------------------------------------------------------------------------
# A06 — Governor preemption, real backend unload & mid-batch CancelScope
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a06_governor_eviction_and_cancel_scope_tool_batch() -> None:
    unloaded: list[tuple[str, str]] = []
    gov = ResourceGovernor(memory_cap_gb=24.0)
    gov.register_unload_hook("ollama", lambda model, reason: unloaded.append((model, reason)))

    ok, _ = gov.acquire_heavy_model(
        "gemma-vision",
        tier=PriorityTier.AWARENESS_SAFETY,
        owner_tag="awareness_vision",
        estimated_gb=12.0,
    )
    assert ok is True

    # OWNER_WORK preemption evicts resident awareness model and calls real unload hook
    gov.begin_owner_work(reason="owner_chat")
    assert unloaded == [("gemma-vision", "owner_preempt:owner_chat")]
    assert gov.snapshot()["eviction_count"] >= 1
    gov.end_owner_work()

    # CancelScope stops multi-tool batch execution cleanly mid-batch
    executed: list[str] = []
    scope = CancelScope()

    def _fake_invoke(_ctx: Any, name: str, _args: Any) -> ToolResult:
        executed.append(name)
        if name == "first_tool":
            scope.cancel("barge_in")
        return ToolResult(tool_name=name, ok=True, output=f"ran:{name}")

    loop = AgentLoop.__new__(AgentLoop)
    loop._is_read_only = lambda _name: False  # type: ignore[method-assign]
    loop._invoke_tool = _fake_invoke  # type: ignore[method-assign]
    ctx = TurnContext(session_id="sess_cancel", messages=[])
    results = loop._execute_tool_batch(
        ctx,
        [
            {"id": "1", "name": "first_tool", "arguments": {}},
            {"id": "2", "name": "second_tool", "arguments": {}},
        ],
        cancel_scope=scope,
    )
    assert executed == ["first_tool"]
    assert results[1][1].ok is False
    assert "CancelScope" in str(results[1][1].error)


# ---------------------------------------------------------------------------
# A07 — Power honesty (unknown != healthy) & progressive load shedding
# ---------------------------------------------------------------------------


def test_a07_power_unknown_honesty_and_progressive_load_shedding() -> None:
    now = [1000.0]
    drv = SimulatedPowerDriver(percent=None, telemetry_known=False, clock=lambda: now[0])
    pm = PowerManager(driver=drv, shutdown_reserve_min=10.0, stale_after_s=30.0, clock=lambda: now[0])
    shed_events: list[str] = []
    pm.register_shedding_hook("test_shed", lambda tier, _snap: shed_events.append(tier.value))

    # Absent telemetry MUST report UNKNOWN (never normal/healthy)
    s0 = pm.sample()
    assert s0.tier == DroidPowerTier.UNKNOWN
    assert s0.telemetry_known is False

    # Measured discharge: 80% @ 60W on 600Wh -> 480Wh / 60W = 480min - 10min reserve = 470min
    drv.set_state(percent=80.0, watts_draw=60.0, usable_wh=600.0, telemetry_known=True, charging=False)
    s_norm = pm.sample()
    assert s_norm.tier == DroidPowerTier.NORMAL
    assert s_norm.estimated_runtime_min == pytest.approx(470.0, abs=0.5)

    # Progressive discharge transitions: ECO -> LOW_POWER -> CRITICAL_SHUTDOWN
    drv.set_state(percent=35.0)
    assert pm.sample().tier == DroidPowerTier.ECO
    drv.set_state(percent=18.0)
    assert pm.sample().tier == DroidPowerTier.LOW_POWER
    drv.set_state(percent=8.0)
    assert pm.sample().tier == DroidPowerTier.CRITICAL_SHUTDOWN
    assert ["normal", "eco", "low_power", "critical_shutdown"] == shed_events[-4:]

    # Stale telemetry transitions back to UNKNOWN
    now[0] += 120.0
    s_stale = pm.sample()
    assert s_stale.tier == DroidPowerTier.UNKNOWN
    assert s_stale.stale is True


# ---------------------------------------------------------------------------
# A08 — Out-of-band Safety Supervisor watchdog, Bust HAL, Motion Blender & DoA
# ---------------------------------------------------------------------------


def test_a08_safety_supervisor_watchdog_bust_hal_motion_blender_and_doa(tmp_path: Path) -> None:
    # 1. Passive shell refuses actuation
    passive_bust = AnimatronicBustDriver(
        device_id="bust_passive",
        transport=LoopbackSerialTransport(),
        passive_shell=True,
    )
    assert passive_bust.descriptor.status == DeviceHealthState.PASSIVE
    rec_passive = passive_bust.execute(
        ActuatorCommand(device_id="bust_passive", capability="set_pose", params={"head_pan": 10.0})
    )
    assert rec_passive.state == ActuatorCommandState.REJECTED
    assert rec_passive.reason == "passive_shell_unverified"

    # 2. Out-of-band SafetySupervisorDaemon + Unix socket IPC + 250 ms dead-man watchdog
    bust = SimulatedAnimatronicBustDriver(device_id="sim_bust_0")
    sup = SafetySupervisorDaemon(
        state_path=tmp_path / "sup_estop.lock",
        receipt_log_path=tmp_path / "sup_receipts.jsonl",
        watchdog_timeout_s=0.12,
    )
    sup.register_actuator(bust)
    sock_path = Path(tempfile.gettempdir()) / f"jgr_sup_{os.getpid()}.sock"
    srv = SafetySupervisorSocketServer(sup, sock_path)
    srv.start()
    try:
        try:
            arm_resp = send_supervisor_rpc(sock_path, {"op": "arm", "source": "operator"})
        except PermissionError:
            # macOS Seatbelt sandbox blocks AF_UNIX connect; exercise exact RPC handler directly
            arm_resp = sup.handle_rpc({"op": "arm", "source": "operator"})
        assert arm_resp["ok"] is True and arm_resp["armed"] is True

        # Reachy-style ExpressionSynchronizer + LayeredMotionBlender + SoundDoATracker + Kokoro lip_marks
        expr = ExpressionSynchronizer(supervisor=sup, device_id="sim_bust_0")
        doa_status = expr.doa.update(22.0, speech_detected=True, confidence=0.92)
        assert doa_status["active_gaze_pan_deg"] == 22.0

        affect = analyze_assistant_affect("Awesome, everything passed cleanly!")
        recs = expr.apply_affect_now(affect, gaze_dx=0.3, gaze_dy=0.1)
        assert recs and recs[0].state == ActuatorCommandState.CONFIRMED

        lip_frames = expr.plan_lip_sync(lip_marks=[[0.0, 0.08, "p"], [0.1, 0.16, "f"]], rms_envelope=[(0.05, 0.4)])
        assert expr.enqueue(lip_frames) == len(lip_frames)
        expr.blender.set_gaze_offset(pan_deg=22.0)
        expr.blender.set_speech_rms(0.5)
        expr.blender.queue_primary_move({"head_tilt": 6.0}, duration_s=0.1)
        blend_rec = expr.blender.step(force=True)
        assert blend_rec is not None and blend_rec.ok is True

        # Barge-in cancels queued lip keyframes and snaps neutral
        barge_rec = expr.on_barge_in(reason="user_spoke")
        assert barge_rec is not None and barge_rec.ok is True
        assert expr.pending_count == 0
        assert bust.read_state()["confirmed_pose"]["jaw"] == 0.0

        # Stall-current fault trips protective FAULT
        bust.inject_stall_current("head_pan", 1200.0)
        sup.heartbeat("test")
        stall_rec = sup.dispatch(
            ActuatorCommand(
                device_id="sim_bust_0",
                capability="set_pose",
                params={"head_pan": 5.0},
                boot_id=sup.boot_id,
                arm_epoch=sup.arm_epoch,
            )
        )
        assert stall_rec.state == ActuatorCommandState.FAULT
        assert "stall_current_exceeded" in stall_rec.reason
        bust.clear_fault()

        # Stop sending heartbeats -> watchdog trips independently and halts bust!
        halts_before = bust.read_state()["safe_stop_count"]
        time.sleep(0.22)
        assert sup.watchdog_tripped is True
        assert sup.armed is False
        assert bust.read_state()["safe_stop_count"] > halts_before
    finally:
        srv.stop()


# ---------------------------------------------------------------------------
# A09 — Multi-node Hive Mind sync, idempotent replay, leases & revocation
# ---------------------------------------------------------------------------


def test_a09_hive_mind_offline_sync_leases_revocation_and_privacy(tmp_path: Path) -> None:
    node_a = HiveMeshNode(state_dir=tmp_path / "node_a", owner_id="owner_alpha", display_name="Cart Alpha")
    node_b = HiveMeshNode(state_dir=tmp_path / "node_b", owner_id="owner_alpha", display_name="Desk Beta")
    assert node_a.local_identity.node_id != node_b.local_identity.node_id

    shared_secret = "hive-shared-key-test-123"
    node_a.enroll_peer(node_b.local_identity, shared_secret=shared_secret)
    node_b.enroll_peer(node_a.local_identity, shared_secret=shared_secret)

    # Queue derived observations offline on A, then sync to B
    for idx in range(3):
        pkt = SensorPacket(
            device_id="cam_0",
            modality="vision",
            payload={"label": f"person_at_door_{idx}"},
            node_id=node_a.local_identity.node_id,
            privacy_class="derived",
        )
        node_a.publish_observation(pkt)

    # Raw media must NEVER cross Hive boundary
    with pytest.raises(PermissionError, match="Cannot replicate privacy_class"):
        node_a.publish_observation(
            SensorPacket(device_id="cam_0", modality="vision", payload={}, privacy_class="raw_ephemeral")
        )

    sync1 = node_a.sync_to_peer(node_b)
    assert sync1["ok"] is True and sync1["accepted"] == 3 and sync1["duplicates"] == 0
    # Re-syncing is strictly idempotent (zero duplicates inserted)
    sync2 = node_a.sync_to_peer(node_b)
    assert sync2["accepted"] == 0
    assert len(node_b.inbox_events(kind="observation")) == 3

    # Lease conflict arbitration
    l1 = node_b.claim_lease("front_door_check", ttl_s=30.0, priority=1, holder_node_id=node_a.local_identity.node_id)
    assert l1["ok"] is True
    l_conflict = node_b.claim_lease("front_door_check", ttl_s=30.0, priority=1, holder_node_id=node_b.local_identity.node_id)
    assert l_conflict["ok"] is False
    l_preempt = node_b.claim_lease("front_door_check", ttl_s=30.0, priority=5, holder_node_id=node_b.local_identity.node_id)
    assert l_preempt["ok"] is True

    # Revoke node A on B -> subsequent messages immediately denied
    node_b.revoke_peer(node_a.local_identity.node_id)
    env_after = node_a.publish_observation(
        SensorPacket(device_id="cam_0", modality="vision", payload={"label": "after_revoke"}, privacy_class="derived")
    )
    signed = sign_envelope(env_after, shared_secret)
    res_revoked = node_b.receive(signed)
    assert res_revoked["accepted"] is False
    assert res_revoked["reason"] == "peer_revoked"


# ---------------------------------------------------------------------------
# A10 — Spatial TF tree, TTL decay, sub-20ms mobility reflex veto & ROS 2 bridge
# ---------------------------------------------------------------------------


def test_a10_spatial_tf_ttl_mobility_reflex_and_ros2_bridge(tmp_path: Path) -> None:
    world = SpatialWorldStore(tmp_path / "spatial.sqlite3")
    try:
        # Build REP-103 transform chain: map -> odom -> base_link -> head_pan -> camera_optical
        world.set_transform(TransformStamped("map", "odom", x=1.0, y=0.0, z=0.0))
        world.set_transform(TransformStamped("odom", "base_link", x=0.5, y=0.25, z=0.0, yaw=math.pi / 2.0))
        world.set_transform(TransformStamped("base_link", "head_pan", x=0.0, y=0.0, z=0.9))
        world.set_transform(TransformStamped("head_pan", "camera_optical", x=0.1, y=0.0, z=0.05))

        tf_map_cam = world.lookup_transform("map", "camera_optical")
        assert tf_map_cam is not None
        # With yaw=+90deg at base_link, local +0.1x becomes +0.1y in map frame -> (1.5, 0.35, 0.95)
        assert tf_map_cam.x == pytest.approx(1.5, abs=1e-4)
        assert tf_map_cam.y == pytest.approx(0.35, abs=1e-4)
        assert tf_map_cam.z == pytest.approx(0.95, abs=1e-4)

        # TTL object decay: stale object omitted by default, visible with stale=True when requested
        now = time.time()
        world.upsert_object(SpatialObject("obj_fresh", "mug", "base_link", 0.5, 0.0, 0.8, ttl_s=60.0, observed_at=now))
        world.upsert_object(SpatialObject("obj_old", "keys", "base_link", 0.4, 0.1, 0.8, ttl_s=1.0, observed_at=now - 10.0))
        assert [o.object_id for o in world.list_objects(now=now)] == ["obj_fresh"]
        assert len(world.list_objects(include_stale=True, now=now)) == 2
        assert world.get_object("obj_old", include_stale=False, now=now) is None
    finally:
        world.close()

    # Mobility reflexive veto (< 20 ms obstacle/cliff/stale-pose halt)
    clk = [100.0]
    sup = SafetySupervisorDaemon(watchdog_timeout_s=1.0, clock=lambda: clk[0])
    drive = SimulatedDiffDriveDriver(device_id="sim_base_0")
    sup.register_mobility(drive)
    sup.arm(source="operator")
    sup.heartbeat("mobility_test")

    ctrl = MobilityController(
        supervisor=sup,
        driver=drive,
        config=ReflexSafetyConfig(min_obstacle_m=0.45, max_pose_age_s=0.5, require_localization=True),
        clock=lambda: clk[0],
    )
    ctrl.update_localization()
    rec_go = ctrl.command_twist(0.4, 0.0)
    assert rec_go.state == ActuatorCommandState.CONFIRMED
    drive.step(0.5)
    assert drive.odometry()["x"] == pytest.approx(0.2, abs=1e-3)

    # Sudden obstacle at 0.25 m triggers immediate reflexive halt in < 20 ms
    veto = ctrl.update_proximity(min_distance_m=0.25)
    assert veto["vetoed"] is True
    assert veto["latency_ms"] < 20.0
    assert drive.odometry()["linear_x_mps"] == 0.0
    assert drive.odometry()["last_stopping_distance_m"] > 0.0

    # Stale localization vetoes subsequent forward command
    ctrl.update_proximity(min_distance_m=2.0)
    clk[0] += 1.0
    stale_rec = ctrl.command_twist(0.2, 0.0)
    assert stale_rec.state == ActuatorCommandState.REJECTED
    assert "localization_stale" in stale_rec.reason

    # Optional ROS 2 / Zenoh bridge maps standard topics & enforces fail-closed E-Stop
    transport = InMemoryROS2Transport()
    bridge = ROS2ZenohBridge(
        transport=transport,
        supervisor=sup,
        on_cmd_vel=lambda vx, wz: ctrl.command_twist(vx, wz),
    )
    bridge.start()
    bridge.publish_odometry(drive.odometry())
    assert len(transport.history("/odom")) == 1

    # Inbound /e_stop True latches local E-Stop
    transport.publish("/e_stop", {"data": True, "reason": "ros_panel_button"})
    assert sup.estop_latch.engaged is True
    # Inbound /e_stop False MUST NOT release operator E-Stop
    transport.publish("/e_stop", {"data": False})
    assert sup.estop_latch.engaged is True
    assert bridge.status()["ignored_remote_estop_releases"] == 1
    bridge.stop()


# ---------------------------------------------------------------------------
# Gateway REST + Scope Enforcement + Native /v1/ws End-to-End Integration
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_gateway_droid_os_routes_estop_scopes_and_ws(tmp_path: Path) -> None:
    state_dir = tmp_path / "gw_state"
    rt = ModularGatewayRuntime(
        state_dir=state_dir,
        workspace=tmp_path,
        portable_core=False,
    )
    try:
        app = rt.build_app(
            auth=GatewayAuthPolicy(
                allow_loopback_unauthenticated=True,
                allow_private_network_unauthenticated=True,
                tokens={"owner-secret": "owner:token"},
            )
        )
        async with TestClient(TestServer(app)) as client:
            # 1. Core Droid OS endpoints respond cleanly
            for path in ("/v1/devices", "/v1/safety", "/v1/power", "/v1/droid/voice/status", "/v1/droid/doa", "/v1/droid/motion", "/v1/spatial", "/v1/hive/status"):
                resp = await client.get(path)
                assert resp.status == 200, f"{path} returned {resp.status}"
                body = await resp.json()
                assert body["ok"] is True

            # 2. Engage durable E-Stop -> persists to disk
            res_on = await client.post("/v1/system/estop", json={"active": True, "reason": "acceptance_test"})
            assert res_on.status == 200
            assert (state_dir / "droid" / "estop.lock").is_file()

            # 3. Arming while E-Stop latched MUST fail with 409
            arm_blocked = await client.post("/v1/safety/arm")
            assert arm_blocked.status == 409

            # 4. Release E-Stop on owner loopback -> succeeds, actuators remain disarmed -> explicit arm succeeds
            res_off = await client.post("/v1/system/estop", json={"active": False})
            assert res_off.status == 200
            safety_after = await (await client.get("/v1/safety")).json()
            assert safety_after["estop_engaged"] is False
            assert safety_after["armed"] is False

            arm_ok = await client.post("/v1/safety/arm")
            assert arm_ok.status == 200
            assert (await arm_ok.json())["armed"] is True

            # 5. Native authenticated /v1/ws hello, ping, heartbeat & status
            async with client.ws_connect("/v1/ws") as ws:
                hello = await ws.receive_json()
                assert hello["type"] == "hello"
                assert hello["armed"] is True
                await ws.send_json({"type": "ping"})
                pong = await ws.receive_json()
                assert pong["type"] == "pong"
                await ws.send_json({"type": "heartbeat"})
                hb = await ws.receive_json()
                assert hb["type"] == "heartbeat_ack" and hb["ok"] is True

        # 6. Verify unauthenticated LAN caller has restricted scopes (cannot release E-Stop!)
        lan_policy = GatewayAuthPolicy(
            allow_loopback_unauthenticated=True,
            allow_private_network_unauthenticated=True,
        )
        lan_decision = lan_policy.verify_http({}, remote_addr="192.168.1.55")
        assert lan_decision.allowed is True
        assert lan_decision.actor == "owner:lan"
        assert "*" not in lan_decision.scopes
        assert "estop:release" not in lan_decision.scopes
    finally:
        rt.close()


def test_v1_go_live_acceptance_gates_soak_speed_and_gimbal(tmp_path: Path) -> None:
    """Section 0.4 v1 Go-Live Acceptance Gates:
    1. Accelerated 2-hour (7,200 s) endurance soak (0 silent sleeps, stuck-playing & stall recovery, sleep-aware supervisor).
    2. 20-turn full-duplex speed & barge-in gate (0 Watch-Along HTTP overhead when off, Kokoro default, cancel_tts + cancel_gesture).
    3. Gimbal-Only expression & choreography Rehearsal gate (bounded pan/tilt, barge-in cancel, 0 hw moves under E-Stop).
    """
    import base64
    from jaeger_choreography import V1_GIMBAL_LIMITS, TimelineLibrary, TimelinePlayer, rehearse_clip
    from jaeger_droid import (
        DroidReflexController,
        HostDroidEmbodiment,
        NativeFullDuplexAudio,
        SleepAwareSupervisor,
    )
    from jaeger_wake import CallbackWakeBackend, WakeWordGate
    from jaeger_ai.interfaces.nexus.host_duplex import HostFullDuplexController
    from jaeger_ai.interfaces.nexus.live_turn import CancelScope, LiveMultimodalMetrics

    # --- Gate 1: Accelerated 2-Hour (7,200 s) Endurance Soak ---
    awake = {"val": True}
    active_session = {"val": True}
    reflex = DroidReflexController(
        is_awake=lambda: awake["val"],
        is_estop=lambda: False,
        is_busy=lambda: active_session["val"],
        sleep_fn=lambda: awake.__setitem__("val", False),
        idle_park_s=1800.0,
    )
    audio = NativeFullDuplexAudio()
    audio._running = True
    svc_healthy = {"voice": True, "camera": True}
    sup = SleepAwareSupervisor(sleep_latch_path=tmp_path / "sleep.latch")
    sup.register_service("voice_worker", is_healthy=lambda: svc_healthy["voice"], restart=lambda: (svc_healthy.__setitem__("voice", True) or True))
    sup.register_service("camera_stream", is_healthy=lambda: svc_healthy["camera"], restart=lambda: (svc_healthy.__setitem__("camera", True) or True))

    t0 = 10_000.0
    reflex.touch("soak_start", now=t0)
    # Simulate 2 hours (120 minutes) in 15-minute steps with injected faults
    for step in range(1, 9):
        t_now = t0 + step * 900.0  # +15 min each step -> 7,200 s total
        assert reflex.evaluate_once(now=t_now)["acted"] is False
        assert awake["val"] is True
        if step == 3:
            # Injected stuck CoreAudio playback callback -> auto-recovers
            audio._playing = True
            audio._queued_buffers = 1
            audio._play_deadline_mono = t_now - 1.0
            assert audio.check_playback_stuck(now=t_now) is True
            assert audio._playing is False
        if step == 5:
            # Injected worker & camera crash -> SleepAwareSupervisor revives both cleanly
            svc_healthy["voice"] = False
            svc_healthy["camera"] = False
            tick = sup.tick_once(now=t_now)
            assert set(tick["restarted"]) == {"voice_worker", "camera_stream"}
        if step == 7:
            # Injected CoreAudio input-tap silence stall -> detected cleanly
            audio._last_input_cb_at = t_now - 10.0
            assert audio.check_input_stall(now=t_now) is True
    assert audio.stuck_playback_recoveries == 1
    assert awake["val"] is True

    # --- Gate 2: 20-Turn Speed, Zero Idle Room-Check HTTP & Atomic Barge-In ---
    gw_calls: list[tuple[str, str, dict]] = []
    sent_turns: list[dict] = []
    cancel_tts_hits: list[int] = []

    class _GW:
        def call(self, method: str, path: str, body: dict | None = None, timeout: float = 1.0):
            gw_calls.append((method, path, dict(body or {})))
            return 200, {"ok": True}

    class _Voice:
        def cancel_tts(self):
            cancel_tts_hits.append(1)
            return {"ok": True, "cancelled": True}

    class _Bridge:
        def __init__(self):
            self.gw = _GW()
            self.voice = _Voice()

        def send(self, payload: dict):
            sent_turns.append(dict(payload))
            return {"ok": True}

    class _Screen:
        def __init__(self):
            self.bridge = _Bridge()
            self.watch_live = type("WL", (), {"running": False})()
            self.cancel_scope = CancelScope()
            self.live_metrics = LiveMultimodalMetrics()
            self.engines: list[str | None] = []

        def transcribe(self, _pcm_b64: str) -> str:
            return "check status"

        def speak(self, text: str, *, generation: int, engine: str | None = None) -> dict:
            self.engines.append(engine)
            return {"pcm": base64.b64encode(b"\x00\x00" * 80).decode("ascii"), "rate": 24000, "ms": 10}

    screen = _Screen()
    ctrl = HostFullDuplexController(screen)
    ctrl._audio = ctrl._create_audio()
    ctrl._audio._running = True
    ctrl._audio.play_pcm16 = lambda pcm, sample_rate=24000: None  # type: ignore[method-assign]
    for _ in range(20):
        ctrl._handle_utterance(b"\x01\x00" * 160)
    assert len(sent_turns) == 20
    assert all(t.get("voice_mode") is True and t.get("multitask_strategy") == "interrupt" for t in sent_turns)
    assert not any(p == "/v1/watch/room-check" for _, p, _ in gw_calls)

    sp = ctrl.speak_direct("All systems green.")
    assert sp["spoken"] is True and screen.engines == ["kokoro"]

    # Pre-STT wake-word standby gate works cleanly alongside full-duplex
    wake = WakeWordGate(mode="wake_word", backend=CallbackWakeBackend(lambda b, _sr: ("jaeger", 0.95) if b"HEY" in b else None))
    assert wake.is_awake_for_speech() is False
    assert wake.process_audio_chunk(b"HEY") is not None
    assert wake.is_awake_for_speech() is True

    # Barge-in interrupts playback, forwards cancel_tts AND cancels gimbal gesture
    ctrl.interrupt(defer_gateway=True, playback_stop_requested=True)
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and (
        not cancel_tts_hits
        or not any(p == "/v1/droid/act" and b.get("action") == "cancel_gesture" for _, p, b in gw_calls)
    ):
        time.sleep(0.01)
    assert len(cancel_tts_hits) == 1
    assert any(p == "/v1/droid/act" and b.get("action") == "cancel_gesture" for _, p, b in gw_calls)

    # --- Gate 3: Gimbal-Only Expression, Choreography Rehearsal & E-Stop Gate ---
    hw_moves: list[tuple[float, float]] = []
    droid = HostDroidEmbodiment(probe_on_init=False)
    droid._dispatch_gimbal_hw = lambda *, pan, tilt, zoom, reset=False: (hw_moves.append((pan, tilt)) or True)  # type: ignore[method-assign]

    lib = TimelineLibrary(load_builtins=True)
    player = TimelinePlayer(library=lib, limits=V1_GIMBAL_LIMITS)
    for clip_name in ("listen", "nod", "curious_up", "look_over_left", "center"):
        clip = lib.get(clip_name)
        assert clip is not None and rehearse_clip(clip, V1_GIMBAL_LIMITS, library=lib).ok is True
        play_res = player.play(clip, lambda targets, _cue: droid.act("look_at", targets))
        assert play_res["ok"] is True

    assert all(-45.0 <= p <= 45.0 and -15.0 <= t <= 20.0 for p, t in hw_moves)
    assert droid.act("cancel_gesture")["cancelled"] is True

    droid.estop(reason="gate_3_safety")
    hw_moves.clear()
    for g in ("listen", "nod", "curious_up", "look_over", "center"):
        assert droid.act("gesture", {"name": g})["ok"] is False
    assert hw_moves == []
