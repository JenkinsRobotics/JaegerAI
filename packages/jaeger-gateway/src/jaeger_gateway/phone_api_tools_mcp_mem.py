"""Jaeger-backed /api/tools/*, /api/mcp/*, /api/memory/*, /api/delegation/*, /api/curator/*, /api/learning/* routes."""

from __future__ import annotations

import asyncio
import logging
import shutil
import socket
import urllib.parse
import uuid
from typing import Any, Callable

from aiohttp import web

_log = logging.getLogger(__name__)

from .phone_api_state import PhoneBridgeState, json_error, no_store_json, read_json_object


def register_phone_tools_mcp_mem_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    mcp_provider: Callable[[], Any] | None = None,
    store: Any = None,
) -> None:
    """Register Jaeger-backed toolset, MCP, memory, delegation, curator, learning, and misc system routes."""

    async def toggle_toolset(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        body = await read_json_object(request)
        enabled = bool(body.get("enabled", True))
        state.update_section("toolsets", lambda sec: {**sec, name: {**sec.get(name, {}), "enabled": enabled}})
        return no_store_json({"ok": True, "name": name, "enabled": enabled})

    async def get_toolset_config(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        cfg = state.get_section("toolsets").get(name) or {}
        return no_store_json({"name": name, "config": cfg})

    async def get_toolset_models(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"name": request.match_info["name"], "models": []})

    async def set_toolset_model(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        body = await read_json_object(request)
        model = str(body.get("model") or "").strip()
        state.update_section("toolsets", lambda sec: {**sec, name: {**sec.get(name, {}), "model": model}})
        return no_store_json({"ok": True, "name": name, "model": model})

    async def set_toolset_provider(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        body = await read_json_object(request)
        provider = str(body.get("provider") or "").strip()
        state.update_section("toolsets", lambda sec: {**sec, name: {**sec.get(name, {}), "provider": provider}})
        return no_store_json({"ok": True, "name": name, "provider": provider})

    async def reject_toolset_env(request: web.Request) -> web.Response:
        await require_auth(request)
        return json_error(403, "Environment secret writes are disabled on the Jaeger phone bridge.")

    async def toolset_post_setup(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json(
            {"detail": "Toolset post-setup hooks are not configured on Jaeger.", "reason": "not_supported", "backend": "jaeger"},
            status=501,
        )

    async def get_terminal_backends(request: web.Request) -> web.Response:
        await require_auth(request)
        active = str(state.get_section("terminal").get("backend") or "local")
        return no_store_json({"active": active, "backends": [{"id": "local", "name": "Jaeger Local Shell", "available": True}]})

    async def set_terminal_backend(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        backend = str(body.get("backend") or "local").strip()
        if backend != "local":
            return json_error(400, f"Unsupported terminal backend '{backend}'.")
        state.update_section("terminal", lambda sec: {**sec, "backend": backend})
        return no_store_json({"ok": True, "backend": backend})

    async def computer_use_status(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"available": False, "permissions": {}, "backend": "jaeger"})

    async def computer_use_grant(request: web.Request) -> web.Response:
        await require_auth(request)
        return json_error(501, "Computer-use permission grants must be approved locally on macOS.")

    async def upsert_mcp_server(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("name") or "").strip()
        if not name:
            return json_error(400, "MCP server name is required.")
        entry = {"name": name, "enabled": bool(body.get("enabled", True)), "url": str(body.get("url") or ""), "command": str(body.get("command") or "")}
        state.update_section("mcp_servers", lambda sec: {**sec, name: entry})
        return no_store_json({"ok": True, "server": entry})

    async def delete_mcp_server(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        existed = name in state.get_section("mcp_servers")
        if not existed:
            return json_error(404, f"MCP server '{name}' not found.")
        state.update_section("mcp_servers", lambda sec: {k: v for k, v in sec.items() if k != name})
        return no_store_json({"ok": True, "deleted": name})

    async def set_mcp_enabled(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        body = await read_json_object(request)
        enabled = bool(body.get("enabled", True))
        state.update_section("mcp_servers", lambda sec: {**sec, name: {**sec.get(name, {"name": name}), "enabled": enabled}})
        return no_store_json({"ok": True, "name": name, "enabled": enabled})

    async def set_mcp_tools(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        body = await read_json_object(request)
        tools = body.get("tools")
        if not isinstance(tools, list):
            return json_error(400, "tools must be a list.")
        state.update_section("mcp_servers", lambda sec: {**sec, name: {**sec.get(name, {"name": name}), "tools": tools}})
        return no_store_json({"ok": True, "name": name, "tools": tools})

    async def test_mcp_server(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        raw = await asyncio.to_thread(mcp_provider) if mcp_provider else {}
        servers = raw.get("servers", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        entry = next((s for s in servers if isinstance(s, dict) and s.get("name") == name), None)
        if entry is None:
            entry = state.get_section("mcp_servers").get(name)
        if not isinstance(entry, dict):
            return json_error(404, f"MCP server '{name}' not found.")
        cmd = str(entry.get("command") or "").strip()
        url = str(entry.get("url") or "").strip()
        reachable = False
        detail = "No probeable command or loopback URL configured."
        if cmd:
            exe = cmd.split()[0]
            reachable = shutil.which(exe) is not None
            detail = f"Command '{exe}' found." if reachable else f"Command '{exe}' not found on PATH."
        elif url:
            parsed = urllib.parse.urlparse(url)
            host = (parsed.hostname or "").lower()
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            if host in {"127.0.0.1", "localhost", "::1"}:
                def _probe() -> bool:
                    try:
                        with socket.create_connection((host, port), timeout=1.5):
                            return True
                    except OSError as exc:
                        _log.debug("MCP probe to %s:%s failed: %s", host, port, exc)
                        return False
                reachable = await asyncio.to_thread(_probe)
                detail = "Loopback TCP connection succeeded." if reachable else f"Could not connect to {host}:{port}."
            else:
                detail = "Non-loopback MCP URL probes are not permitted from the phone bridge."
        if not reachable:
            return no_store_json({"ok": False, "name": name, "reachable": False, "detail": detail}, status=503)
        return no_store_json({"ok": True, "name": name, "reachable": True, "detail": detail})

    async def mcp_catalog(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"catalog": [], "backend": "jaeger"})

    async def mcp_oauth_unavailable(request: web.Request) -> web.Response:
        await require_auth(request)
        return json_error(501, "MCP OAuth broker is not configured on the Jaeger phone bridge.")

    app.router.add_put("/api/tools/toolsets/{name}", toggle_toolset)
    app.router.add_get("/api/tools/toolsets/{name}/config", get_toolset_config)
    app.router.add_get("/api/tools/toolsets/{name}/models", get_toolset_models)
    app.router.add_put("/api/tools/toolsets/{name}/model", set_toolset_model)
    app.router.add_put("/api/tools/toolsets/{name}/provider", set_toolset_provider)
    app.router.add_put("/api/tools/toolsets/{name}/env", reject_toolset_env)
    app.router.add_post("/api/tools/toolsets/{name}/post-setup", toolset_post_setup)
    app.router.add_get("/api/tools/terminal/backends", get_terminal_backends)
    app.router.add_put("/api/tools/terminal/backend", set_terminal_backend)
    app.router.add_get("/api/tools/computer-use/status", computer_use_status)
    app.router.add_post("/api/tools/computer-use/permissions/grant", computer_use_grant)
    app.router.add_post("/api/mcp/servers", upsert_mcp_server)
    app.router.add_put("/api/mcp/servers", upsert_mcp_server)
    app.router.add_delete("/api/mcp/servers/{name}", delete_mcp_server)
    app.router.add_put("/api/mcp/servers/{name}/enabled", set_mcp_enabled)
    app.router.add_put("/api/mcp/servers/{name}/tools", set_mcp_tools)
    app.router.add_post("/api/mcp/servers/{name}/test", test_mcp_server)
    app.router.add_get("/api/mcp/catalog", mcp_catalog)
    app.router.add_post("/api/mcp/catalog/install", mcp_oauth_unavailable)
    app.router.add_post("/api/mcp/servers/{name:.+}/auth", mcp_oauth_unavailable)
    app.router.add_get("/api/mcp/oauth/flows/{flow_id}", mcp_oauth_unavailable)
    app.router.add_delete("/api/mcp/oauth/flows/{flow_id}", mcp_oauth_unavailable)
    app.router.add_get("/api/mcp/oauth/callback/{server_name:.+}", mcp_oauth_unavailable)
    _register_mem_delegation_routes(app, require_auth=require_auth, state=state, store=store)


def _register_mem_delegation_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    store: Any = None,
) -> None:
    async def get_mem_provider_cfg(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        cfg = state.get_section("memory_providers").get(name) or {}
        return no_store_json({"provider": name, "config": cfg})

    async def put_mem_provider_cfg(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        body = await read_json_object(request)
        state.update_section("memory_providers", lambda sec: {**sec, name: body})
        return no_store_json({"ok": True, "provider": name, "config": body})

    async def reset_memory(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        if body.get("confirm") is not True:
            return json_error(400, "Explicit confirm=true is required.")
        return json_error(403, "Destructive memory wipe is disabled on the Jaeger phone bridge.")

    async def get_delegation(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"backend": "jaeger", **state.get_section("delegation")})

    async def put_delegation(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        updated = state.update_section("delegation", lambda sec: {**sec, **body})
        return no_store_json({"ok": True, **updated})

    async def get_curator(request: web.Request) -> web.Response:
        await require_auth(request)
        cur = state.get_section("curator")
        return no_store_json({"paused": bool(cur.get("paused", False)), "last_run_at": cur.get("last_run_at"), "backend": "jaeger"})

    async def set_curator_paused(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        paused = bool(body.get("paused", False))
        state.update_section("curator", lambda sec: {**sec, "paused": paused})
        return no_store_json({"ok": True, "paused": paused})

    async def run_curator(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json(
            {"detail": "Hermes memory curator runner is not configured on Jaeger.", "reason": "hermes_specific", "backend": "jaeger"},
            status=501,
        )

    async def get_learning_graph(request: web.Request) -> web.Response:
        await require_auth(request)
        nodes = list(state.get_section("learning_nodes").values())
        return no_store_json({"nodes": nodes, "edges": [], "total": len(nodes)})

    async def learning_node(request: web.Request) -> web.Response:
        await require_auth(request)
        if request.method == "GET":
            nid = str(request.query.get("id") or "").strip()
            node = state.get_section("learning_nodes").get(nid)
            return no_store_json(node) if node else json_error(404, "Learning node not found.")
        if request.method == "PUT":
            body = await read_json_object(request)
            nid = str(body.get("id") or uuid.uuid4().hex[:12]).strip()
            entry = {**body, "id": nid}
            state.update_section("learning_nodes", lambda sec: {**sec, nid: entry})
            return no_store_json({"ok": True, "node": entry})
        nid = str(request.query.get("id") or "").strip()
        if nid not in state.get_section("learning_nodes"):
            return json_error(404, "Learning node not found.")
        state.update_section("learning_nodes", lambda sec: {k: v for k, v in sec.items() if k != nid})
        return no_store_json({"ok": True, "deleted": nid})

    async def shared_metrics_consent(request: web.Request) -> web.Response:
        await require_auth(request)
        if request.method == "GET":
            return no_store_json({"consent": bool(state.get_section("metrics").get("consent", False))})
        body = await read_json_object(request)
        consent = bool(body.get("consent", False))
        state.update_section("metrics", lambda sec: {**sec, "consent": consent})
        return no_store_json({"ok": True, "consent": consent})

    async def ssh_ownership(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"managed_by": "local", "backend": "jaeger"})

    async def config_schema(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"type": "object", "properties": {"model": {"type": "object"}, "ui_preferences": {"type": "object"}}})

    async def get_logs(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"lines": [], "backend": "jaeger"})

    async def action_status(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"name": request.match_info["name"], "status": "idle", "running": False})

    async def health_retirement(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json(
            {"detail": "Daemon retirement is managed by launchd on Jaeger.", "reason": "hermes_specific", "backend": "jaeger"},
            status=501,
        )

    async def ops_doctor(request: web.Request) -> web.Response:
        await require_auth(request)
        store_ok = True
        store_detail = "ok"
        if store is not None and hasattr(store, "health_check"):
            try:
                hc = await asyncio.to_thread(store.health_check)
                store_ok = bool(hc) if not isinstance(hc, dict) else bool(hc.get("ok", True))
                store_detail = str(hc)
            except (OSError, RuntimeError, ValueError) as exc:
                store_ok = False
                store_detail = str(exc)
        return no_store_json({
            "ok": store_ok,
            "backend": "jaeger",
            "checks": [
                {"name": "gateway_store", "ok": store_ok, "detail": store_detail},
            ],
        })



    app.router.add_get("/api/memory/providers/{name}/config", get_mem_provider_cfg)
    app.router.add_put("/api/memory/providers/{name}/config", put_mem_provider_cfg)
    app.router.add_post("/api/memory/providers/{name}/setup", put_mem_provider_cfg)
    app.router.add_post("/api/memory/reset", reset_memory)

    app.router.add_get("/api/delegation/backend", get_delegation)
    app.router.add_put("/api/delegation/backend", put_delegation)
    app.router.add_get("/api/delegation/routing", get_delegation)
    app.router.add_put("/api/delegation/routing", put_delegation)
    app.router.add_get("/api/delegation/backends/model_map", get_delegation)
    app.router.add_put("/api/delegation/backends/model_map", put_delegation)
    app.router.add_get("/api/delegation/backends/profile_routes", get_delegation)
    app.router.add_put("/api/delegation/backends/profile_routes", put_delegation)

    app.router.add_get("/api/curator", get_curator)
    app.router.add_put("/api/curator/paused", set_curator_paused)
    app.router.add_post("/api/curator/run", run_curator)

    app.router.add_get("/api/learning/graph", get_learning_graph)
    app.router.add_route("GET", "/api/learning/node", learning_node)
    app.router.add_route("PUT", "/api/learning/node", learning_node)
    app.router.add_route("DELETE", "/api/learning/node", learning_node)

    app.router.add_route("GET", "/api/shared-metrics/consent", shared_metrics_consent)
    app.router.add_route("PUT", "/api/shared-metrics/consent", shared_metrics_consent)
    app.router.add_get("/api/ssh/ownership", ssh_ownership)
    app.router.add_get("/api/config/schema", config_schema)
    app.router.add_get("/api/logs", get_logs)
    app.router.add_get("/api/actions/{name}/status", action_status)
    app.router.add_post("/api/health/retirement", health_retirement)
    app.router.add_get("/api/ops/doctor", ops_doctor)
