"""Modular aiohttp route registrations for Office state/presets, Characters, Specialist Agents, and Avatars."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import time
from pathlib import Path
from typing import Any, Callable

from aiohttp import web
try:
    from jaeger_avatar import AvatarError, build_viseme_timeline
except ImportError:  # Optional add-on absent in Portable Core installs

    class AvatarError(RuntimeError):  # type: ignore[no-redef]
        def __init__(self, message: str = "avatar subsystem unavailable", status: int = 501) -> None:
            super().__init__(message)
            self.status = status
            self.payload = {"error": message}

    def build_viseme_timeline(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:  # type: ignore[misc]
        return []

from .routes_helpers import is_owner_actor, strict_json_object

logger = logging.getLogger(__name__)


def _register_avatar_asset_routes(app: web.Application, *, avatar_store: Any) -> None:
    async def list_avatar_assets(_request: web.Request) -> web.Response:
        if avatar_store is None:
            return web.json_response({"ok": True, "assets": []})
        return web.json_response({"ok": True, "assets": avatar_store.list_assets()})

    async def upload_avatar_asset(request: web.Request) -> web.Response:
        if avatar_store is None:
            return web.json_response({"ok": False, "error": "avatar store unavailable"}, status=501)
        body = await request.json()
        b64 = str(body.get("data_base64") or "")
        name = str(body.get("name") or "avatar.vrm")
        if "," in b64 and b64.startswith("data:"):
            b64 = b64.split(",", 1)[1]
        try:
            rec = avatar_store.add_asset(base64.b64decode(b64, validate=True), name)
            return web.json_response({"ok": True, "asset": rec}, status=201)
        except AvatarError as exc:
            return web.json_response({"ok": False, **exc.payload}, status=exc.status)
        except (ValueError, TypeError, binascii.Error, OSError) as exc:
            logger.debug("Avatar asset upload rejected: %s", exc)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def serve_avatar_asset(request: web.Request) -> web.StreamResponse:
        if avatar_store is None:
            return web.json_response({"ok": False, "error": "avatar store unavailable"}, status=501)
        hit = avatar_store.get_asset_file(request.match_info["sha"])
        if hit is None:
            return web.json_response({"ok": False, "error": "asset not found"}, status=404)
        path, mime = hit
        return web.FileResponse(path, headers={"Content-Type": mime})

    app.router.add_get("/v1/avatars/assets", list_avatar_assets)
    app.router.add_post("/v1/avatars/assets", upload_avatar_asset)
    app.router.add_get("/v1/avatars/assets/{sha}/file", serve_avatar_asset)


def _register_office_preset_and_state_routes(
    app: web.Application,
    *,
    store: Any,
    office_provider: Callable[[], dict[str, Any]] | None,
    office_asset_resolver: Callable[[str], Path] | None,
    business_store_provider: Callable[[], Any],
    governor: Any,
    initiative_engine: Any,
) -> None:
    async def get_office_presets(_request: web.Request) -> web.Response:
        return web.json_response({"ok": True, **await asyncio.to_thread(store.office_presets)})

    async def get_office_asset(request: web.Request) -> web.StreamResponse:
        document = await asyncio.to_thread(store.office_preset, request.match_info["preset_id"])
        filename = (document or {}).get("assets", {}).get(request.match_info["asset_id"])
        if not filename or office_asset_resolver is None:
            return web.json_response({"ok": False, "error": "Office asset not found"}, status=404)
        try:
            path = await asyncio.to_thread(office_asset_resolver, filename)
        except (OSError, ValueError, RecursionError):
            return web.json_response({"ok": False, "error": "Office asset unavailable or invalid"}, status=404)
        mime = "image/png" if path.suffix.lower() == ".png" else "model/gltf-binary"
        return web.FileResponse(path, headers={"Content-Type": mime, "X-Content-Type-Options": "nosniff"})

    async def write_office_preset(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Office preset edits require the owner"}, status=403)
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "application/json body required"}, status=400)
        raw = bytearray()
        async for chunk in request.content.iter_chunked(8192):
            raw.extend(chunk)
            if len(raw) > 131072:
                return web.json_response({"ok": False, "error": "Office preset exceeds 128 KiB"}, status=413)
        try:
            body = json.loads(raw)
            if request.method == "POST":
                if request.path.endswith("/undo-activation"):
                    if body != {}:
                        raise ValueError("Undo activation expects an empty object")
                    restored = await asyncio.to_thread(store.undo_office_activation)
                    if restored is None:
                        return web.json_response({"ok": False, "error": "No activation to undo"}, status=409)
                    return web.json_response({"ok": True, **restored})
                if not isinstance(body, dict) or body.keys() != {"id"}:
                    raise ValueError("Expected an id, or null to use the built-in Office")
                if not await asyncio.to_thread(store.select_office_preset, body["id"]):
                    return web.json_response({"ok": False, "error": "Office preset not found"}, status=404)
                return web.json_response({"ok": True, "active_id": body["id"]})
            from .office_presets import parse_preset

            preset = parse_preset(body)
            for filename in set(preset["assets"].values()):
                if office_asset_resolver is None:
                    raise ValueError("Office asset authoring unavailable")
                await asyncio.to_thread(office_asset_resolver, filename)
            preset = await asyncio.to_thread(store.save_office_preset, request.match_info["preset_id"], preset)
            return web.json_response({"ok": True, "preset": preset})
        except OSError:
            return web.json_response({"ok": False, "error": "Office asset not found in workspace/office-assets"}, status=400)
        except (ValueError, RecursionError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def get_office_state(_request: web.Request) -> web.Response:
        preset_id = await asyncio.to_thread(store.active_office_preset_id)
        if office_provider is not None:
            return web.json_response({"ok": True, **await asyncio.to_thread(office_provider), "activePresetId": preset_id})

        def budgets() -> dict[str, Any]:
            business_store = business_store_provider()
            return business_store.budget_summary() if business_store is not None else {}

        return web.json_response({
            "ok": True,
            "agents": [],
            "activityFeed": [],
            "activePresetId": preset_id,
            "budgets": await asyncio.to_thread(budgets),
            "pendingApprovals": len(store.list_pending_approvals()),
            "activeSubagents": 0,
            "estopActive": bool(governor.snapshot().get("estop_active")) if governor is not None else False,
            "autonomyEnabled": bool(initiative_engine.status().get("config", {}).get("enabled", True)) if initiative_engine is not None else False,
            "minecraftConnected": False,
            "droidAwake": False,
            "updatedAt": time.time(),
        })

    app.router.add_get("/v1/office/state", get_office_state)
    app.router.add_get("/v1/office/presets", get_office_presets)
    app.router.add_get("/v1/office/presets/{preset_id}/assets/{asset_id}", get_office_asset)
    app.router.add_put("/v1/office/presets/{preset_id}", write_office_preset)
    app.router.add_post("/v1/office/presets/activate", write_office_preset)
    app.router.add_post("/v1/office/presets/undo-activation", write_office_preset)


def register_office_avatar_routes(
    app: web.Application,
    *,
    store: Any,
    avatar_store: Any = None,
    avatar_packs_provider: Callable[[], dict[str, Any]] | None = None,
    avatar_performer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    characters_getter: Callable[[], dict[str, Any]] | None = None,
    character_upserter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    character_deleter: Callable[[str], dict[str, Any]] | None = None,
    character_importer: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    character_exporter: Callable[[str], dict[str, Any]] | None = None,
    character_activator: Callable[[str | None], dict[str, Any]] | None = None,
    character_promoter: Callable[[str], dict[str, Any]] | None = None,
    character_vrm_attacher: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    character_portrait_attacher: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    specialist_agents_getter: Callable[[], dict[str, Any]] | None = None,
    office_agent_upserter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    office_agent_deleter: Callable[[str], dict[str, Any]] | None = None,
    office_provider: Callable[[], dict[str, Any]] | None = None,
    office_asset_resolver: Callable[[str], Path] | None = None,
    business_store_provider: Callable[[], Any],
    governor: Any = None,
    initiative_engine: Any = None,
) -> None:
    """Register `/v1/office*`, `/v1/characters*`, `/v1/agents*`, `/v1/avatars*`, and `/v1/avatar/*` routes."""

    async def get_avatar_packs(_request: web.Request) -> web.Response:
        if avatar_packs_provider is None:
            return web.json_response({"ok": True, "packs": [], "count": 0})
        return web.json_response(await asyncio.to_thread(avatar_packs_provider))

    async def get_characters(_request: web.Request) -> web.Response:
        if characters_getter is None:
            return web.json_response({"ok": False, "error": "characters unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(characters_getter))

    async def post_character(request: web.Request) -> web.Response:
        if character_upserter is None:
            return web.json_response({"ok": False, "error": "character creation unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            return web.json_response(await asyncio.to_thread(character_upserter, body))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def delete_character(request: web.Request) -> web.Response:
        if character_deleter is None:
            return web.json_response({"ok": False, "error": "character deletion unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(character_deleter, request.match_info["character_id"]))

    async def post_character_import(request: web.Request) -> web.Response:
        if character_importer is None:
            return web.json_response({"ok": False, "error": "character import unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            return web.json_response(await asyncio.to_thread(character_importer, body))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def get_character_export(request: web.Request) -> web.Response:
        if character_exporter is None:
            return web.json_response({"ok": False, "error": "character export unavailable"}, status=501)
        try:
            return web.json_response(await asyncio.to_thread(character_exporter, request.match_info["character_id"]))
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)

    async def post_character_activate(request: web.Request) -> web.Response:
        if character_activator is None:
            return web.json_response({"ok": False, "error": "character activation unavailable"}, status=501)
        try:
            return web.json_response(await asyncio.to_thread(character_activator, request.match_info["character_id"]))
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)

    async def post_character_promote_pack(request: web.Request) -> web.Response:
        if character_promoter is None:
            return web.json_response({"ok": False, "error": "character pack promotion unavailable"}, status=501)
        try:
            return web.json_response(await asyncio.to_thread(character_promoter, request.match_info["character_id"]))
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def post_avatar_perform(request: web.Request) -> web.Response:
        if avatar_performer is None:
            return web.json_response({"ok": False, "error": "avatar perform unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        res = await asyncio.to_thread(avatar_performer, body)
        status = int(res.pop("status_code", 200)) if isinstance(res, dict) else 200
        return web.json_response(res, status=status)

    async def get_specialist_agents(_request: web.Request) -> web.Response:
        if specialist_agents_getter is None:
            return web.json_response({"ok": False, "error": "specialist agents unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(specialist_agents_getter))

    async def post_office_agent(request: web.Request) -> web.Response:
        if office_agent_upserter is None:
            return web.json_response({"ok": False, "error": "team editing unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            return web.json_response(await asyncio.to_thread(office_agent_upserter, body))
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def delete_office_agent(request: web.Request) -> web.Response:
        if office_agent_deleter is None:
            return web.json_response({"ok": False, "error": "team deletion unavailable"}, status=501)
        return web.json_response(await asyncio.to_thread(office_agent_deleter, request.match_info["role_id"]))

    async def post_character_vrm(request: web.Request) -> web.Response:
        if character_vrm_attacher is None:
            return web.json_response({"ok": False, "error": "VRM attachment unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            return web.json_response(await asyncio.to_thread(character_vrm_attacher, request.match_info["character_id"], body))
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def post_character_portrait(request: web.Request) -> web.Response:
        if character_portrait_attacher is None:
            return web.json_response({"ok": False, "error": "Portrait attachment unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            return web.json_response(await asyncio.to_thread(character_portrait_attacher, request.match_info["character_id"], body))
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def get_avatar(request: web.Request) -> web.Response:
        if avatar_store is None:
            return web.json_response({"ok": False, "error": "avatar store unavailable"}, status=501)
        try:
            return web.json_response({"ok": True, **avatar_store.get_agent_avatar(request.match_info["agent_id"])})
        except AvatarError as exc:
            return web.json_response({"ok": False, **exc.payload}, status=exc.status)

    async def put_avatar(request: web.Request) -> web.Response:
        if avatar_store is None:
            return web.json_response({"ok": False, "error": "avatar store unavailable"}, status=501)
        body = await request.json()
        try:
            data = avatar_store.set_agent_avatar(
                request.match_info["agent_id"],
                asset_sha=body.get("asset_sha"),
                mode=str(body.get("mode") or "2d_character"),
                display_name=str(body.get("display_name") or request.match_info["agent_id"].capitalize()),
                accent_color=str(body.get("accent_color") or "#5B8DEF"),
                preset=str(body.get("preset") or "studio_cel"),
            )
            return web.json_response({"ok": True, **data})
        except AvatarError as exc:
            return web.json_response({"ok": False, **exc.payload}, status=exc.status)

    async def put_avatar_live(request: web.Request) -> web.Response:
        if avatar_store is None:
            return web.json_response({"ok": False, "error": "avatar store unavailable"}, status=501)
        body = await request.json()
        try:
            live = avatar_store.set_live_state(
                request.match_info["agent_id"],
                emotion=body.get("emotion"), intensity=body.get("intensity"),
                state=body.get("state"), amplitude=body.get("amplitude"),
            )
            return web.json_response({"ok": True, "live": live})
        except AvatarError as exc:
            return web.json_response({"ok": False, **exc.payload}, status=exc.status)

    async def get_avatar_visemes(request: web.Request) -> web.Response:
        text = str(request.query.get("text") or "Hello, Jaeger is online.")
        return web.json_response({"ok": True, **build_viseme_timeline(text)})

    _register_avatar_asset_routes(app, avatar_store=avatar_store)
    app.router.add_get("/v1/avatars/packs", get_avatar_packs)
    app.router.add_post("/v1/avatar/perform", post_avatar_perform)
    app.router.add_get("/v1/avatars/{agent_id}", get_avatar)
    app.router.add_put("/v1/avatars/{agent_id}", put_avatar)
    app.router.add_put("/v1/avatars/{agent_id}/live", put_avatar_live)
    app.router.add_get("/v1/avatars/{agent_id}/visemes", get_avatar_visemes)
    app.router.add_get("/v1/characters", get_characters)
    app.router.add_post("/v1/characters", post_character)
    app.router.add_post("/v1/characters/import", post_character_import)
    app.router.add_delete("/v1/characters/{character_id}", delete_character)
    app.router.add_get("/v1/characters/{character_id}/export", get_character_export)
    app.router.add_post("/v1/characters/{character_id}/activate", post_character_activate)
    app.router.add_post("/v1/characters/{character_id}/promote-pack", post_character_promote_pack)
    app.router.add_post("/v1/characters/{character_id}/vrm", post_character_vrm)
    app.router.add_post("/v1/characters/{character_id}/portrait", post_character_portrait)
    app.router.add_get("/v1/agents", get_specialist_agents)
    app.router.add_post("/v1/agents", post_office_agent)
    app.router.add_delete("/v1/agents/{role_id}", delete_office_agent)
    _register_office_preset_and_state_routes(
        app,
        store=store,
        office_provider=office_provider,
        office_asset_resolver=office_asset_resolver,
        business_store_provider=business_store_provider,
        governor=governor,
        initiative_engine=initiative_engine,
    )


__all__ = ["register_office_avatar_routes"]
