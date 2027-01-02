"""HTTP route registration for Gateway-owned plugin runtime (H53)."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from aiohttp import web

from .plugin_runtime_catalog import SLUG_RE
from .routes_helpers import is_owner_actor, owner_local_only

if TYPE_CHECKING:
    from .plugin_runtime import PluginRuntime


def register_plugin_routes(app: web.Application, runtime: PluginRuntime, *, global_bus=None) -> None:
    from .routes_studios import register_studio_routes

    register_studio_routes(app, runtime.studios, global_bus)

    async def list_plugins(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Plugin listing requires owner access."}, status=403)
        items = await asyncio.to_thread(runtime.list_installed)
        return web.json_response({"ok": True, "plugins": items}, headers={"Cache-Control": "no-store"})

    async def list_catalog(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Plugin catalog requires owner access."}, status=403)
        q = request.query.get("q")
        category = request.query.get("category")
        items = await asyncio.to_thread(runtime.list_catalog, query=q, category=category)
        return web.json_response({"ok": True, "catalog": items}, headers={"Cache-Control": "no-store"})

    async def install_plugin(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Installing plugins requires local owner access."}, status=403)
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "Expected an application/json body."}, status=415)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        plugin_id = body.get("plugin_id") if isinstance(body, dict) else None
        if not isinstance(plugin_id, str) or not SLUG_RE.match(plugin_id):
            return web.json_response({"ok": False, "error": "plugin_id must be a valid slug."}, status=400)
        try:
            plugin = await asyncio.to_thread(runtime.install, plugin_id)
        except KeyError:
            return web.json_response({"ok": False, "error": "Unknown catalog plugin."}, status=404)
        except FileExistsError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "plugin": plugin}, status=201)

    async def uninstall_plugin(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Uninstalling plugins requires local owner access."}, status=403)
        plugin_id = request.match_info["plugin_id"]
        try:
            result = await asyncio.to_thread(runtime.uninstall, plugin_id)
        except KeyError:
            return web.json_response({"ok": False, "error": "Plugin not installed."}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, **result})

    async def set_plugin_enabled(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Changing plugins requires local owner access."}, status=403)
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "Expected an application/json body."}, status=415)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        if not isinstance(body, dict) or type(body.get("enabled")) is not bool:
            return web.json_response({"ok": False, "error": "enabled must be a boolean."}, status=400)
        plugin_id = request.match_info["plugin_id"]
        try:
            plugin = await asyncio.to_thread(runtime.set_enabled, plugin_id, body["enabled"])
        except KeyError:
            return web.json_response({"ok": False, "error": "Plugin not installed."}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "plugin": plugin})

    async def reload_plugin(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Reloading plugins requires local owner access."}, status=403)
        plugin_id = request.match_info["plugin_id"]
        try:
            plugin = await asyncio.to_thread(runtime.reload, plugin_id)
        except KeyError:
            return web.json_response({"ok": False, "error": "Plugin not installed."}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        return web.json_response({"ok": True, "plugin": plugin})

    async def update_plugin_settings(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Updating plugin settings requires local owner access."}, status=403)
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "Expected an application/json body."}, status=415)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        if not isinstance(body, dict) or not isinstance(body.get("values"), dict):
            return web.json_response({"ok": False, "error": "values must be a JSON object."}, status=400)
        plugin_id = request.match_info["plugin_id"]
        try:
            plugin = await asyncio.to_thread(runtime.update_settings, plugin_id, body["values"])
        except KeyError:
            return web.json_response({"ok": False, "error": "Plugin not installed."}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "plugin": plugin})

    async def test_hook(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Testing plugin hooks requires local owner access."}, status=403)
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "Expected an application/json body."}, status=415)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        payload = body.get("payload", {}) if isinstance(body, dict) else {}
        if not isinstance(payload, dict):
            return web.json_response({"ok": False, "error": "payload must be a JSON object."}, status=400)
        hook_name = request.match_info["hook_name"]
        try:
            result = await asyncio.to_thread(runtime.dispatch_hook, hook_name, payload)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, **result})

    app.router.add_get("/v1/plugins", list_plugins)
    app.router.add_get("/v1/plugins/catalog", list_catalog)
    app.router.add_post("/v1/plugins/install", install_plugin)
    app.router.add_delete("/v1/plugins/{plugin_id}", uninstall_plugin)
    app.router.add_put("/v1/plugins/{plugin_id}", set_plugin_enabled)
    app.router.add_post("/v1/plugins/{plugin_id}/reload", reload_plugin)
    app.router.add_put("/v1/plugins/{plugin_id}/settings", update_plugin_settings)
    app.router.add_post("/v1/plugins/hooks/{hook_name}/test", test_hook)
    from .workspace_extensions import register_workspace_extension_routes

    register_workspace_extension_routes(app, runtime)
