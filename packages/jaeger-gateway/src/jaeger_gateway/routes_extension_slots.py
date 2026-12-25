"""Authenticated HTTP routes for inspecting and hot-swapping extension slots."""

from __future__ import annotations

import asyncio

from aiohttp import web

from .extension_slots import ExtensionSlotRegistry
from .routes_helpers import is_owner_actor, owner_local_only

SLOT_REGISTRY_KEY: web.AppKey[ExtensionSlotRegistry] = web.AppKey(
    "extension_slot_registry", ExtensionSlotRegistry
)


def register_extension_slot_routes(
    app: web.Application,
    slot_registry: ExtensionSlotRegistry,
) -> None:
    """Attach ``slot_registry`` to ``app`` and mount ``/v1/plugins/slots*`` routes."""
    app[SLOT_REGISTRY_KEY] = slot_registry

    async def list_slots_route(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response(
                {"ok": False, "error": "Listing extension slots requires owner access."},
                status=403,
            )
        slot_type = (request.query.get("slot_type") or "").strip() or None
        try:
            summary = await asyncio.to_thread(slot_registry.list_slots, slot_type)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, **summary}, headers={"Cache-Control": "no-store"})

    async def select_slot_route(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response(
                {"ok": False, "error": "Swapping extension slots requires local owner access."},
                status=403,
            )
        if request.content_type != "application/json":
            return web.json_response(
                {"ok": False, "error": "Expected an application/json body."},
                status=415,
            )
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        if not isinstance(body, dict) or not isinstance(body.get("name"), str):
            return web.json_response(
                {"ok": False, "error": "name must be a string."},
                status=400,
            )
        slot_type = request.match_info["slot_type"]
        try:
            await asyncio.to_thread(slot_registry.select_active, slot_type, body["name"])
            summary = await asyncio.to_thread(slot_registry.list_slots, slot_type)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        return web.json_response(
            {"ok": True, "slot_type": slot_type, "slot": summary["slots"][slot_type]}
        )

    async def reset_slot_route(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response(
                {"ok": False, "error": "Resetting extension slots requires local owner access."},
                status=403,
            )
        slot_type = request.match_info["slot_type"]
        try:
            await asyncio.to_thread(slot_registry.select_active, slot_type, "default")
            summary = await asyncio.to_thread(slot_registry.list_slots, slot_type)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(
            {"ok": True, "slot_type": slot_type, "slot": summary["slots"][slot_type]}
        )

    app.router.add_get("/v1/plugins/slots", list_slots_route)
    app.router.add_put("/v1/plugins/slots/{slot_type}", select_slot_route)
    app.router.add_delete("/v1/plugins/slots/{slot_type}", reset_slot_route)


__all__ = ["SLOT_REGISTRY_KEY", "register_extension_slot_routes"]
