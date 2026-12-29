"""Modular aiohttp route registrations for Droid OS (Devices, Safety, Power, Headless Voice, Spatial, Hive & /v1/ws)."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any, Callable, Mapping

from aiohttp import WSMsgType, web
from .routes_perception_controls import capture_enabled
from jaeger_contracts import HiveEnvelope, NodeIdentity, SpatialObject, TransformStamped
import logging
logger = logging.getLogger(__name__)


def register_droid_os_routes(
    app: web.Application,
    *,
    droid_os: Mapping[str, Any] | None,
    actor_key: Any,
    scopes_key: Any,
    is_owner_actor: Callable[[web.Request], bool],
    governor: Any = None,
    droid_embodiment: Any = None,
) -> None:
    """Register Droid OS REST & native WebSocket endpoints onto the Gateway app."""
    ctx = dict(droid_os or {})
    device_registry = ctx.get("device_registry")
    safety_supervisor = ctx.get("safety_supervisor")
    power_manager = ctx.get("power_manager")
    headless_voice = ctx.get("headless_voice")
    spatial_world = ctx.get("spatial_world")
    hive_node = ctx.get("hive_node")
    ros2_bridge = ctx.get("ros2_bridge")
    expression_sync = ctx.get("expression_sync")
    refresh_devices_fn = ctx.get("refresh_devices")

    def _has_privileged_scope(request: web.Request, *accepted: str) -> bool:
        scopes = request.get(scopes_key, frozenset())
        return is_owner_actor(request) and ("*" in scopes or any(s in scopes for s in accepted))

    async def _optional_json(request: web.Request) -> dict[str, Any]:
        if not request.can_read_body:
            return {}
        try:
            raw = await request.json()
            return raw if isinstance(raw, dict) else {}
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
            return {}

    # ── Device Registry & Capability Manifest ───────────────────────────
    async def get_devices(_request: web.Request) -> web.Response:
        if device_registry is None:
            return web.json_response({"ok": False, "error": "device registry unavailable"}, status=501)
        return web.json_response({"ok": True, **device_registry.snapshot()})

    async def post_devices_refresh(_request: web.Request) -> web.Response:
        if device_registry is None:
            return web.json_response({"ok": False, "error": "device registry unavailable"}, status=501)
        if callable(refresh_devices_fn):
            snap = await asyncio.to_thread(refresh_devices_fn)
            return web.json_response({"ok": True, **snap})
        return web.json_response({"ok": True, **device_registry.snapshot()})

    # ── Out-of-Band Safety Supervisor ───────────────────────────────────
    async def get_safety(_request: web.Request) -> web.Response:
        if safety_supervisor is None:
            return web.json_response({"ok": False, "error": "safety supervisor unavailable"}, status=501)
        return web.json_response({"ok": True, **safety_supervisor.status()})

    async def post_safety_heartbeat(request: web.Request) -> web.Response:
        if safety_supervisor is None:
            return web.json_response({"ok": False, "error": "safety supervisor unavailable"}, status=501)
        body = await _optional_json(request)
        src = str(body.get("source") or request.get(actor_key, "gateway"))
        return web.json_response(safety_supervisor.heartbeat(source=src))

    async def post_safety_arm(request: web.Request) -> web.Response:
        if safety_supervisor is None:
            return web.json_response({"ok": False, "error": "safety supervisor unavailable"}, status=501)
        if not _has_privileged_scope(request, "safety:arm"):
            return web.json_response(
                {"ok": False, "error": "Arming physical actuators requires authenticated owner privileges."},
                status=403,
            )
        try:
            res = safety_supervisor.arm(source="operator")
            if droid_embodiment is not None and hasattr(droid_embodiment, "arm_motion"):
                droid_embodiment.arm_motion(source="operator")
            return web.json_response({"ok": True, **res})
        except RuntimeError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except PermissionError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=403)

    async def post_safety_disarm(request: web.Request) -> web.Response:
        if safety_supervisor is None:
            return web.json_response({"ok": False, "error": "safety supervisor unavailable"}, status=501)
        body = await _optional_json(request)
        reason = str(body.get("reason") or "operator_api")
        res = safety_supervisor.disarm(reason=reason)
        if droid_embodiment is not None and hasattr(droid_embodiment, "disarm_motion"):
            droid_embodiment.disarm_motion(reason=reason)
        return web.json_response({"ok": True, **res})

    # ── Power & Battery Management ──────────────────────────────────────
    async def get_power(_request: web.Request) -> web.Response:
        if power_manager is None:
            return web.json_response({"ok": False, "error": "power manager unavailable"}, status=501)
        return web.json_response({"ok": True, **dict(power_manager.status())})

    # ── Headless Voice Service ──────────────────────────────────────────
    async def get_voice_status(_request: web.Request) -> web.Response:
        if headless_voice is None:
            return web.json_response({"ok": False, "error": "headless voice unavailable"}, status=501)
        return web.json_response({"ok": True, **dict(headless_voice.status())})

    async def post_voice_start(_request: web.Request) -> web.Response:
        if not capture_enabled(_request, "microphone"):
            return web.json_response({"ok": False, "error": "microphone_disabled"}, status=403)
        if headless_voice is None:
            return web.json_response({"ok": False, "error": "headless voice unavailable"}, status=501)
        res = await asyncio.to_thread(headless_voice.start)
        return web.json_response(dict(res), status=200 if res.get("ok") else 409)

    async def post_voice_stop(request: web.Request) -> web.Response:
        if headless_voice is None:
            return web.json_response({"ok": False, "error": "headless voice unavailable"}, status=501)
        body = await _optional_json(request)
        res = await asyncio.to_thread(headless_voice.stop, reason=str(body.get("reason") or "operator"))
        return web.json_response(dict(res))

    async def post_voice_mute(request: web.Request) -> web.Response:
        if headless_voice is None:
            return web.json_response({"ok": False, "error": "headless voice unavailable"}, status=501)
        body = await _optional_json(request)
        muted = bool(body.get("muted", True))
        headless_voice.set_muted(muted)
        return web.json_response({"ok": True, "muted": headless_voice.muted, **dict(headless_voice.status())})

    async def post_voice_interrupt(request: web.Request) -> web.Response:
        if headless_voice is None:
            return web.json_response({"ok": False, "error": "headless voice unavailable"}, status=501)
        body = await _optional_json(request)
        reason = str(body.get("reason") or "operator_barge_in")
        res = headless_voice.interrupt(reason=reason)
        if expression_sync is not None:
            expression_sync.on_barge_in(reason=reason)
        return web.json_response(dict(res))

    # ── Audio Direction-of-Arrival (DoA) & Layered Motion Blender ───────
    async def get_droid_doa(_request: web.Request) -> web.Response:
        if expression_sync is None:
            return web.json_response({"ok": False, "error": "doa tracker unavailable"}, status=501)
        return web.json_response({"ok": True, **expression_sync.doa.status()})

    async def post_droid_doa(request: web.Request) -> web.Response:
        if not capture_enabled(request, "microphone"):
            return web.json_response({"ok": False, "error": "microphone_disabled"}, status=403)
        if expression_sync is None:
            return web.json_response({"ok": False, "error": "doa tracker unavailable"}, status=501)
        body = await _optional_json(request)
        status = expression_sync.doa.update(
            float(body.get("azimuth_deg", 0.0)),
            speech_detected=bool(body.get("speech_detected", True)),
            confidence=float(body.get("confidence", 1.0)),
            source=str(body.get("source") or "api"),
        )
        pan = status.get("active_gaze_pan_deg")
        if pan is not None:
            expression_sync.blender.set_gaze_offset(pan_deg=float(pan))
        return web.json_response({"ok": True, **status})

    async def get_droid_motion(_request: web.Request) -> web.Response:
        if expression_sync is None:
            return web.json_response({"ok": False, "error": "motion blender unavailable"}, status=501)
        return web.json_response({"ok": True, **expression_sync.status()})

    # ── Spatial World Model ─────────────────────────────────────────────
    async def get_spatial(request: web.Request) -> web.Response:
        if spatial_world is None:
            return web.json_response({"ok": False, "error": "spatial world unavailable"}, status=501)
        include_stale = request.query.get("include_stale") in ("1", "true", "yes")
        return web.json_response({"ok": True, **spatial_world.snapshot(include_stale=include_stale)})

    async def get_spatial_objects(request: web.Request) -> web.Response:
        if spatial_world is None:
            return web.json_response({"ok": False, "error": "spatial world unavailable"}, status=501)
        include_stale = request.query.get("include_stale") in ("1", "true", "yes")
        label = request.query.get("label") or None
        frame_id = request.query.get("frame_id") or None
        objs = spatial_world.list_objects(label=label, frame_id=frame_id, include_stale=include_stale)
        return web.json_response({"ok": True, "objects": [o.to_dict() for o in objs]})

    async def post_spatial_objects(request: web.Request) -> web.Response:
        if spatial_world is None:
            return web.json_response({"ok": False, "error": "spatial world unavailable"}, status=501)
        body = await _optional_json(request)
        oid = str(body.get("object_id") or "").strip()
        label = str(body.get("label") or "").strip()
        if not oid or not label:
            return web.json_response({"ok": False, "error": "object_id and label are required"}, status=400)
        obj = SpatialObject(
            object_id=oid,
            label=label,
            frame_id=str(body.get("frame_id") or "base_link"),
            x=float(body.get("x") or 0.0),
            y=float(body.get("y") or 0.0),
            z=float(body.get("z") or 0.0),
            confidence=float(body.get("confidence", 0.8)),
            node_id=str(body.get("node_id") or "local"),
            source=str(body.get("source") or "api"),
            ttl_s=float(body.get("ttl_s", 30.0)),
            attributes=dict(body.get("attributes") or {}),
        )
        spatial_world.upsert_object(obj)
        return web.json_response({"ok": True, "object": obj.to_dict()}, status=201)

    async def get_spatial_transforms(request: web.Request) -> web.Response:
        if spatial_world is None:
            return web.json_response({"ok": False, "error": "spatial world unavailable"}, status=501)
        target = request.query.get("target")
        source = request.query.get("source")
        if target and source:
            tf = spatial_world.lookup_transform(target, source)
            if tf is None:
                return web.json_response({"ok": False, "error": f"no transform path {source} -> {target}"}, status=404)
            return web.json_response({"ok": True, "transform": tf.to_dict()})
        return web.json_response({"ok": True, "transforms": [t.to_dict() for t in spatial_world.list_transforms()]})

    async def post_spatial_transforms(request: web.Request) -> web.Response:
        if spatial_world is None:
            return web.json_response({"ok": False, "error": "spatial world unavailable"}, status=501)
        body = await _optional_json(request)
        parent = str(body.get("parent_frame") or "").strip()
        child = str(body.get("child_frame") or "").strip()
        if not parent or not child:
            return web.json_response({"ok": False, "error": "parent_frame and child_frame are required"}, status=400)
        tf = TransformStamped(
            parent_frame=parent,
            child_frame=child,
            x=float(body.get("x") or 0.0),
            y=float(body.get("y") or 0.0),
            z=float(body.get("z") or 0.0),
            roll=float(body.get("roll") or 0.0),
            pitch=float(body.get("pitch") or 0.0),
            yaw=float(body.get("yaw") or 0.0),
        )
        spatial_world.set_transform(tf)
        return web.json_response({"ok": True, "transform": tf.to_dict()}, status=201)

    # ── Multi-Node Hive Mind ────────────────────────────────────────────
    async def get_hive_status(_request: web.Request) -> web.Response:
        if hive_node is None:
            return web.json_response({"ok": False, "error": "hive node unavailable"}, status=501)
        data = dict(hive_node.status())
        if ros2_bridge is not None:
            data["ros2_bridge"] = ros2_bridge.status()
        return web.json_response({"ok": True, **data})

    async def post_hive_enroll(request: web.Request) -> web.Response:
        if hive_node is None:
            return web.json_response({"ok": False, "error": "hive node unavailable"}, status=501)
        if not _has_privileged_scope(request, "hive:admin"):
            return web.json_response({"ok": False, "error": "Peer enrollment requires owner privileges."}, status=403)
        body = await _optional_json(request)
        peer_id = str(body.get("node_id") or "").strip()
        secret = str(body.get("shared_secret") or "").strip()
        if not peer_id or not secret:
            return web.json_response({"ok": False, "error": "node_id and shared_secret are required"}, status=400)
        peer = NodeIdentity(
            node_id=peer_id,
            owner_id=str(body.get("owner_id") or hive_node.local_identity.owner_id),
            display_name=str(body.get("display_name") or peer_id),
            public_key=str(body.get("public_key") or ""),
            chassis_class=str(body.get("chassis_class") or "generic"),
            capabilities=tuple(str(c) for c in (body.get("capabilities") or ())),
            scopes=tuple(str(s) for s in (body.get("scopes") or ("observe", "sync", "delegate"))),
            endpoint=str(body.get("endpoint") or ""),
        )
        try:
            enrolled = hive_node.enroll_peer(peer, shared_secret=secret)
            return web.json_response({"ok": True, "peer": enrolled.to_dict()}, status=201)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def post_hive_revoke(request: web.Request) -> web.Response:
        if hive_node is None:
            return web.json_response({"ok": False, "error": "hive node unavailable"}, status=501)
        if not _has_privileged_scope(request, "hive:admin"):
            return web.json_response({"ok": False, "error": "Peer revocation requires owner privileges."}, status=403)
        body = await _optional_json(request)
        peer_id = str(body.get("node_id") or "").strip()
        if not peer_id:
            return web.json_response({"ok": False, "error": "node_id is required"}, status=400)
        return web.json_response(hive_node.revoke_peer(peer_id))

    async def post_hive_receive(request: web.Request) -> web.Response:
        if hive_node is None:
            return web.json_response({"ok": False, "error": "hive node unavailable"}, status=501)
        body = await _optional_json(request)
        env = HiveEnvelope(
            event_id=str(body.get("event_id") or ""),
            sender_node_id=str(body.get("sender_node_id") or ""),
            owner_id=str(body.get("owner_id") or ""),
            kind=str(body.get("kind") or ""),
            payload=dict(body.get("payload") or {}),
            lamport_ts=int(body.get("lamport_ts") or 0),
            sent_at=float(body.get("sent_at") or time.time()),
            expires_at=float(body.get("expires_at") or 0.0),
            signature=str(body.get("signature") or ""),
        )
        res = hive_node.receive(env)
        return web.json_response(dict(res), status=200 if res.get("ok") else 403)

    async def get_hive_leases(_request: web.Request) -> web.Response:
        if hive_node is None:
            return web.json_response({"ok": False, "error": "hive node unavailable"}, status=501)
        return web.json_response({"ok": True, "leases": hive_node.list_leases()})

    async def post_hive_leases(request: web.Request) -> web.Response:
        if hive_node is None:
            return web.json_response({"ok": False, "error": "hive node unavailable"}, status=501)
        body = await _optional_json(request)
        resource_id = str(body.get("resource_id") or "").strip()
        if not resource_id:
            return web.json_response({"ok": False, "error": "resource_id is required"}, status=400)
        res = hive_node.claim_lease(
            resource_id,
            ttl_s=float(body.get("ttl_s", 30.0)),
            priority=int(body.get("priority", 1)),
            holder_node_id=body.get("holder_node_id"),
        )
        return web.json_response(dict(res), status=200 if res.get("ok") else 409)

    # ── Native Authenticated WebSocket (/v1/ws) ─────────────────────────
    async def gateway_ws(request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20.0)
        await ws.prepare(request)
        actor = str(request.get(actor_key, "unknown"))

        def _snapshot() -> dict[str, Any]:
            safety = safety_supervisor.status() if safety_supervisor is not None else {}
            gov = governor.snapshot() if governor is not None else {}
            pwr = dict(power_manager.status()) if power_manager is not None else {}
            return {
                "type": "status",
                "actor": actor,
                "ts": time.time(),
                "estop_engaged": bool(safety.get("estop_engaged") or gov.get("estop_active")),
                "armed": bool(safety.get("armed", False)),
                "boot_id": safety.get("boot_id", ""),
                "arm_epoch": safety.get("arm_epoch", 0),
                "power_tier": pwr.get("tier", "unknown"),
            }

        await ws.send_json({**_snapshot(), "type": "hello"})
        async for msg in ws:
            if msg.type == WSMsgType.TEXT:
                try:
                    req = json.loads(msg.data)
                except Exception:  # noqa: BLE001
                    logger.debug("Handled exception", exc_info=True)
                    await ws.send_json({"type": "error", "error": "invalid_json"})
                    continue
                if not isinstance(req, dict):
                    await ws.send_json({"type": "error", "error": "json_object_required"})
                    continue
                op = str(req.get("type") or req.get("op") or "").strip().lower()
                if op == "ping":
                    await ws.send_json({"type": "pong", "ts": time.time()})
                elif op == "status":
                    await ws.send_json(_snapshot())
                elif op == "heartbeat" and safety_supervisor is not None:
                    await ws.send_json({"type": "heartbeat_ack", **safety_supervisor.heartbeat(source=f"ws:{actor}")})
                elif op == "estop":
                    reason = str(req.get("reason") or "ws_estop")
                    if governor is not None:
                        governor.trigger_estop(reason)
                    if safety_supervisor is not None:
                        safety_supervisor.engage_estop(reason, source="operator")
                    await ws.send_json({"type": "estop_ack", **_snapshot()})
                else:
                    await ws.send_json({"type": "error", "error": f"unsupported_op:{op}"})
            elif msg.type == WSMsgType.ERROR:
                break
        return ws

    app.router.add_get("/v1/devices", get_devices)
    app.router.add_post("/v1/devices/refresh", post_devices_refresh)
    app.router.add_get("/v1/safety", get_safety)
    app.router.add_post("/v1/safety/heartbeat", post_safety_heartbeat)
    app.router.add_post("/v1/safety/arm", post_safety_arm)
    app.router.add_post("/v1/safety/disarm", post_safety_disarm)
    app.router.add_get("/v1/power", get_power)
    app.router.add_get("/v1/droid/voice/status", get_voice_status)
    app.router.add_post("/v1/droid/voice/start", post_voice_start)
    app.router.add_post("/v1/droid/voice/stop", post_voice_stop)
    app.router.add_post("/v1/droid/voice/mute", post_voice_mute)
    app.router.add_post("/v1/droid/voice/interrupt", post_voice_interrupt)
    app.router.add_get("/v1/droid/doa", get_droid_doa)
    app.router.add_post("/v1/droid/doa", post_droid_doa)
    app.router.add_get("/v1/droid/motion", get_droid_motion)
    app.router.add_get("/v1/spatial", get_spatial)
    app.router.add_get("/v1/spatial/objects", get_spatial_objects)
    app.router.add_post("/v1/spatial/objects", post_spatial_objects)
    app.router.add_get("/v1/spatial/transforms", get_spatial_transforms)
    app.router.add_post("/v1/spatial/transforms", post_spatial_transforms)
    app.router.add_get("/v1/hive/status", get_hive_status)
    app.router.add_post("/v1/hive/enroll", post_hive_enroll)
    app.router.add_post("/v1/hive/revoke", post_hive_revoke)
    app.router.add_post("/v1/hive/receive", post_hive_receive)
    app.router.add_get("/v1/hive/leases", get_hive_leases)
    app.router.add_post("/v1/hive/leases", post_hive_leases)
    app.router.add_get("/v1/ws", gateway_ws)


__all__ = ["register_droid_os_routes"]
