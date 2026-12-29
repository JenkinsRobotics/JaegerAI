"""Modular aiohttp route registrations for Gateway MCP Add-ons and Specialist Bot DMs."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import asyncio
import logging
from collections.abc import Callable, Mapping
from typing import Any

from aiohttp import web
from jaeger_mcp import list_mcp_presets, search_mcp_presets

from .routes_helpers import has_owner_access

logger = logging.getLogger(__name__)


def _register_mcp_oauth_and_policy_routes(
    app: web.Application,
    *,
    can_manage_private_settings: Callable[[web.Request], bool],
    mcp_oauth_start: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    mcp_oauth_status: Callable[..., dict[str, Any]] | None = None,
    mcp_oauth_refresh: Callable[[str], dict[str, Any]] | None = None,
    mcp_oauth_complete: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    mcp_oauth_clear: Callable[[str], dict[str, Any]] | None = None,
    mcp_server_tools: Callable[[str], dict[str, Any]] | None = None,
    mcp_tool_policy_patch: Callable[..., dict[str, Any]] | None = None,
) -> None:
    async def start_mcp_oauth(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "MCP OAuth requires owner access."}, status=403)
        if mcp_oauth_start is None:
            return web.json_response({"ok": False, "error": "mcp oauth unavailable"}, status=501)
        try:
            body = await request.json()
        except ValueError:
            body = {}
        try:
            res = await asyncio.to_thread(mcp_oauth_start, body if isinstance(body, Mapping) else {})
            return web.json_response(res, status=200 if res.get("ok") else 400)
        except Exception as exc:  # noqa: BLE001
            logger.exception("MCP OAuth start failed")
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def get_mcp_oauth_status(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "MCP settings require owner access."}, status=403)
        if mcp_oauth_status is None:
            return web.json_response({"ok": True, "flows": [], "tokens": {}})
        flow_id = str(request.query.get("flow_id") or "").strip()
        try:
            res = await asyncio.to_thread(mcp_oauth_status, flow_id=flow_id)
            return web.json_response(res)
        except Exception as exc:  # noqa: BLE001
            logger.exception("MCP OAuth status lookup failed")
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def refresh_mcp_oauth(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "MCP OAuth refresh requires owner access."}, status=403)
        if mcp_oauth_refresh is None:
            return web.json_response({"ok": False, "error": "mcp oauth refresh unavailable"}, status=501)
        try:
            body = await request.json()
        except ValueError:
            body = {}
        name = str((body if isinstance(body, Mapping) else {}).get("name") or "").strip()
        if not name:
            return web.json_response({"ok": False, "error": "name is required"}, status=400)
        try:
            res = await asyncio.to_thread(mcp_oauth_refresh, name)
            return web.json_response(res, status=200 if res.get("ok") else 400)
        except Exception as exc:  # noqa: BLE001
            logger.exception("MCP OAuth refresh failed for %s", name)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def complete_mcp_oauth(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "MCP OAuth requires owner access."}, status=403)
        if mcp_oauth_complete is None:
            return web.json_response({"ok": False, "error": "mcp oauth complete unavailable"}, status=501)
        try:
            body = await request.json()
        except ValueError:
            body = {}
        try:
            res = await asyncio.to_thread(mcp_oauth_complete, body if isinstance(body, Mapping) else {})
            return web.json_response(res, status=200 if res.get("ok") else 400)
        except Exception as exc:  # noqa: BLE001
            logger.exception("MCP OAuth complete failed")
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def clear_mcp_oauth(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "MCP OAuth requires owner access."}, status=403)
        if mcp_oauth_clear is None:
            return web.json_response({"ok": False, "error": "mcp oauth clear unavailable"}, status=501)
        name = request.match_info["name"]
        try:
            res = await asyncio.to_thread(mcp_oauth_clear, name)
            return web.json_response(res, status=200 if res.get("ok") else 400)
        except Exception as exc:  # noqa: BLE001
            logger.exception("MCP OAuth clear failed for %s", name)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def get_mcp_server_tools(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "MCP settings require owner access."}, status=403)
        if mcp_server_tools is None:
            return web.json_response({"ok": False, "error": "mcp server tools unavailable"}, status=501)
        name = request.match_info["name"]
        try:
            res = await asyncio.to_thread(mcp_server_tools, name)
            return web.json_response(res)
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except Exception as exc:  # noqa: BLE001
            logger.exception("MCP server tools lookup failed for %s", name)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def patch_mcp_server_policy(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "MCP settings require owner access."}, status=403)
        if mcp_tool_policy_patch is None:
            return web.json_response({"ok": False, "error": "mcp tool policy unavailable"}, status=501)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body"}, status=400)
        if not isinstance(body, Mapping):
            return web.json_response({"ok": False, "error": "JSON object required"}, status=400)
        name = request.match_info["name"]
        try:
            res = await asyncio.to_thread(
                mcp_tool_policy_patch,
                name,
                body,
                connect=bool(body.get("connect", False)),
            )
            return web.json_response(res)
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except Exception as exc:  # noqa: BLE001
            logger.exception("MCP server policy patch failed for %s", name)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    app.router.add_post("/v1/mcp/oauth/start", start_mcp_oauth)
    app.router.add_get("/v1/mcp/oauth/status", get_mcp_oauth_status)
    app.router.add_post("/v1/mcp/oauth/refresh", refresh_mcp_oauth)
    app.router.add_post("/v1/mcp/oauth/complete", complete_mcp_oauth)
    app.router.add_delete("/v1/mcp/oauth/{name}", clear_mcp_oauth)
    app.router.add_get("/v1/mcp/servers/{name}/tools", get_mcp_server_tools)
    app.router.add_patch("/v1/mcp/servers/{name}/policy", patch_mcp_server_policy)


def register_mcp_and_bot_routes(
    app: web.Application,
    *,
    is_owner_actor: Callable[[web.Request], bool],
    bots_status_getter: Callable[..., dict[str, Any]] | None = None,
    bot_upserter: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    bot_deleter: Callable[[str], dict[str, Any]] | None = None,
    bot_messages_getter: Callable[..., dict[str, Any]] | None = None,
    bot_dm_sender: Callable[[str, Mapping[str, Any]], dict[str, Any]] | None = None,
    mcp_provider: Callable[[], list[dict[str, Any]]] | None = None,
    mcp_upsert: Callable[..., list[dict[str, Any]]] | None = None,
    mcp_patch: Callable[..., list[dict[str, Any]]] | None = None,
    mcp_delete: Callable[[str], list[dict[str, Any]]] | None = None,
    mcp_reload: Callable[[], list[dict[str, Any]]] | None = None,
    mcp_oauth_start: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    mcp_oauth_status: Callable[..., dict[str, Any]] | None = None,
    mcp_oauth_refresh: Callable[[str], dict[str, Any]] | None = None,
    mcp_oauth_complete: Callable[[Mapping[str, Any]], dict[str, Any]] | None = None,
    mcp_oauth_clear: Callable[[str], dict[str, Any]] | None = None,
    mcp_server_tools: Callable[[str], dict[str, Any]] | None = None,
    mcp_tool_policy_patch: Callable[..., dict[str, Any]] | None = None,
) -> None:
    """Register `/v1/bots*` and `/v1/mcp*` routes cleanly on the Gateway aiohttp app."""

    def can_manage_private_settings(request: web.Request) -> bool:
        # Roster entries include DM previews. Configured servers and OAuth
        # state are also private. Preserve any narrower host restriction.
        return has_owner_access(request) and is_owner_actor(request)

    async def list_bots_route(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "Viewing bots requires owner access."}, status=403)
        if bots_status_getter is None:
            return web.json_response({"ok": True, "bots": [], "count": 0})
        include_disabled = (request.query.get("include_disabled") or "").strip().lower() in ("1", "true", "yes")

        def _fetch() -> dict[str, Any]:
            if include_disabled:
                try:
                    return bots_status_getter(include_disabled=True)
                except TypeError:
                    return bots_status_getter()
            return bots_status_getter()

        return web.json_response(await asyncio.to_thread(_fetch))

    async def upsert_bot_route(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "Updating bots requires owner access."}, status=403)
        if bot_upserter is None:
            return web.json_response({"ok": False, "error": "bot upsert unavailable"}, status=501)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body"}, status=400)
        if not isinstance(body, Mapping):
            return web.json_response({"ok": False, "error": "JSON object required"}, status=400)
        res = await asyncio.to_thread(bot_upserter, body)
        status = int(res.get("status") or (200 if res.get("ok") else 400))
        return web.json_response(res, status=status)

    async def delete_bot_route(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "Deleting bots requires owner access."}, status=403)
        if bot_deleter is None:
            return web.json_response({"ok": False, "error": "bot delete unavailable"}, status=501)
        bot_id = request.match_info["bot_id"]
        res = await asyncio.to_thread(bot_deleter, bot_id)
        status = int(res.get("status") or (200 if res.get("ok") else 400))
        return web.json_response(res, status=status)

    async def get_bot_messages_route(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "Bot DMs require owner access."}, status=403)
        if bot_messages_getter is None:
            return web.json_response({"ok": False, "error": "bot messages unavailable"}, status=501)
        bot_id = request.match_info["bot_id"]
        try:
            limit = int(request.query.get("limit") or "80")
        except ValueError:
            limit = 80
        res = await asyncio.to_thread(bot_messages_getter, bot_id, limit=limit)
        return web.json_response(res, status=200 if res.get("ok") else 404)

    async def send_bot_dm_route(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "Bot DMs require owner access."}, status=403)
        if bot_dm_sender is None:
            return web.json_response({"ok": False, "error": "bot dm unavailable"}, status=501)
        bot_id = request.match_info["bot_id"]
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            body = {}
        res = await asyncio.to_thread(bot_dm_sender, bot_id, body if isinstance(body, Mapping) else {})
        return web.json_response(res, status=200 if res.get("ok") else 400)

    async def list_mcp_servers(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "MCP settings require owner access."}, status=403)
        items = (await asyncio.to_thread(mcp_provider)) if mcp_provider is not None else []
        return web.json_response({"ok": True, "servers": items, "count": len(items), "presets": list_mcp_presets()})

    async def get_mcp_presets(request: web.Request) -> web.Response:
        q = str(request.query.get("q") or request.query.get("query") or "").strip()
        category = str(request.query.get("category") or "").strip()
        presets = search_mcp_presets(q, category=category) if (q or category) else list_mcp_presets()
        payload: dict[str, Any] = {"ok": True, "presets": presets, "count": len(presets)}
        if q:
            payload["query"] = q
        if category:
            payload["category"] = category
        return web.json_response(payload)

    async def install_mcp_catalog_preset(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "MCP settings require owner access."}, status=403)
        if mcp_upsert is None:
            return web.json_response({"ok": False, "error": "mcp upsert unavailable"}, status=501)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body"}, status=400)
        if not isinstance(body, Mapping):
            return web.json_response({"ok": False, "error": "JSON object required"}, status=400)
        preset_id = str(body.get("preset_id") or body.get("preset") or "").strip()
        if not preset_id:
            return web.json_response({"ok": False, "error": "preset_id is required"}, status=400)
        spec = dict(body)
        spec["preset"] = preset_id
        try:
            servers = await asyncio.to_thread(mcp_upsert, spec, connect=bool(body.get("connect", False)))
            return web.json_response({"ok": True, "servers": servers}, status=201)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def patch_mcp_server_route(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "MCP settings require owner access."}, status=403)
        if mcp_patch is None:
            return web.json_response({"ok": False, "error": "mcp patch unavailable"}, status=501)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body"}, status=400)
        if not isinstance(body, Mapping):
            return web.json_response({"ok": False, "error": "JSON object required"}, status=400)
        name = request.match_info["name"]
        try:
            servers = await asyncio.to_thread(mcp_patch, name, body, connect=bool(body.get("connect", False)))
            return web.json_response({"ok": True, "servers": servers})
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def upsert_mcp_server(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "MCP settings require owner access."}, status=403)
        if mcp_upsert is None:
            return web.json_response({"ok": False, "error": "mcp upsert unavailable"}, status=501)
        body = await request.json()
        try:
            servers = await asyncio.to_thread(mcp_upsert, body, connect=bool(body.get("connect", False)))
            return web.json_response({"ok": True, "servers": servers}, status=201)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def delete_mcp_server(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "MCP settings require owner access."}, status=403)
        if mcp_delete is None:
            return web.json_response({"ok": False, "error": "mcp delete unavailable"}, status=501)
        try:
            servers = await asyncio.to_thread(mcp_delete, request.match_info["name"])
            return web.json_response({"ok": True, "servers": servers})
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def reload_mcp_servers(request: web.Request) -> web.Response:
        if not can_manage_private_settings(request):
            return web.json_response({"ok": False, "error": "MCP settings require owner access."}, status=403)
        if mcp_reload is None:
            return web.json_response({"ok": False, "error": "mcp reload unavailable"}, status=501)
        try:
            servers = await asyncio.to_thread(mcp_reload)
            return web.json_response({"ok": True, "servers": servers})
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=502)

    app.router.add_get("/v1/bots", list_bots_route)
    app.router.add_post("/v1/bots", upsert_bot_route)
    app.router.add_delete("/v1/bots/{bot_id}", delete_bot_route)
    app.router.add_get("/v1/bots/{bot_id}/messages", get_bot_messages_route)
    app.router.add_post("/v1/bots/{bot_id}/chat", send_bot_dm_route)
    app.router.add_get("/v1/mcp/servers", list_mcp_servers)
    app.router.add_get("/v1/mcp/presets", get_mcp_presets)
    app.router.add_get("/v1/mcp/catalog", get_mcp_presets)
    app.router.add_post("/v1/mcp/catalog/install", install_mcp_catalog_preset)
    app.router.add_post("/v1/mcp/servers", upsert_mcp_server)
    app.router.add_patch("/v1/mcp/servers/{name}", patch_mcp_server_route)
    app.router.add_delete("/v1/mcp/servers/{name}", delete_mcp_server)
    app.router.add_post("/v1/mcp/reload", reload_mcp_servers)
    _register_mcp_oauth_and_policy_routes(
        app,
        can_manage_private_settings=can_manage_private_settings,
        mcp_oauth_start=mcp_oauth_start,
        mcp_oauth_status=mcp_oauth_status,
        mcp_oauth_refresh=mcp_oauth_refresh,
        mcp_oauth_complete=mcp_oauth_complete,
        mcp_oauth_clear=mcp_oauth_clear,
        mcp_server_tools=mcp_server_tools,
        mcp_tool_policy_patch=mcp_tool_policy_patch,
    )


__all__ = ["register_mcp_and_bot_routes"]
