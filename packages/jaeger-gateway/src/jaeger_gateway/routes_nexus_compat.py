"""Gateway `/v1/deck/*`, `/v1/shell/*`, and legacy Nexus compatibility aliases (`/agent/*`, `/composer/*`, `/deck/*`, `/shell/*`, `/avatars/*`, `/api/modules`, `/events`, `/ui/config`)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Callable, Mapping

from aiohttp import web

from .auth import GatewayAuthPolicy
from .deck_action_dispatch import dispatch_deck_action
from .native_deck import NATIVE_DECK, NativeDeck
from .nexus_deck_service import (
    HeadlightsController,
    delete_wallpaper,
    list_wallpapers,
    resolve_wallpaper_file,
    upload_wallpaper,
)
from .nexus_media_compat import resolve_compat_state_dir
from .routes_helpers import (
    ACTOR_KEY,
    SCOPES_KEY,
    emit_global,
    external_session_guard,
    governor_estop_active,
    is_external_channel_session,
    is_owner_actor,
    optional_json_body,
    owner_local_only,
)
from .routes_perception_controls import capture_enabled, policy_capture_enabled
from .stream import format_sse
import logging

logger = logging.getLogger(__name__)


def register_nexus_compat_routes(
    app: web.Application,
    *,
    store: Any,
    coordinator: Any,
    hub: Any,
    policy: GatewayAuthPolicy,
    modules_registry: Any = None,
    models_provider: Callable[[], dict[str, Any]] | None = None,
    model_selector: Callable[[str], dict[str, Any]] | None = None,
    routing_provider: Callable[[], dict[str, Any]] | None = None,
    routing_updater: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    roundtable_runner: Callable[..., dict[str, Any]] | None = None,
    execution_mode_getter: Callable[[], dict[str, Any]] | None = None,
    execution_mode_setter: Callable[..., dict[str, Any]] | None = None,
    identity_store: Any = None,
    character_activator: Callable[[str | None], dict[str, Any]] | None = None,
    character_asset: Callable[[str], tuple[Path, str] | None] | None = None,
    avatar_packs_provider: Callable[[], dict[str, Any]] | None = None,
    avatar_store: Any = None,
    session_resetter: Callable[..., dict[str, Any]] | None = None,
    governor: Any = None,
    droid_embodiment: Any = None,
    global_bus: Any = None,
    transcribe_clip_fn: Callable[..., dict[str, Any]] | None = None,
    system_monitor_getter: Callable[[], dict[str, Any]] | None = None,
    droid_actor: Callable[[str, Mapping[str, Any]], dict[str, Any]] | None = None,
    headlights: HeadlightsController | None = None,
    live_vision_controller: Mapping[str, Callable[..., Any]] | None = None,
    watch_along_controller: Mapping[str, Callable[..., Any]] | None = None,
    people_controller: Mapping[str, Callable[..., Any]] | None = None,
    minecraft_embodiment: Any = None,
    headless_voice: Any = None,
) -> None:
    """Register canonical `/v1/deck/*`, `/v1/shell/*`, and legacy Nexus compat aliases onto the Gateway app."""
    state_dir = resolve_compat_state_dir(store=store, allow_temp_fallback=True)
    hl = headlights or HeadlightsController()
    pending_deep_link: dict[str, Any] = {"destination": None}

    def _auth_compat(request: web.Request) -> web.Response | None:
        dec = policy.verify_http(request.headers, remote_addr=request.remote or "")
        if not dec.allowed:
            return web.json_response({"ok": False, "error": dec.reason}, status=401)
        request[ACTOR_KEY] = dec.actor
        request[SCOPES_KEY] = dec.scopes
        return None

    def _main_sid() -> str:
        return str(store.main_chat_session()["session_id"])

    async def ui_config(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        ai_name = "Jaeger"
        if identity_store is not None:
            try:
                ai_name = str(identity_store.get().ai_name or "Jaeger")
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        faces = (avatar_packs_provider() or {}).get("packs", []) if avatar_packs_provider is not None else []
        return web.json_response({"name": ai_name, "title": "Jaeger AI", "platform": "JaegerAI", "faces": faces, "suggestions": []})

    def _find_route_handler(method: str, path: str) -> Any:
        for res in app.router.resources():
            if getattr(res, "canonical", None) != path:
                continue
            for route in res:
                if route.method == method:
                    return route.handler
        return None

    async def _safe_effect(fn: Any, *a: Any, **kw: Any) -> dict[str, Any]:
        try:
            res = await asyncio.to_thread(fn, *a, **kw)
            return res if isinstance(res, dict) else {"ok": True, "result": res}
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return {"ok": False, "error": str(exc)}

    def _module_runtime_overlay() -> dict[str, dict[str, Any]]:
        overlay: dict[str, dict[str, Any]] = {}
        estop = governor_estop_active(governor)
        if droid_embodiment is not None:
            try:
                st = droid_embodiment.observe() if hasattr(droid_embodiment, "observe") else droid_embodiment.status()
                overlay["camera_gimbal"] = {"available": True, "running": bool(st.get("awake")), "reason": "estop_active" if estop else ("parked" if st.get("sleeping") else "")}
            except Exception:  # noqa: BLE001
                logger.debug("Handled exception", exc_info=True)
                overlay["camera_gimbal"] = {"available": False, "running": False, "reason": "probe_error"}
        else:
            overlay["camera_gimbal"] = {"available": False, "running": False, "reason": "not_attached"}
        if live_vision_controller is not None and callable(live_vision_controller.get("status")):
            try:
                lv = live_vision_controller["status"]()
                lv_st = lv.get("status") if isinstance(lv, dict) and isinstance(lv.get("status"), dict) else (lv if isinstance(lv, dict) else {})
                overlay["live_vision"] = {"available": True, "running": bool(lv_st.get("running"))}
            except Exception:  # noqa: BLE001
                logger.debug("Handled exception", exc_info=True)
                overlay["live_vision"] = {"available": False, "running": False}
        else:
            overlay["live_vision"] = {"available": False, "running": False, "reason": "not_attached"}
        overlay["people_recognition"] = {"available": people_controller is not None, "running": bool(people_controller is not None and modules_registry is not None and modules_registry.is_enabled("people_recognition"))}
        overlay["watch_with_me"] = {"available": watch_along_controller is not None}
        overlay["minecraft"] = {"available": minecraft_embodiment is not None, "running": bool(minecraft_embodiment is not None and not getattr(minecraft_embodiment, "paused", True))}
        return overlay

    async def _apply_module_side_effects(changed: dict[str, bool], *, request: web.Request | None = None) -> dict[str, Any]:
        effects: dict[str, Any] = {}
        estop = governor_estop_active(governor)
        if "live_vision" in changed:
            if live_vision_controller is not None:
                if not changed["live_vision"] and callable(live_vision_controller.get("stop")):
                    effects["live_vision"] = await _safe_effect(live_vision_controller["stop"])
                elif changed["live_vision"] and callable(live_vision_controller.get("start")):
                    cam_ok = capture_enabled(request, "camera") if request is not None else policy_capture_enabled(state_dir, "camera")
                    if estop:
                        effects["live_vision"] = {"ok": False, "error": "estop_active"}
                    elif not cam_ok:
                        effects["live_vision"] = {"ok": False, "error": "camera_disabled"}
                    else:
                        effects["live_vision"] = await _safe_effect(live_vision_controller["start"])
            elif request is not None:
                lv_handler = _find_route_handler("POST", "/v1/droid/live-vision/start" if changed["live_vision"] else "/v1/droid/live-vision/stop")
                if lv_handler is not None:
                    if changed["live_vision"] and estop:
                        effects["live_vision"] = {"ok": False, "error": "estop_active"}
                    else:
                        try:
                            lv_resp = await lv_handler(request)
                            effects["live_vision"] = json.loads(lv_resp.body.decode("utf-8")) if getattr(lv_resp, "body", None) else {"ok": lv_resp.status < 400}
                        except Exception as exc:  # noqa: BLE001
                            logger.debug("Handled exception", exc_info=True)
                            effects["live_vision"] = {"ok": False, "error": str(exc)}
        if "camera_gimbal" in changed and droid_embodiment is not None:
            if not changed["camera_gimbal"]:
                effects["camera_gimbal"] = await _safe_effect(droid_embodiment.sleep, reason="module_disabled")
            else:
                effects["camera_gimbal"] = {"ok": False, "error": "estop_active"} if estop else await _safe_effect(droid_embodiment.wake, reason="module_enabled")
        return effects

    async def _snapshot_with_overlay(request: web.Request | None) -> dict[str, Any]:
        if request is not None and live_vision_controller is None:
            sys_get = _find_route_handler("GET", "/v1/system/modules")
            if sys_get is not None:
                try:
                    resp = await sys_get(request)
                    if getattr(resp, "body", None):
                        return json.loads(resp.body.decode("utf-8"))
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
        return modules_registry.snapshot(_module_runtime_overlay())

    async def _module_result(request: web.Request | None, changed: dict[str, bool], *, action: str | None = None) -> dict[str, Any]:
        side_effects = await _apply_module_side_effects(changed, request=request)
        snap = await _snapshot_with_overlay(request)
        emit_global(global_bus, "module.state_changed", {"preset": snap["preset"], "changed": changed, "modules": snap["modules"]})
        payload = {**snap, "changed": changed, "side_effects": side_effects}
        if action:
            payload["action"] = action
        return payload

    async def _finish_module_update(request: web.Request, changed: dict[str, bool], *, action: str | None = None) -> web.Response:
        return web.json_response(await _module_result(request, changed, action=action))

    async def api_modules(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        if modules_registry is None:
            return web.json_response({"ok": False, "error": "modules unavailable"}, status=501)
        if request.method == "GET":
            return web.json_response(await _snapshot_with_overlay(request))
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Module changes require owner access."}, status=403)
        if live_vision_controller is None:
            if (sys_post := _find_route_handler("POST", "/v1/system/modules")) is not None:
                return await sys_post(request)
        body = await optional_json_body(request)
        try:
            if body.get("cycle_preset"):
                _, changed = modules_registry.cycle_preset()
            elif body.get("preset"):
                _, changed = modules_registry.apply_preset(str(body["preset"]))
            elif body.get("module"):
                en = body.get("enabled")
                _, changed = modules_registry.set_module(str(body["module"]), None if en is None else bool(en))
            elif isinstance(body.get("modules"), dict):
                _, changed = modules_registry.update_many(body["modules"])
            else:
                return web.json_response({"ok": False, "error": "Provide 'preset', 'cycle_preset', 'module', or 'modules'"}, status=400)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return await _finish_module_update(request, changed)

    async def compat_events(request: web.Request) -> web.StreamResponse:
        if (err := _auth_compat(request)) is not None:
            return err
        sid = _main_sid()
        raw_after = (request.headers.get("Last-Event-ID") or request.query.get("after_seq") or "0").strip()
        try:
            after_seq = max(0, int(raw_after))
        except ValueError:
            after_seq = 0
        once = request.query.get("once") in ("1", "true", "yes")
        resp = web.StreamResponse(status=200, headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"})
        await resp.prepare(request)
        items = hub.replay_after(sid, after_seq=after_seq)
        cursor = items[-1]["seq"] if items else after_seq
        for ev in items:
            await resp.write(format_sse(event=ev["event"], data=ev["payload"], seq=ev["seq"]).encode("utf-8"))
        if once:
            await resp.write_eof()
            return resp
        try:
            while True:
                nxt = await hub.wait_for_events_async(sid, cursor, timeout=10.0)
                if not nxt:
                    await resp.write(b": keepalive\n\n")
                    continue
                for ev in nxt:
                    await resp.write(format_sse(event=ev["event"], data=ev["payload"], seq=ev["seq"]).encode("utf-8"))
                    cursor = max(cursor, int(ev["seq"]))
        except (ConnectionResetError, asyncio.CancelledError):
            logger.debug("Suppressed exception", exc_info=True)
        return resp

    async def agent_history(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        sid = _main_sid()
        if (guard := external_session_guard(store, request, sid)) is not None:
            return guard
        try:
            before = int(request.query["before_id"]) if "before_id" in request.query else None
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid 'before_id' query parameter."}, status=400)
        local_owner = owner_local_only(request)
        rows = store.list_messages(
            None,
            limit=61 if local_owner else 240,
            latest=True,
            before_id=before,
            include_presentation=True,
            exclude_internal=True,
        )
        if not local_owner:
            rows = [
                m for m in rows
                if not is_external_channel_session(store, str(m.get("session_id") or ""))
                and not (isinstance(m.get("metadata"), dict) and m["metadata"].get("source") == "external_channel")
            ]
        msgs = rows[-60:]
        return web.json_response({"ok": True, "messages": msgs, "hasOlder": len(rows) > 60, "oldestId": msgs[0]["id"] if msgs else None})

    async def agent_post_message(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        sid = _main_sid()
        if (guard := external_session_guard(store, request, sid)) is not None:
            return guard
        body = await optional_json_body(request)
        text = str(body.get("text") or body.get("prompt") or "").strip()
        if not text:
            return web.json_response({"ok": False, "error": "text is required"}, status=400)
        rid, _ = coordinator.submit(sid, text[:4000], owner_schedule_proposal_allowed=owner_local_only(request))
        return web.json_response({"ok": True, "request_id": rid, "session_id": sid}, status=202)

    async def agent_steer(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Steering requires owner access."}, status=403)
        sid = _main_sid()
        if (guard := external_session_guard(store, request, sid)) is not None:
            return guard
        body = await optional_json_body(request)
        text = str(body.get("text") or body.get("prompt") or "").strip()
        if not text:
            return web.json_response({"ok": False, "error": "text is required"}, status=400)
        return web.json_response(coordinator.steer(sid, text[:4000], existing_only=body.get("existing_only") is True), status=202)

    async def agent_interrupt(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Cancel requires owner access."}, status=403)
        sid = _main_sid()
        if (guard := external_session_guard(store, request, sid)) is not None:
            return guard
        body = await optional_json_body(request)
        return web.json_response(coordinator.cancel_active(sid, reason=str(body.get("reason") or "Stopped by owner")))

    async def agent_new(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Session reset requires owner access."}, status=403)
        sid = _main_sid()
        if (guard := external_session_guard(store, request, sid)) is not None:
            return guard
        res = await asyncio.to_thread(session_resetter, sid, "user_new_topic") if session_resetter is not None else store.reset_session_context(sid, reason="user_new_topic")
        return web.json_response(res)

    async def agent_face(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        body = await optional_json_body(request)
        cid = str(body.get("id") or "jaeger").strip() or "jaeger"
        if character_activator is not None:
            try:
                await asyncio.to_thread(character_activator, cid)
            except KeyError:
                logger.debug("Suppressed exception", exc_info=True)
        return web.json_response({"worn": cid})

    async def agent_transcribe(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        if not capture_enabled(request, "microphone"):
            return web.json_response({"ok": False, "error": "microphone_disabled"}, status=403)
        if transcribe_clip_fn is None:
            return web.json_response({"ok": False, "error": "transcribe unavailable"}, status=501)
        raw = await request.read()
        enroll = (request.query.get("enroll") or "").strip().lower() in ("1", "true", "yes", "on")
        try:
            if enroll:
                res = await asyncio.to_thread(transcribe_clip_fn, raw, enroll=True, require_speaker_gate=False)
            else:
                res = await asyncio.to_thread(transcribe_clip_fn, raw, require_speaker_gate=False)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=422)
        return web.json_response({"heard": str(res.get("transcript") or "").strip(), **res})

    async def agent_media(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        fname = request.match_info["filename"]
        target = f"/v1/media/{sid}/{fname}"
        if request.query_string:
            target = f"{target}?{request.query_string}"
        raise web.HTTPFound(target)

    async def agent_upload(request: web.Request) -> web.StreamResponse:
        if (err := _auth_compat(request)) is not None:
            return err
        sid, fname = request.match_info["session_id"], request.match_info["filename"]
        if any(p in ("", ".", "..") or "/" in p or "\\" in p for p in (sid, fname)):
            return web.json_response({"error": "Invalid upload path"}, status=400)
        uploads_root = (state_dir / "uploads").resolve()
        target = (uploads_root / sid / fname).resolve()
        if uploads_root not in target.parents or not target.is_file():
            return web.json_response({"error": "Upload not found"}, status=404)
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(target.suffix.lower())
        if not mime:
            return web.json_response({"error": "Unsupported upload type"}, status=403)
        return web.FileResponse(target, headers={"Content-Type": mime, "Cache-Control": "private, max-age=3600"})

    async def composer_route(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        action = request.match_info["action"]
        body = await optional_json_body(request)
        if action == "models":
            return web.json_response(await asyncio.to_thread(models_provider)) if models_provider else web.json_response({"active": "", "models": []})
        if action == "permissions":
            return web.json_response(execution_mode_getter()) if execution_mode_getter else web.json_response({"ok": False}, status=501)
        if action == "model" and model_selector:
            if not is_owner_actor(request):
                return web.json_response({"ok": False, "error": "Model selection requires owner access."}, status=403)
            return web.json_response(await asyncio.to_thread(model_selector, str(body.get("value") or "")))
        if action == "effort" and routing_updater:
            if not is_owner_actor(request):
                return web.json_response({"ok": False, "error": "Model routing requires owner access."}, status=403)
            return web.json_response(await asyncio.to_thread(routing_updater, {"reasoning_effort": body.get("value")}))
        if action == "permission" and execution_mode_setter:
            if not owner_local_only(request):
                return web.json_response({"ok": False, "error": "Execution mode change requires owner-local access."}, status=403)
            return web.json_response(execution_mode_setter(mode=str(body.get("value") or "")))
        if action == "suggest" and roundtable_runner:
            bg = str((((routing_provider() or {}).get("routing") or {}).get("background") or "")).strip() if routing_provider else ""
            prompt = "Suggest one short natural next message from the user, under 140 characters. Context: " + json.dumps(str(body.get("reply", ""))[-1600:])
            return web.json_response(await asyncio.to_thread(roundtable_runner, prompt=prompt, models=[bg or str(body.get("model") or "")], consensus=False))
        return web.json_response({"error": "Unknown control"}, status=404)

    def _deck_snapshot(mods_snap: dict[str, Any]) -> dict[str, Any]:
        mods_map = mods_snap.get("modules") or {}
        droid_obs = droid_embodiment.observe() if droid_embodiment is not None else {}
        sys_cur = (system_monitor_getter() or {}).get("current", {}) if system_monitor_getter is not None else {}
        v_st = dict(headless_voice.status()) if headless_voice is not None else {}
        v_dup = v_st.get("duplex") if isinstance(v_st.get("duplex"), Mapping) else {}
        counts = getattr(coordinator, "activity_counts", lambda: {})()
        working = bool(counts.get("running") or sys_cur.get("thinking"))
        sys_cur = {**sys_cur, "thinking": working}
        camera = bool(droid_obs.get("awake"))
        voice = bool(v_st.get("running"))
        vision = (mods_map.get("live_vision") or {}).get("running", False)
        pose = droid_obs.get("pose") or {}
        return {
            "preset": mods_snap.get("preset", "assistant"), "modules": mods_map,
            "stream_deck_enabled": bool((mods_map.get("stream_deck") or {}).get("enabled", True)),
            "estop_latched": governor_estop_active(governor),
            "camera_awake": camera, "camera_sleeping": not camera,
            "droid_awake": bool(working or voice or vision or droid_obs.get("camera") == "streaming"),
            "deck_wallpaper_visible": deck.wallpaper_visible(),
            "speaking": bool(v_dup.get("playing", False)),
            "voice_running": voice, "host_duplex_running": voice,
            "voice_muted": bool(v_st.get("muted", False)),
            "voice_error": str(v_dup.get("last_error") or ""),
            "live_vision_running": bool(vision),
            "pose": pose, "tracking": bool(pose.get("tracking")),
            "resources": sys_cur,
            "headlights": hl.status(enabled=bool((mods_map.get("headlights") or {}).get("enabled", False))),
        }

    async def deck_state_route(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        mods = await _snapshot_with_overlay(request) if modules_registry is not None else {}
        approvals = store.list_pending_approvals()
        return web.json_response({
            "ok": True, "session": _main_sid(), "ready": True,
            **await asyncio.to_thread(_deck_snapshot, mods),
            "approvals": {"pending_count": len(approvals), "items": approvals[:8]},
            "native_deck": deck.status(),
        })

    async def _dispatch(act: str, args: dict[str, Any], *, request: web.Request | None = None) -> tuple[int, dict[str, Any]]:
        cam_ok = (lambda: capture_enabled(request, "camera")) if request is not None else (lambda: policy_capture_enabled(state_dir, "camera"))
        mic_ok = (lambda: capture_enabled(request, "microphone")) if request is not None else (lambda: policy_capture_enabled(state_dir, "microphone"))
        return await dispatch_deck_action(
            act, args, droid_actor=droid_actor, droid_embodiment=droid_embodiment,
            headless_voice=headless_voice, headlights=hl, governor=governor,
            live_vision_controller=live_vision_controller, watch_along_controller=watch_along_controller,
            system_monitor_getter=system_monitor_getter,
            camera_allowed=cam_ok,
            mic_allowed=mic_ok,
        )

    async def _physical_key(act: str, args: dict[str, Any]) -> dict[str, Any]:
        if modules_registry is None or not modules_registry.is_enabled("stream_deck"):
            return {"ok": False, "error": "stream_deck_disabled"}
        if governor_estop_active(governor) and act not in ("estop.toggle", "system.status"):
            return {"ok": False, "error": "estop_active"}
        if act == "mode.cycle":
            _, changed = modules_registry.cycle_preset()
            return await _module_result(None, changed, action=act)
        return (await _dispatch(act, args))[1]

    deck = NativeDeck(
        state_dir,
        enabled=lambda: modules_registry is not None and modules_registry.is_enabled("stream_deck"),
        snapshot=lambda: _deck_snapshot(modules_registry.snapshot(_module_runtime_overlay())),
        dispatch=_physical_key,
    )
    app[NATIVE_DECK] = deck

    async def deck_action_route(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Deck actions require owner access."}, status=403)
        body = await optional_json_body(request)
        act = str(body.get("action") or "").strip().lower()
        if act in ("mode.cycle", "preset.cycle") and modules_registry is not None:
            _, changed = modules_registry.cycle_preset()
            return await _finish_module_update(request, changed, action="mode.cycle")
        if act == "preset.apply" and modules_registry is not None:
            try:
                _, changed = modules_registry.apply_preset(str((body.get("args") or {}).get("preset") or "assistant"))
            except ValueError as exc:
                return web.json_response({"ok": False, "error": str(exc)}, status=400)
            return await _finish_module_update(request, changed, action="preset.apply")
        status_code, payload = await _dispatch(act, body.get("args") or {}, request=request)
        return web.json_response(payload, status=status_code)

    async def deck_wallpapers_route(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        if request.method == "GET":
            return web.json_response(await asyncio.to_thread(list_wallpapers, state_dir, deck.controller))
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Wallpaper changes require owner access."}, status=403)
        if request.path.endswith("/delete"):
            body = await optional_json_body(request)
            return web.json_response(await asyncio.to_thread(delete_wallpaper, state_dir, str(body.get("name") or ""), deck.controller))
        return web.json_response(await asyncio.to_thread(upload_wallpaper, state_dir, await optional_json_body(request), deck.controller))

    async def deck_wallpaper_file_route(request: web.Request) -> web.StreamResponse:
        if (err := _auth_compat(request)) is not None:
            return err
        wfile = await asyncio.to_thread(resolve_wallpaper_file, state_dir, request.match_info["name"])
        if wfile is None:
            return web.json_response({"error": "Wallpaper not found"}, status=404)
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}.get(wfile.suffix.lower(), "application/octet-stream")
        return web.FileResponse(wfile, headers={"Content-Type": mime, "Cache-Control": "no-store"})

    async def shell_status_route(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        return web.json_response({"ok": True, "gateway_up": True, "paused": False, "pending": pending_deep_link["destination"]})

    async def shell_pending_route(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        dest, pending_deep_link["destination"] = pending_deep_link["destination"], None
        return web.json_response({"destination": dest})

    async def shell_action_route(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        name = str((await optional_json_body(request)).get("name") or "").strip()
        if name == "droid.wake" and droid_embodiment is not None:
            return web.json_response({"result": await asyncio.to_thread(droid_embodiment.wake, reason="shell_action")})
        if name in ("droid.sleep", "droid.park") and droid_embodiment is not None:
            return web.json_response({"result": await asyncio.to_thread(droid_embodiment.sleep, reason="shell_action")})
        return web.json_response({"ok": True, "result": {"action": name, "handled": False}})

    async def shell_open_route(request: web.Request) -> web.Response:
        if (err := _auth_compat(request)) is not None:
            return err
        pending_deep_link["destination"] = {"link": str((await optional_json_body(request)).get("link") or "")}
        return web.json_response({"destination": pending_deep_link["destination"]})

    async def avatars_compat_route(request: web.Request) -> web.StreamResponse:
        if (err := _auth_compat(request)) is not None:
            return err
        rel = request.match_info.get("tail", "")
        if avatar_store is not None and rel:
            sha = rel.split("/")[0]
            hit = avatar_store.get_asset_file(sha)
            if hit is not None:
                return web.FileResponse(hit[0], headers={"Content-Type": hit[1]})
        if character_asset and rel and is_owner_actor(request):
            hit = await asyncio.to_thread(character_asset, rel)
            if hit:
                return web.FileResponse(hit[0], headers={"Content-Type": hit[1], "Cache-Control": "private, no-store",
                                                         "X-Content-Type-Options": "nosniff"})
        return web.json_response({"error": "No such file"}, status=404)

    for p in ("/v1/deck", "/deck"):
        app.router.add_get(f"{p}/state", deck_state_route); app.router.add_post(f"{p}/action", deck_action_route)
        app.router.add_get(f"{p}/settings", deck_state_route); app.router.add_post(f"{p}/settings", deck_action_route)
        app.router.add_get(f"{p}/wallpapers", deck_wallpapers_route); app.router.add_post(f"{p}/wallpapers", deck_wallpapers_route)
        app.router.add_post(f"{p}/wallpapers/delete", deck_wallpapers_route); app.router.add_get(f"{p}/wallpaper-file/{{name}}", deck_wallpaper_file_route)
    for p in ("/v1/shell", "/shell"):
        app.router.add_get(f"{p}/status", shell_status_route); app.router.add_get(f"{p}/pending", shell_pending_route)
        app.router.add_post(f"{p}/action", shell_action_route); app.router.add_post(f"{p}/open", shell_open_route)
    for m, path, fn in (
        ("GET", "/ui/config", ui_config), ("GET", "/api/modules", api_modules), ("POST", "/api/modules", api_modules),
        ("GET", "/events", compat_events), ("GET", "/agent/events", compat_events), ("GET", "/agent/history", agent_history),
        ("POST", "/agent/text", agent_post_message), ("POST", "/agent/message", agent_post_message),
        ("POST", "/agent/steer", agent_steer), ("POST", "/agent/interrupt", agent_interrupt), ("POST", "/agent/new", agent_new),
        ("POST", "/agent/face", agent_face), ("POST", "/agent/audio", agent_transcribe), ("POST", "/agent/transcribe", agent_transcribe),
        ("GET", "/agent/media/{session_id}/{filename}", agent_media), ("GET", "/agent/upload/{session_id}/{filename}", agent_upload),
        ("GET", "/composer/{action}", composer_route), ("POST", "/composer/{action}", composer_route), ("GET", "/avatars/{tail:.*}", avatars_compat_route),
    ):
        app.router.add_route(m, path, fn)


__all__ = ["register_nexus_compat_routes"]
