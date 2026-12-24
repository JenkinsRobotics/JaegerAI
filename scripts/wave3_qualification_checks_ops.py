#!/usr/bin/env python3
"""Operational qualification probes 8-10 for Wave 3 isolated-runtime verification."""

from __future__ import annotations

import importlib
import math
from pathlib import Path
import threading
import time
from typing import Any

from jaeger_checkpoints import ShadowCheckpointStore
from jaeger_cognition import (
    BoundingBox2D,
    CameraIntrinsics,
    SpatialWorldStore,
    VisionDetection,
    VisionSpatialBridge,
    decayed_confidence,
)
from jaeger_contracts import TransformStamped
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.projects_repo import ProjectsRepository
from jaeger_gateway.runtime_modules.embodiment_drivers_bridge import (
    OPTIONAL_EMBODIMENT_PACKAGES,
    build_embodiment_driver_registry,
)
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub
from jaeger_loop.interrupt import AgentInterrupted, CancelScope, interruptible_call

from wave3_qualification_checks import ProbeContext, http_json


def _run_probe_08_sync(scratch_dir: Path) -> dict[str, Any]:
    cp_ws = scratch_dir / "cp_ws"
    cp_ws.mkdir(parents=True, exist_ok=True)
    target = cp_ws / "service.py"
    target.write_text("VALUE = 1\n", encoding="utf-8")
    cp_store = ShadowCheckpointStore(scratch_dir / "cp_store")
    cp1 = cp_store.snapshot(cp_ws, label="initial")
    target.write_text("VALUE = 42\n", encoding="utf-8")
    diff_txt = cp_store.diff(cp_ws, cp1.checkpoint_id)
    if "-VALUE = 1" not in diff_txt or "+VALUE = 42" not in diff_txt:
        raise AssertionError("ShadowCheckpointStore diff mismatch")
    if not cp_store.restore(cp_ws, cp1.checkpoint_id)["ok"] or target.read_text(encoding="utf-8") != "VALUE = 1\n":
        raise AssertionError("ShadowCheckpointStore restore failed")

    db_path = scratch_dir / "recover.sqlite3"
    s1 = GatewayStore(db_path)
    sid = s1.main_chat_session()["session_id"]
    s1.admit_request(sid, "Long run", request_id="w3_req_run")
    s1.settle_request("w3_req_run", "running", {"tool_receipts": []})
    s1.admit_request(sid, "Queued run", request_id="w3_req_q")
    del s1
    s2 = GatewayStore(db_path)
    s2.recover_interrupted_runs()
    r_run = s2.get_request("w3_req_run")
    r_q = s2.get_request("w3_req_q")
    if not (r_run and r_run["status"] == "failed" and r_q and r_q["status"] == "interrupted"):
        raise AssertionError(f"Crash recovery status mismatch: {r_run}, {r_q}")

    parent = CancelScope()
    child_a, child_b = parent.child(), parent.child()
    child_a.cancel("stop_a")
    interrupted = False
    try:
        interruptible_call(lambda: time.sleep(0.3), child_a.event, poll_interval=0.01)
    except AgentInterrupted:
        interrupted = True
    parent.cancel("owner_stop")
    if not (interrupted and parent.is_cancelled and child_b.is_cancelled):
        raise AssertionError("Hierarchical CancelScope propagation failed")

    steer_store = GatewayStore(scratch_dir / "steer.sqlite3")
    ssid = steer_store.main_chat_session()["session_id"]
    started = threading.Event()
    received: list[str] = []
    holder: dict[str, RunCoordinator] = {}

    def _worker(session_id: str, _prompt: str, *_args: Any, **_kw: Any) -> dict[str, Any]:
        started.set()
        mb = holder["c"].get_active_mailbox(session_id)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if mb is not None and hasattr(mb, "drain"):
                msgs = mb.drain()
                if msgs:
                    received.extend(str(getattr(m, "text", getattr(m, "content", m))) for m in msgs)
                    break
            time.sleep(0.01)
        return {"ok": True, "verdict": "complete", "content": "steered"}

    coord = RunCoordinator(store=steer_store, hub=SessionEventHub(), executor=_worker)
    holder["c"] = coord
    try:
        _, fut1 = coord.submit(ssid, "Primary task", multitask_strategy="enqueue")
        if not started.wait(timeout=3.0):
            raise AssertionError("Primary steerable task did not start")
        rid2, fut2 = coord.submit(ssid, "Queued task", multitask_strategy="enqueue")
        if not coord.cancel_queued(ssid, rid2) or fut2.result(timeout=2.0)["verdict"] != "cancelled":
            raise AssertionError("Queued task cancellation failed")
        stale = coord.steer(ssid, "stale", expected_generation=coord.active_generation(ssid) + 99)
        steered = coord.steer(ssid, "Focus on Wave 3 verification")
        if stale["ok"] or not (steered["ok"] and steered["steered"]):
            raise AssertionError("Mid-task steering validation failed")
        if not fut1.result(timeout=4.0)["ok"] or not any("Wave 3 verification" in m for m in received):
            raise AssertionError("Active turn did not receive steering message")
    finally:
        coord.close()
    return {"checkpoint_restore_ok": True, "crash_recovery_ok": True, "cancel_and_steering_ok": True}


