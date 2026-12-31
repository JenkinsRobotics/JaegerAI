"""Modular aiohttp route registrations for Droid embodiment, Live Vision, People, Watch-Along, Minecraft, Nexus telemetry, and Voice."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Callable, Mapping

from aiohttp import web

from .routes_perception_controls import capture_enabled

from .droid_voice import detect_voice_intent
from .routes_helpers import (
    emit_global,
    governor_estop_active,
    is_authenticated_owner_session,
    is_owner_actor,
    optional_json_body,
    owner_local_only,
)
import logging

logger = logging.getLogger(__name__)


def register_embodiment_routes(
    app: web.Application,
    *,
    store: Any,
    hub: Any,
    global_bus: Any = None,
    governor: Any = None,
    droid_embodiment: Any = None,
    droid_actor: Callable[[str, Mapping[str, Any]], dict[str, Any]] | None = None,
    droid_looker: Callable[[str], dict[str, Any]] | None = None,
    droid_object_identifier: Callable[[], dict[str, Any]] | None = None,
    live_vision_controller: Mapping[str, Callable[..., Any]] | None = None,
    watch_along_controller: Mapping[str, Callable[..., Any]] | None = None,
    people_controller: Mapping[str, Callable[..., Any]] | None = None,
    minecraft_embodiment: Any = None,
    jp01_embodiment: Any = None,
    voice_presence: Any = None,
    vision_buffer: Any = None,
    nexus_provider: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    transcribe_clip_fn: Callable[..., dict[str, Any]] | None = None,
) -> None:
    """Register `/v1/hardware/nexus/*`, `/v1/embodiment/*`, `/v1/droid/*`, `/v1/watch/*`, and `/v1/presence/voice/hear`."""

    async def get_nexus_jp01_channels(_request: web.Request) -> web.Response:
        if nexus_provider is None:
            return web.json_response({"ok": False, "error": "nexus bridge unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(nexus_provider, {"action": "jp01_channels"}))

    async def get_nexus_info(request: web.Request) -> web.Response:
        if nexus_provider is None:
            return web.json_response({"ok": False, "error": "nexus bridge unavailable"}, status=501)
        url = request.query.get("station_url") or "http://127.0.0.1:8000"
        try:
            return web.json_response(await asyncio.to_thread(nexus_provider, {"action": "info", "station_url": url}))
        except (PermissionError, ValueError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc), "station_url": url}, status=502)

    async def get_nexus_snapshot(request: web.Request) -> web.Response:
        if nexus_provider is None:
            return web.json_response({"ok": False, "error": "nexus bridge unavailable"}, status=501)
        url = request.query.get("station_url") or "http://127.0.0.1:8000"
        try:
            return web.json_response(await asyncio.to_thread(nexus_provider, {"action": "snapshot", "station_url": url}))
        except (PermissionError, ValueError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc), "station_url": url}, status=502)

    async def embodiment_status(_request: web.Request) -> web.Response:
        return web.json_response({
            "ok": True,
            "droid": droid_embodiment.observe() if droid_embodiment is not None else None,
            "minecraft": minecraft_embodiment.observe() if minecraft_embodiment is not None else None,
            "jp01": jp01_embodiment.observe() if jp01_embodiment is not None else None,
            "voice": voice_presence.snapshot() if voice_presence is not None else None,
            "vision": vision_buffer.stats() if vision_buffer is not None else None,
        })

    async def embodiment_act(request: web.Request) -> web.Response:
        target = request.match_info["body"]
        body = await request.json()
        action = str(body.get("action") or "")
        params = dict(body.get("params") or {})
        emb = minecraft_embodiment if target == "minecraft" else (jp01_embodiment if target == "jp01" else (droid_embodiment if target == "droid" else None))
        if emb is None:
            return web.json_response({"ok": False, "error": f"unknown embodiment:{target}"}, status=404)
        if target == "droid":
            if action == "wake" and governor_estop_active(governor):
                obs = emb.observe()
                return web.json_response(
                    {"ok": False, "error": "estop_active", "awake": False, "sleeping": bool(obs.get("sleeping", False))},
                    status=409,
                )
            res = await asyncio.to_thread(emb.act, action, params)
            emit_global(global_bus, "droid.changed", {"action": action, "ok": bool(res.get("ok"))})
        else:
            res = emb.act(action, params)
            if target == "minecraft":
                emit_global(global_bus, "minecraft.changed", {"action": action, "ok": bool(res.get("ok"))})
        return web.json_response(dict(res), status=200 if res.get("ok") else 409)

    async def minecraft_radar(request: web.Request) -> web.Response:
        if minecraft_embodiment is None:
            return web.json_response({"ok": False, "error": "minecraft embodiment unavailable"}, status=501)
        try:
            radius = max(4, min(int(request.query.get("radius") or "8"), 10))
        except ValueError:
            radius = 8
        return web.json_response(await asyncio.to_thread(minecraft_embodiment.get_radar, radius=radius))

    async def minecraft_checkpoint(request: web.Request) -> web.Response:
        if minecraft_embodiment is None:
            return web.json_response({"ok": False, "error": "minecraft unavailable"}, status=501)
        body = await optional_json_body(request)
        return web.json_response(dict(minecraft_embodiment.checkpoint(reason=str(body.get("reason") or "manual"))))

    async def get_droid_reflex(_request: web.Request) -> web.Response:
        if droid_embodiment is None or not hasattr(droid_embodiment, "reflex"):
            return web.json_response({"ok": False, "error": "droid reflex unavailable"}, status=501)
        return web.json_response({"ok": True, "reflex": droid_embodiment.reflex.status()})

    async def post_droid_reflex(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Droid reflex settings require owner access."}, status=403)
        if droid_embodiment is None or not hasattr(droid_embodiment, "reflex"):
            return web.json_response({"ok": False, "error": "droid reflex unavailable"}, status=501)
        body = await optional_json_body(request)
        if body.get("touch"):
            droid_embodiment.reflex.touch(str(body.get("reason") or "owner_ping"))
        updated = droid_embodiment.reflex.update_config(
            auto_park_enabled=bool(body["auto_park_enabled"]) if "auto_park_enabled" in body else None,
            idle_park_s=float(body["idle_park_s"]) if "idle_park_s" in body else None,
        )
        emit_global(global_bus, "droid.reflex_updated", updated)
        return web.json_response({"ok": True, "reflex": updated})

    async def droid_status(_request: web.Request) -> web.Response:
        if droid_embodiment is None:
            return web.json_response({"ok": False, "error": "droid embodiment unavailable"}, status=501)
        obs = dict(droid_embodiment.observe())
        estop_active = governor_estop_active(governor) if governor is not None else bool(obs.get("estop_latched"))
        return web.json_response({"ok": True, **obs, "estop_active": estop_active})

    async def droid_sleep(request: web.Request) -> web.Response:
        if droid_embodiment is None:
            return web.json_response({"ok": False, "error": "droid embodiment unavailable"}, status=501)
        body = await optional_json_body(request)
        reason = str(body.get("reason") or "operator")
        res = await asyncio.to_thread(droid_embodiment.sleep, reason=reason)
        emit_global(global_bus, "droid.changed", {"action": "sleep", "awake": False, "reason": reason})
        if droid_actor is not None:
            try:
                sid = store.main_chat_session()["session_id"]
                hub.publish(sid, "camera.state", {
                    "action": "sleep", "awake": False, "sleeping": True, "camera": "parked",
                    "tracking": False, "scanning": False, "live_vision": False, "pose": dict(res.get("pose") or {}), "ts": time.time(),
                })
            except Exception:
                logger.debug("Suppressed exception", exc_info=True)
        return web.json_response(dict(res), status=200)

    async def droid_wake(request: web.Request) -> web.Response:
        if droid_embodiment is None:
            return web.json_response({"ok": False, "error": "droid embodiment unavailable"}, status=501)
        obs = droid_embodiment.observe()
        estop_latched = bool(getattr(droid_embodiment, "_estop_latched", False) or obs.get("estop_latched"))
        if governor_estop_active(governor) or estop_latched:
            return web.json_response(
                {"ok": False, "error": "estop_active", "awake": False, "sleeping": bool(obs.get("sleeping", False))},
                status=409,
            )
        body = await optional_json_body(request)
        reason = str(body.get("reason") or "operator")
        res = await asyncio.to_thread(droid_embodiment.wake, reason=reason)
        emit_global(global_bus, "droid.changed", {"action": "wake", "awake": bool(res.get("awake"))})
        if res.get("ok"):
            try:
                sid = store.main_chat_session()["session_id"]
                hub.publish(sid, "camera.state", {
                    "action": "wake", "awake": True, "sleeping": False, "camera": "ready",
                    "tracking": False, "scanning": False, "live_vision": False, "pose": dict(res.get("pose") or {}), "ts": time.time(),
                })
            except Exception:
                logger.debug("Suppressed exception", exc_info=True)
        return web.json_response(dict(res), status=200 if res.get("ok") else 409)

    async def droid_act_route(request: web.Request) -> web.Response:
        if droid_actor is None and droid_embodiment is None:
            return web.json_response({"ok": False, "error": "droid embodiment unavailable"}, status=501)
        body = await optional_json_body(request)
        action = str(body.get("action") or "").strip()
        if not action:
            return web.json_response({"ok": False, "error": "action is required"}, status=400)
        if action not in ("sleep", "park", "camera_off") and governor_estop_active(governor):
            return web.json_response({"ok": False, "error": "estop_active"}, status=409)
        res = await (asyncio.to_thread(droid_actor, action, body) if droid_actor is not None else asyncio.to_thread(droid_embodiment.act, action, body))
        return web.json_response(dict(res), status=200 if res.get("ok") else 409)

    async def droid_look_route(request: web.Request) -> web.Response:
        if not capture_enabled(request, "camera"):
            return web.json_response({"ok": False, "error": "camera_disabled"}, status=403)
        if droid_looker is None:
            return web.json_response({"ok": False, "error": "droid vision unavailable"}, status=501)
        body = await optional_json_body(request)
        question = str(body.get("question") or "Identify what is visible right now in one or two concise sentences.").strip()
        try:
            return web.json_response({"ok": True, **(await asyncio.to_thread(droid_looker, question))})
        except RuntimeError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=503)

    async def droid_live_vision_status(_request: web.Request) -> web.Response:
        if live_vision_controller is None:
            return web.json_response({"ok": False, "error": "live vision unavailable"}, status=501)
        return web.json_response({"ok": True, "status": live_vision_controller["status"]()})

    async def droid_live_vision_start(request: web.Request) -> web.Response:
        if not capture_enabled(request, "camera"):
            return web.json_response({"ok": False, "error": "camera_disabled"}, status=403)
        if live_vision_controller is None:
            return web.json_response({"ok": False, "error": "live vision unavailable"}, status=501)
        body = await optional_json_body(request)
        res = await asyncio.to_thread(
            live_vision_controller["start"],
            device_index=str(body.get("device_index") or "0"),
            poll_interval_s=float(body.get("poll_interval_s") or 1.0),
            min_scene_gap_s=float(body.get("min_scene_gap_s") or 2.5),
        )
        return web.json_response(dict(res), status=200 if res.get("ok") else 409)

    async def droid_live_vision_stop(request: web.Request) -> web.Response:
        if live_vision_controller is None:
            return web.json_response({"ok": False, "error": "live vision unavailable"}, status=501)
        body = await optional_json_body(request)
        return web.json_response(dict(await asyncio.to_thread(live_vision_controller["stop"], reason=str(body.get("reason") or "owner_request"))))

    async def droid_people_list(_request: web.Request) -> web.Response:
        if people_controller is None:
            return web.json_response({"ok": False, "error": "people registry unavailable"}, status=501)
        return web.json_response({"ok": True, "people": people_controller["list"](), "last_scan": people_controller["last_scan"]()})

    async def droid_people_scan(request: web.Request) -> web.Response:
        if not capture_enabled(request, "camera"):
            return web.json_response({"ok": False, "error": "camera_disabled"}, status=403)
        if people_controller is None:
            return web.json_response({"ok": False, "error": "people registry unavailable"}, status=501)
        body = await optional_json_body(request)
        res = await asyncio.to_thread(people_controller["scan"], center_on_primary=bool(body.get("center_on_primary", False)))
        return web.json_response(dict(res), status=200 if res.get("ok") else 409)

    async def droid_people_enroll(request: web.Request) -> web.Response:
        body = await optional_json_body(request)
        enroll_camera = bool(body.get("enroll_camera", True))
        if enroll_camera and not capture_enabled(request, "camera"):
            return web.json_response({"ok": False, "error": "camera_disabled"}, status=403)
        if people_controller is None:
            return web.json_response({"ok": False, "error": "people registry unavailable"}, status=501)
        name = str(body.get("name") or "").strip()
        if not name:
            return web.json_response({"ok": False, "error": "name is required"}, status=400)
        res = await asyncio.to_thread(
            people_controller["enroll"], name=name, role=str(body.get("role") or "friend"), notes=str(body.get("notes") or ""),
            position=str(body.get("position") or "auto"),
            face_slot=int(body["face_slot"]) if body.get("face_slot") is not None else None,
            enroll_camera=enroll_camera,
        )
        return web.json_response(dict(res), status=200 if res.get("ok") else 409)

    async def droid_people_delete(request: web.Request) -> web.Response:
        if people_controller is None:
            return web.json_response({"ok": False, "error": "people registry unavailable"}, status=501)
        pid = str(request.match_info.get("person_id") or "").strip()
        removed = bool(await asyncio.to_thread(people_controller["forget"], pid))
        return web.json_response({"ok": removed, "person_id": pid}, status=200 if removed else 404)

    async def droid_detections(_request: web.Request) -> web.Response:
        if not capture_enabled(_request, "camera"):
            return web.json_response({"ok": False, "error": "camera_disabled", "faces": [], "objects": []}, status=403)
        if droid_embodiment is None or not hasattr(droid_embodiment, "latest_detections"):
            return web.json_response({"ok": False, "faces": [], "objects": []}, status=501)
        return web.json_response({"ok": True, **dict(await asyncio.to_thread(droid_embodiment.latest_detections))})

    async def droid_identify_objects(_request: web.Request) -> web.Response:
        if not capture_enabled(_request, "camera"):
            return web.json_response({"ok": False, "error": "camera_disabled"}, status=403)
        if droid_object_identifier is None:
            return web.json_response({"ok": False, "error": "object identification unavailable"}, status=501)
        try:
            return web.json_response(dict(await asyncio.to_thread(droid_object_identifier)))
        except RuntimeError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=503)

    async def watch_status_route(_request: web.Request) -> web.Response:
        if watch_along_controller is None:
            return web.json_response({"ok": False, "error": "watch_along unavailable"}, status=501)
        return web.json_response({"ok": True, **watch_along_controller["status"]()})

    async def watch_media_segment_route(request: web.Request) -> web.Response:
        if watch_along_controller is None:
            return web.json_response({"ok": False, "error": "watch_along unavailable"}, status=501)
        return web.json_response(dict(await asyncio.to_thread(watch_along_controller["ingest_media"], await optional_json_body(request))))

    async def watch_room_check_route(request: web.Request) -> web.Response:
        if not capture_enabled(request, "microphone"):
            return web.json_response({"ok": False, "error": "microphone_disabled"}, status=403)
        if watch_along_controller is None:
            return web.json_response({"ok": False, "error": "watch_along unavailable"}, status=501)
        return web.json_response(dict(await asyncio.to_thread(watch_along_controller["room_check"], await optional_json_body(request))))

    async def watch_recall_route(request: web.Request) -> web.Response:
        if watch_along_controller is None:
            return web.json_response({"ok": False, "error": "watch_along unavailable"}, status=501)
        body = await optional_json_body(request)
        res = await asyncio.to_thread(watch_along_controller["recall"], str(body.get("question") or "").strip(), top_k=int(body.get("top_k") or 8))
        return web.json_response({"ok": True, **res})

    async def droid_devices(request: web.Request) -> web.Response:
        if droid_embodiment is None:
            return web.json_response({"ok": False, "error": "droid embodiment unavailable"}, status=501)
        refresh = request.query.get("refresh", "0").lower() in ("1", "true", "yes")
        devs = droid_embodiment.refresh_devices() if refresh else droid_embodiment.observe()["devices"]
        return web.json_response({"ok": True, "devices": devs})

    async def droid_capture(request: web.Request) -> web.Response:
        if not capture_enabled(request, "camera"):
            return web.json_response({"ok": False, "error": "camera_disabled"}, status=403)
        if droid_embodiment is None:
            return web.json_response({"ok": False, "error": "droid embodiment unavailable"}, status=501)
        body = await optional_json_body(request)
        res = await asyncio.to_thread(
            droid_embodiment.capture_frame,
            device_index=str(body.get("device_index") or "0"),
            summary=str(body.get("summary") or ""),
            include_preview=body.get("include_preview") is True,
        )
        return web.json_response(res, status=200 if res.get("ok") else 409)

    voice_lock = asyncio.Lock()

    async def droid_transcribe(request: web.Request) -> web.Response:
        if not capture_enabled(request, "microphone"):
            return web.json_response({"ok": False, "error": "microphone_disabled"}, status=403)
        dictation = request.path == "/v1/voice/transcribe"
        if dictation and not is_authenticated_owner_session(request):
            return web.json_response({"error": "Dictation requires local owner access."}, status=403)
        if voice_lock.locked():
            return web.json_response({"error": "A voice clip is already being transcribed."}, status=409)
        if transcribe_clip_fn is None:
            return web.json_response({"error": "transcribe unavailable"}, status=501)
        async with voice_lock:
            audio = bytearray()
            async for chunk in request.content.iter_chunked(64 * 1024):
                audio.extend(chunk)
                if len(audio) > 2 * 1024 * 1024:
                    return web.json_response({"error": "Voice clip is too large."}, status=413)
            if not audio:
                return web.json_response({"error": "No voice audio received."}, status=400)
            try:
                speaker_gate = False if dictation else (request.query.get("speaker_gate", "1") != "0")
                result = await asyncio.to_thread(
                    transcribe_clip_fn, bytes(audio), enroll=not dictation and request.query.get("enroll") == "1", require_speaker_gate=speaker_gate,
                )
            except RuntimeError as exc:
                return web.json_response({"error": str(exc)}, status=422)
            if dictation:
                return web.json_response(result)
            if isinstance(result, dict) and "intent" not in result:
                intent = detect_voice_intent(str(result.get("transcript") or ""))
                if intent:
                    result = {**result, "intent": intent}
            if droid_embodiment is not None and hasattr(droid_embodiment, "reflex"):
                droid_embodiment.reflex.touch("voice_clip")
            if isinstance(result, dict) and result.get("transcript"):
                emit_global(global_bus, "droid.voice_heard", {"transcript": str(result.get("transcript") or "")[:120]})
            return web.json_response(result)

    camera_preview_lock = asyncio.Lock()

    async def droid_camera_stream(request: web.Request) -> web.StreamResponse:
        if not capture_enabled(request, "camera"):
            return web.json_response({"ok": False, "error": "camera_disabled"}, status=503)
        if droid_embodiment is None:
            return web.Response(status=501)
        if camera_preview_lock.locked():
            return web.Response(status=409, text="Camera preview already open")
        async with camera_preview_lock:
            frames = droid_embodiment.stream_camera()
            response = web.StreamResponse(headers={"Content-Type": "multipart/x-mixed-replace; boundary=frame", "Cache-Control": "no-store"})
            try:
                async for frame in frames:
                    if not capture_enabled(request, "camera"):
                        break
                    if request.transport is None or request.transport.is_closing():
                        break
                    if not response.prepared:
                        await response.prepare(request)
                    header = f"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: {len(frame)}\r\n\r\n"
                    await response.write(header.encode("ascii") + frame + b"\r\n")
            except (ConnectionError, asyncio.TimeoutError, RuntimeError):
                if not response.prepared:
                    return web.Response(status=503, text="Camera preview unavailable")
            finally:
                await frames.aclose()
            if not response.prepared:
                return web.Response(status=503, text="Camera preview unavailable")
            return response

    async def presence_voice_hear(request: web.Request) -> web.Response:
        if not capture_enabled(request, "microphone"):
            return web.json_response({"ok": False, "error": "microphone_disabled"}, status=403)
        if voice_presence is None:
            return web.json_response({"ok": False, "error": "voice presence unavailable"}, status=501)
        body = await request.json()
        dec = voice_presence.on_heard_transcript(str(body.get("transcript") or ""), in_active_dialog=bool(body.get("in_active_dialog", False)))
        return web.json_response({"ok": True, "decision": dec.to_dict(), "voice": voice_presence.snapshot()})

    app.router.add_get("/v1/hardware/nexus/jp01-channels", get_nexus_jp01_channels)
    app.router.add_get("/v1/hardware/nexus/info", get_nexus_info)
    app.router.add_get("/v1/hardware/nexus/snapshot", get_nexus_snapshot)
    app.router.add_get("/v1/embodiment/status", embodiment_status)
    app.router.add_post("/v1/embodiment/{body}/act", embodiment_act)
    app.router.add_get("/v1/embodiment/minecraft/radar", minecraft_radar)
    app.router.add_post("/v1/embodiment/minecraft/checkpoint", minecraft_checkpoint)
    app.router.add_get("/v1/droid/status", droid_status)
    app.router.add_get("/v1/droid/reflex", get_droid_reflex)
    app.router.add_post("/v1/droid/reflex", post_droid_reflex)
    app.router.add_post("/v1/droid/sleep", droid_sleep)
    app.router.add_post("/v1/droid/wake", droid_wake)
    app.router.add_post("/v1/droid/act", droid_act_route)
    app.router.add_post("/v1/droid/look", droid_look_route)
    app.router.add_get("/v1/droid/people", droid_people_list)
    app.router.add_get("/v1/droid/detections", droid_detections)
    app.router.add_post("/v1/droid/identify-objects", droid_identify_objects)
    app.router.add_post("/v1/droid/people/scan", droid_people_scan)
    app.router.add_post("/v1/droid/people/enroll", droid_people_enroll)
    app.router.add_delete("/v1/droid/people/{person_id}", droid_people_delete)
    app.router.add_get("/v1/droid/live-vision", droid_live_vision_status)
    app.router.add_post("/v1/droid/live-vision/start", droid_live_vision_start)
    app.router.add_post("/v1/droid/live-vision/stop", droid_live_vision_stop)
    app.router.add_get("/v1/watch/status", watch_status_route)
    app.router.add_post("/v1/watch/media-segment", watch_media_segment_route)
    app.router.add_post("/v1/watch/room-check", watch_room_check_route)
    app.router.add_post("/v1/watch/recall", watch_recall_route)
    app.router.add_get("/v1/droid/devices", droid_devices)
    app.router.add_post("/v1/droid/capture", droid_capture)
    app.router.add_post("/v1/droid/transcribe", droid_transcribe)
    app.router.add_post("/v1/voice/transcribe", droid_transcribe)
    app.router.add_get("/v1/droid/camera-stream", droid_camera_stream, allow_head=False)
    app.router.add_post("/v1/presence/voice/hear", presence_voice_hear)


__all__ = ["register_embodiment_routes"]
