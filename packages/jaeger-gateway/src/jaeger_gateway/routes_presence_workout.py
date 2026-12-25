"""Authenticated owner-scoped HTTP routes for Project Presence workouts (/v1/presence/workouts)."""

from __future__ import annotations

import asyncio
from typing import Any

from aiohttp import web

from .routes_helpers import ACTOR_KEY, has_owner_access, is_owner_actor, strict_json_object
from .routes_perception_controls import capture_enabled
from .runtime_modules.workout_session import (
    WorkoutConflictError,
    WorkoutNotFoundError,
    WorkoutSessionService,
)
from .store import GatewayStore

WORKOUT_SERVICE_KEY: web.AppKey[WorkoutSessionService] = web.AppKey(
    "workout_session_service", WorkoutSessionService
)


def _caller_owner_id(request: web.Request) -> str:
    actor = str(request.get(ACTOR_KEY) or "").strip()
    if actor == "owner:loopback" or actor.startswith("owner:phone:"):
        return "owner"
    return actor or "anonymous"


def _caller_profile(request: web.Request, body: dict[str, Any] | None = None) -> str:
    hdr = (request.headers.get("X-Jaeger-Profile") or "").strip()
    if hdr:
        return hdr
    q = (request.query.get("profile") or "").strip()
    if q:
        return q
    if body and body.get("profile"):
        return str(body["profile"]).strip()
    return "default"


def register_presence_workout_routes(
    app: web.Application,
    store: GatewayStore,
    *,
    service: WorkoutSessionService | None = None,
) -> WorkoutSessionService:
    """Mount `/v1/presence/workouts*` onto the Gateway app using the shared GatewayStore."""
    svc = service or WorkoutSessionService(store)
    app[WORKOUT_SERVICE_KEY] = svc

    async def list_workouts(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        owner_id = _caller_owner_id(request)
        profile = _caller_profile(request)
        title = (request.query.get("title") or "").strip()
        if title:
            try:
                found = await asyncio.to_thread(svc.find_by_title, title, owner_id=owner_id, profile=profile)
            except PermissionError as exc:
                return web.json_response({"ok": False, "error": str(exc)}, status=403)
            except ValueError as exc:
                return web.json_response({"ok": False, "error": str(exc)}, status=400)
            if found is None:
                return web.json_response({"ok": False, "error": f"Workout {title!r} not found"}, status=404)
            return web.json_response({"ok": True, "workout": found, "workouts": [found], "count": 1})

        session_id = (request.query.get("session_id") or "").strip() or None
        include_terminal = (request.query.get("include_terminal") or "1").strip().lower() not in ("0", "false", "no")
        try:
            limit = int((request.query.get("limit") or "50").strip())
            items = await asyncio.to_thread(
                svc.list_workouts,
                owner_id=owner_id,
                profile=profile,
                session_id=session_id,
                include_terminal=include_terminal,
                limit=limit,
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "workouts": items, "count": len(items)})

    async def recall_preferences(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        owner_id = _caller_owner_id(request)
        profile = _caller_profile(request)
        try:
            data = await asyncio.to_thread(svc.recall_approved_preferences, owner_id=owner_id, profile=profile)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, **data})

    async def create_workout(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        owner_id = _caller_owner_id(request)
        profile = _caller_profile(request, body)
        camera_requested = body.get("camera_enabled", False)
        if camera_requested is True and not capture_enabled(request, "camera"):
            return web.json_response({"ok": False, "error": "camera_disabled"}, status=403)
        session_id = str(body.get("session_id") or store.main_chat_session()["session_id"]).strip()
        try:
            workout = await asyncio.to_thread(
                svc.create_workout,
                owner_id=owner_id,
                profile=profile,
                session_id=session_id,
                title=body.get("title"),
                duration_s=body.get("duration_s"),
                next_rest_s=body.get("next_rest_s", 60.0),
                cue_mode=body.get("cue_mode", "normal"),
                camera_enabled=camera_requested,
                save_memory_authorized=body.get("save_memory_authorized", False),
                external_playback=body.get("external_playback"),
                surface=str(body.get("surface") or "gateway").strip(),
                workout_id=body.get("workout_id"),
            )
        except WorkoutConflictError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "workout": workout}, status=201)

    async def get_workout(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        owner_id = _caller_owner_id(request)
        profile = _caller_profile(request)
        wid = request.match_info["workout_id"]
        try:
            workout = await asyncio.to_thread(svc.get_workout, wid, owner_id=owner_id, profile=profile)
        except PermissionError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=403)
        except WorkoutNotFoundError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "workout": workout})

    async def patch_workout(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        owner_id = _caller_owner_id(request)
        profile = _caller_profile(request, body)
        wid = request.match_info["workout_id"]
        if body.get("camera_enabled") is True and not capture_enabled(request, "camera"):
            return web.json_response({"ok": False, "error": "camera_disabled"}, status=403)
        try:
            workout = await asyncio.to_thread(
                svc.update_workout,
                wid,
                owner_id=owner_id,
                profile=profile,
                expected_revision=body.get("expected_revision"),
                next_rest_s=body.get("next_rest_s"),
                cue_mode=body.get("cue_mode"),
                save_memory_authorized=body.get("save_memory_authorized"),
                camera_enabled=body.get("camera_enabled"),
                external_playback=body.get("external_playback"),
                surface=str(body.get("surface") or "gateway").strip(),
            )
        except PermissionError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=403)
        except WorkoutNotFoundError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except WorkoutConflictError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "workout": workout})

    async def transition_workout(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        owner_id = _caller_owner_id(request)
        profile = _caller_profile(request, body)
        wid = request.match_info["workout_id"]
        try:
            res = await asyncio.to_thread(
                svc.transition,
                wid,
                owner_id=owner_id,
                profile=profile,
                action=body.get("action"),
                action_id=body.get("action_id"),
                expected_revision=body.get("expected_revision"),
                emitter_id=body.get("emitter_id"),
                surface=str(body.get("surface") or "gateway").strip(),
                approved_preferences=body.get("approved_preferences"),
            )
        except PermissionError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=403)
        except WorkoutNotFoundError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except WorkoutConflictError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(res)

    async def manage_emitter(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required"}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        owner_id = _caller_owner_id(request)
        profile = _caller_profile(request, body)
        wid = request.match_info["workout_id"]
        try:
            res = await asyncio.to_thread(
                svc.acquire_emitter,
                wid,
                owner_id=owner_id,
                profile=profile,
                emitter_id=body.get("emitter_id"),
                surface=str(body.get("surface") or "gateway").strip(),
                since_revision=body.get("since_revision"),
                release=bool(body.get("release", False)),
            )
        except PermissionError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=403)
        except WorkoutNotFoundError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except WorkoutConflictError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(res)

    async def _recover_workouts_on_startup(_app: web.Application) -> None:
        await asyncio.to_thread(svc.recover_on_restart)

    app.on_startup.append(_recover_workouts_on_startup)
    app.router.add_get("/v1/presence/workouts/preferences", recall_preferences)
    app.router.add_get("/v1/presence/workouts", list_workouts)
    app.router.add_post("/v1/presence/workouts", create_workout)
    app.router.add_get("/v1/presence/workouts/{workout_id}", get_workout)
    app.router.add_patch("/v1/presence/workouts/{workout_id}", patch_workout)
    app.router.add_post("/v1/presence/workouts/{workout_id}/transition", transition_workout)
    app.router.add_post("/v1/presence/workouts/{workout_id}/emitter", manage_emitter)
    return svc


__all__ = ["WORKOUT_SERVICE_KEY", "register_presence_workout_routes"]