def _run_embodiment_and_spatial_sync(scratch_dir: Path) -> dict[str, Any]:
    reg = build_embodiment_driver_registry(
        chassis_profile={"profile_name": "w3-desk", "chassis_class": "gimbal", "bust_passive_shell": False, "mobility_enabled": True},
        dry_run=True,
    )
    try:
        st = reg.status()
        if st["dry_run"] is not True or st["hardware_verified"] is not False or st["hil_proof"] is not None:
            raise AssertionError(f"EmbodimentDriverRegistry honesty invariant failed: {st}")
        reg.engage_estop("w3_estop", source="operator")
        if reg.dispatch_bust_pose({"head_pan": 5.0}).get("error") != "estop_latched":
            raise AssertionError("Embodiment E-Stop did not block actuation")
        reg.release_estop(source="operator")
    finally:
        reg.close()

    def _core_only_loader(name: str) -> Any:
        if name.split(".")[0] in OPTIONAL_EMBODIMENT_PACKAGES:
            raise ImportError(f"simulated missing {name}")
        return importlib.import_module(name)

    core_reg = build_embodiment_driver_registry(package_loader=_core_only_loader)
    core_st = core_reg.status()
    if not (core_st["degraded"] and core_st["dry_run"] and not core_st["hardware_verified"]):
        raise AssertionError("Core-only embodiment degradation check failed")

    sp_store = SpatialWorldStore(scratch_dir / "spatial.sqlite3")
    try:
        sp_store.set_transform(TransformStamped(parent_frame="base_link", child_frame="camera_link", x=0.15, y=0.0, z=0.40, yaw=math.pi / 2.0))
        sp_store.set_transform(TransformStamped(parent_frame="map", child_frame="base_link", x=3.0, y=1.0, z=0.0))
        bridge = VisionSpatialBridge(sp_store, intrinsics=CameraIntrinsics(camera_frame="camera_link"), target_frame="map")
        proj = bridge.project_and_store(
            VisionDetection("owner_01", "person", BoundingBox2D(0.4, 0.2, 0.6, 0.8), pan_deg=0.0, tilt_deg=0.0, range_m=2.0, confidence=0.90, ttl_s=10.0),
            now=5000.0,
        )
        obj = proj.spatial_object
        if obj.frame_id != "map" or abs(obj.x - 3.15) > 1e-3 or abs(obj.y - 3.0) > 1e-3 or abs(obj.z - 0.40) > 1e-3:
            raise AssertionError(f"REP-103 TF projection mismatch: {(obj.x, obj.y, obj.z)}")
        if abs(decayed_confidence(obj, now=5005.0) - 0.45) > 1e-3 or bridge.prune_stale(now=5020.0) != 1:
            raise AssertionError("Spatial TTL decay or stale pruning failed")
    finally:
        sp_store.close()
    return {"embodiment_dry_run_honest": True, "core_only_degradation_ok": True, "rep103_projection_ok": True}


