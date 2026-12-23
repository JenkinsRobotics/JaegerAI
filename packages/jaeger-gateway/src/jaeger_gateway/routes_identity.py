"""Modular aiohttp route registrations for user/AI identity, owner profile, timeline, routines, and calibration."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from typing import Any

from aiohttp import web
from jaeger_cognition import CharacterOverlay
from jaeger_cognition.identity import START_TRAITS, IdentityChanged

from .routes_helpers import optional_json_body, owner_local_only, strict_json_object


def register_identity_routes(
    app: web.Application,
    *,
    identity_store: Any = None,
    owner_forecast_provider: Callable[[], dict[str, Any]] | None = None,
    calibration_controller: Mapping[str, Callable[..., Any]] | None = None,
) -> None:
    """Register `/v1/identity*` routes cleanly on the Gateway app."""

    async def get_identity(_request: web.Request) -> web.Response:
        if identity_store is None:
            return web.json_response({"ok": False, "error": "identity store unavailable"}, status=501)
        return web.json_response({
            "ok": True,
            "identity": identity_store.get().to_dict(),
            "compiled_prompt": identity_store.compile_system_prompt(),
        })

    async def put_identity(request: web.Request) -> web.Response:
        if identity_store is None:
            return web.json_response({"ok": False, "error": "identity store unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            prof = identity_store.update(**body)
        except (TypeError, ValueError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({
            "ok": True,
            "identity": prof.to_dict(),
            "compiled_prompt": identity_store.compile_system_prompt(),
        })

    async def reset_identity(_request: web.Request) -> web.Response:
        if identity_store is None:
            return web.json_response({"ok": False, "error": "identity store unavailable"}, status=501)
        prof = await asyncio.to_thread(identity_store.reset_persona)
        return web.json_response({
            "ok": True,
            "identity": prof.to_dict(),
            "compiled_prompt": identity_store.compile_system_prompt(),
        })

    async def identity_start(request: web.Request) -> web.Response:
        headers = {"Cache-Control": "no-store"}
        origin = request.headers.get("Origin")
        if not owner_local_only(request) or (origin and origin != f"{request.scheme}://{request.host}"):
            return web.json_response({"error": "Local owner access required."}, status=403, headers=headers)
        if identity_store is None or not hasattr(identity_store, "set_start"):
            return web.json_response({"error": "Identity settings unavailable."}, status=501, headers=headers)
        try:
            if request.method == "PUT":
                body = await strict_json_object(request)
                if isinstance(body, web.Response):
                    return body
                if not {"mode", "updated_at"} <= set(body) <= {"mode", "updated_at", "traits"}:
                    raise ValueError("Expected a starting style and profile timestamp.")
                profile = await asyncio.to_thread(identity_store.set_start, **body)
            else:
                profile = await asyncio.to_thread(identity_store.get)
        except IdentityChanged as exc:
            return web.json_response({"error": str(exc)}, status=409, headers=headers)
        except (TypeError, ValueError) as exc:
            return web.json_response({"error": str(exc)}, status=400, headers=headers)
        except OSError:
            return web.json_response({"error": "Identity file unavailable."}, status=503, headers=headers)
        return web.json_response({
            "mode": profile.start_mode, "traits": profile.start_traits, "choices": START_TRAITS,
            "updated_at": profile.updated_at, "character_active": bool(profile.active_character_id),
        }, headers=headers)

    async def owner_profile(request: web.Request) -> web.Response:
        headers = {"Cache-Control": "no-store"}
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Owner profile requires local owner access."}, status=403, headers=headers)
        owner_model = getattr(identity_store, "owner_model", None)
        if owner_model is None:
            return web.json_response({"ok": False, "error": "Owner profile unavailable."}, status=501, headers=headers)
        try:
            if request.method == "PUT":
                body = await strict_json_object(request)
                if isinstance(body, web.Response):
                    return body
                if set(body) == {"learning"}:
                    await asyncio.to_thread(owner_model.set_learning, body["learning"])
                elif {"key", "category", "value"} <= set(body) <= {"key", "category", "value", "use_in_chat"}:
                    await asyncio.to_thread(owner_model.set_entry, **body)
                else:
                    raise ValueError("Send a learning setting or profile entry fields.")
            elif request.method == "DELETE":
                key = request.query.get("key")
                clear = request.query.get("all") == "true"
                if bool(key) == clear:
                    raise ValueError("Specify exactly one profile key or all=true.")
                await asyncio.to_thread(owner_model.forget, key if not clear else None)
            profile = await asyncio.to_thread(owner_model.snapshot)
            forecast = await asyncio.to_thread(owner_forecast_provider) if owner_forecast_provider else None
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400, headers=headers)
        return web.json_response({"ok": True, "profile": profile, "forecast": forecast}, headers=headers)

    async def owner_timeline_endpoint(request: web.Request) -> web.Response:
        headers = {"Cache-Control": "no-store"}
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Owner timeline requires local owner access."}, status=403, headers=headers)
        rl = getattr(identity_store, "routine_learning", None)
        if rl is None:
            return web.json_response({"ok": False, "error": "Routine learning store unavailable."}, status=501, headers=headers)
        try:
            hours = float(request.query.get("hours", "24"))
            date_str = request.query.get("date") or None
            data = await asyncio.to_thread(rl.query_timeline, hours=hours, date_str=date_str)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400, headers=headers)
        return web.json_response(data, headers=headers)

    async def owner_routines_endpoint(request: web.Request) -> web.Response:
        headers = {"Cache-Control": "no-store"}
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Owner routines require local owner access."}, status=403, headers=headers)
        rl = getattr(identity_store, "routine_learning", None)
        if rl is None:
            return web.json_response({"ok": False, "error": "Routine learning store unavailable."}, status=501, headers=headers)
        if request.method == "POST":
            body = await strict_json_object(request)
            if isinstance(body, web.Response):
                return body
            days = int(body.get("days", 14))
            sync_owner = bool(body.get("sync_owner_model", True))
            return web.json_response(await asyncio.to_thread(rl.synthesize_routines, days=days, sync_owner_model=sync_owner), headers=headers)
        include_sup = request.query.get("include_superseded", "").lower() in {"1", "true", "yes"}
        routines = await asyncio.to_thread(rl.list_routines, include_superseded=include_sup)
        return web.json_response({"ok": True, "routines": routines, "count": len(routines)}, headers=headers)

    async def owner_location_telemetry(request: web.Request) -> web.Response:
        headers = {"Cache-Control": "no-store"}
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Location telemetry requires owner authorization."}, status=403, headers=headers)
        rl = getattr(identity_store, "routine_learning", None)
        if rl is None:
            return web.json_response({"ok": False, "error": "Routine learning store unavailable."}, status=501, headers=headers)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            return web.json_response(await asyncio.to_thread(rl.ingest_location_event, body), headers=headers)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400, headers=headers)

    async def post_identity_character(request: web.Request) -> web.Response:
        if identity_store is None:
            return web.json_response({"ok": False, "error": "identity store unavailable"}, status=501)
        body = await request.json()
        if "activate_only" in body:
            try:
                prof = identity_store.set_active_character(body.get("character_id"))
                return web.json_response({"ok": True, "identity": prof.to_dict()})
            except KeyError as exc:
                return web.json_response({"ok": False, "error": str(exc)}, status=404)
        cid = str(body.get("character_id") or "").strip()
        if not cid:
            return web.json_response({"ok": False, "error": "character_id is required"}, status=400)
        overlay = CharacterOverlay(
            character_id=cid,
            name=str(body.get("name") or cid.capitalize()),
            style=str(body.get("style") or "Expressive companion"),
            voice_id=str(body.get("voice_id") or ""),
            avatar_preset=str(body.get("avatar_preset") or "studio_cel"),
            notes=str(body.get("notes") or ""),
        )
        prof = identity_store.upsert_character(overlay, activate=bool(body.get("activate", True)))
        return web.json_response({"ok": True, "identity": prof.to_dict()}, status=201)

    async def get_identity_calibration(_request: web.Request) -> web.Response:
        if calibration_controller is None:
            return web.json_response({"ok": False, "error": "calibration unavailable"}, status=501)
        return web.json_response(dict(calibration_controller["get"]()))

    async def post_identity_calibration(request: web.Request) -> web.Response:
        if calibration_controller is None:
            return web.json_response({"ok": False, "error": "calibration unavailable"}, status=501)
        body = await optional_json_body(request)
        return web.json_response(dict(await asyncio.to_thread(calibration_controller["save"], body)))

    app.router.add_get("/v1/identity", get_identity)
    app.router.add_put("/v1/identity", put_identity)
    app.router.add_post("/v1/identity/reset", reset_identity)
    app.router.add_get("/v1/identity/start", identity_start)
    app.router.add_put("/v1/identity/start", identity_start)
    app.router.add_get("/v1/identity/owner-profile", owner_profile)
    app.router.add_put("/v1/identity/owner-profile", owner_profile)
    app.router.add_delete("/v1/identity/owner-profile", owner_profile)
    app.router.add_get("/v1/identity/timeline", owner_timeline_endpoint)
    app.router.add_get("/v1/identity/routines", owner_routines_endpoint)
    app.router.add_post("/v1/identity/routines/synthesize", owner_routines_endpoint)
    app.router.add_post("/v1/identity/telemetry/location", owner_location_telemetry)
    app.router.add_post("/v1/identity/character", post_identity_character)
    app.router.add_get("/v1/identity/calibration", get_identity_calibration)
    app.router.add_post("/v1/identity/calibration", post_identity_calibration)


__all__ = ["register_identity_routes"]