async def probe_08_task_recovery_cancel_steering(ctx: ProbeContext) -> dict[str, Any]:
    """Probe 8 (A-07, A-08): Checkpointing, Crash/Restart Recovery, Cancellation & Mid-Task Steering."""
    return _run_probe_08_sync(ctx.scratch_dir)


async def probe_09_projects_providers_plugins(ctx: ProbeContext) -> dict[str, Any]:
    """Probe 9 (B-03, B-05, B-07): Live /v1/projects CRUD, Settings->Providers & PluginRuntime hook dispatch."""
    st_u, _ = await http_json(ctx, "GET", "/v1/projects")
    st_g, _ = await http_json(ctx, "GET", "/v1/projects", headers=ctx.guest_headers)
    if (st_u, st_g) != (401, 403):
        raise AssertionError(f"Projects auth mismatch: {(st_u, st_g)}")

    st_c, _ = await http_json(
        ctx,
        "POST",
        "/v1/projects",
        headers=ctx.owner_headers,
        payload={"project_id": "w3-proj", "name": "Wave 3 Project", "root_path": str(ctx.workspace), "memory_scope": "project_only"},
    )
    st_p, p_body = await http_json(ctx, "PATCH", "/v1/projects/w3-proj", headers=ctx.owner_headers, payload={"name": "Wave 3 Project v2"})
    if st_c != 201 or st_p != 200 or p_body["project"]["name"] != "Wave 3 Project v2":
        raise AssertionError("Projects create/patch failed")

    wal_proj = ProjectsRepository(GatewayStore(ctx.runtime.store.db_path)).get_project("w3-proj")
    if wal_proj is None or wal_proj["name"] != "Wave 3 Project v2":
        raise AssertionError("Projects SQLite WAL read-back failed")

    st_del, _ = await http_json(ctx, "DELETE", "/v1/projects/w3-proj", headers=ctx.owner_headers)
    st_404, _ = await http_json(ctx, "GET", "/v1/projects/w3-proj", headers=ctx.owner_headers)
    if (st_del, st_404) != (200, 404):
        raise AssertionError("Projects delete/404 failed")

    st_pr, _ = await http_json(ctx, "POST", "/v1/settings/read", headers=ctx.owner_headers, payload={"tab": "providers"})
    st_pe, pe_b = await http_json(ctx, "POST", "/v1/settings/action", headers=ctx.owner_headers, payload={"tab": "providers", "action": "add_endpoint", "input": {}})
    st_pa, _ = await http_json(
        ctx,
        "POST",
        "/v1/settings/action",
        headers=ctx.owner_headers,
        payload={"tab": "providers", "action": "add_endpoint", "input": {"id": "w3-local", "name": "W3 Local", "base_url": "http://127.0.0.1:8001/v1"}},
    )
    st_pd, _ = await http_json(
        ctx,
        "POST",
        "/v1/settings/action",
        headers=ctx.owner_headers,
        payload={"tab": "providers", "action": "delete_endpoint", "input": {"id": "w3-local"}},
    )
    if (st_pr, st_pe, st_pa, st_pd) != (200, 200, 200, 200) or not pe_b["result"].get("requires_input"):
        raise AssertionError("Settings->Providers CRUD failed")

    st_pi, _ = await http_json(ctx, "POST", "/v1/plugins/install", headers=ctx.owner_headers, payload={"plugin_id": "context-annotator"})
    st_en, _ = await http_json(ctx, "PUT", "/v1/plugins/context-annotator", headers=ctx.owner_headers, payload={"enabled": True})
    st_hk, hk_b = await http_json(ctx, "POST", "/v1/plugins/hooks/on_message/test", headers=ctx.owner_headers, payload={"payload": {"text": "wave3 ping"}})
    direct_hook = ctx.runtime.plugin_runtime.dispatch_hook("on_message", {"text": "direct wave3"})
    st_dis, _ = await http_json(ctx, "PUT", "/v1/plugins/context-annotator", headers=ctx.owner_headers, payload={"enabled": False})
    st_un, _ = await http_json(ctx, "DELETE", "/v1/plugins/context-annotator", headers=ctx.owner_headers)
    if (st_pi, st_en, st_hk, st_dis, st_un) != (201, 200, 200, 200, 200) or hk_b.get("invoked") != 1 or direct_hook.get("invoked") != 1:
        raise AssertionError("PluginRuntime hook dispatch round-trip failed")
    return {"projects_wal_crud_ok": True, "settings_providers_ok": True, "plugin_hook_roundtrip_ok": True}


async def probe_10_embodiment_spatial_privacy(ctx: ProbeContext) -> dict[str, Any]:
    """Probe 10 (E-02, E-04): All-path privacy kill-switches, EmbodimentDriverRegistry & VisionSpatialBridge."""
    st_pol, pol_body = await http_json(ctx, "GET", "/v1/perception/policy", headers=ctx.owner_headers)
    pol = pol_body.get("policy") or {}
    if st_pol != 200 or pol.get("camera_enabled") is not False or pol.get("microphone_enabled") is not False:
        raise AssertionError(f"Perception policy must default fail-closed: {pol_body}")
    if pol.get("raw_media_local_only") is not True or pol.get("allow_cloud_media_upload") is not False or pol.get("voice_face_auth_allowed") is not False:
        raise AssertionError(f"Perception privacy defaults violated: {pol}")

    for path, body in (
        ("/v1/droid/capture", {}),
        ("/v1/droid/look", {"question": "desk?"}),
        ("/v1/droid/voice/start", {}),
        ("/v1/presence/voice/hear", {"transcript": "hey"}),
    ):
        st, resp = await http_json(ctx, "POST", path, headers=ctx.owner_headers, payload=body)
        if st != 403 or resp.get("error") not in ("camera_disabled", "microphone_disabled"):
            raise AssertionError(f"Expected 403 fail-closed on {path}, got {st} {resp}")

    st_det, det_b = await http_json(ctx, "GET", "/v1/droid/detections", headers=ctx.owner_headers)
    st_stt, stt_b = await http_json(ctx, "POST", "/v1/droid/transcribe", headers=ctx.owner_headers, data=b"pcm")
    if st_det != 403 or det_b.get("error") != "camera_disabled" or st_stt != 403 or stt_b.get("error") != "microphone_disabled":
        raise AssertionError("Detections or transcribe did not fail closed by default")

    st_en, en_b = await http_json(
        ctx,
        "PUT",
        "/v1/perception/policy",
        headers=ctx.owner_headers,
        payload={"camera_enabled": True, "voice_face_auth_allowed": True},
    )
    if st_en != 200 or en_b["policy"]["camera_enabled"] is not True or en_b["policy"]["voice_face_auth_allowed"] is not False:
        raise AssertionError(f"Camera opt-in failed or violated biometric ban: {en_b}")
    st_after_on, after_on_b = await http_json(ctx, "POST", "/v1/droid/capture", headers=ctx.owner_headers, payload={})
    if st_after_on == 403 and after_on_b.get("error") == "camera_disabled":
        raise AssertionError("Camera opt-in did not unlock camera gate")

    st_rev, rev_b = await http_json(ctx, "PUT", "/v1/perception/policy", headers=ctx.owner_headers, payload={"camera_enabled": False})
    st_reblk, reblk_b = await http_json(ctx, "POST", "/v1/droid/capture", headers=ctx.owner_headers, payload={})
    if st_rev != 200 or rev_b["policy"]["camera_enabled"] is not False or st_reblk != 403 or reblk_b.get("error") != "camera_disabled":
        raise AssertionError("Camera revocation did not immediately re-block")

    emb_meta = _run_embodiment_and_spatial_sync(ctx.scratch_dir)
    return {"privacy_killswitch_lifecycle_ok": True, **emb_meta}
