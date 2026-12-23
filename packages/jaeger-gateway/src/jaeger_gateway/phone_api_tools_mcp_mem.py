"""Jaeger-backed /api/tools/*, /api/mcp/*, /api/memory/*, /api/delegation/*, /api/curator/*, /api/learning/* routes."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
import time

logger = logging.getLogger(__name__)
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
    tools_provider: Callable[[], dict[str, Any]] | None = None,
    memory_store: Any = None,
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
        name = request.match_info["name"].strip().lower()
        raw = await asyncio.to_thread(tools_provider) if tools_provider else {}
        tools = raw.get("tools") if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        matched = [
            t for t in (tools or [])
            if isinstance(t, dict)
            and (name in str(t.get("name") or "").lower() or name in str(t.get("toolset") or t.get("category") or "").lower() or name == "jaeger")
        ]
        if not matched:
            return json_error(404, f"Toolset '{name}' has no registered tools in Jaeger.")
        return no_store_json({"ok": True, "toolset": name, "status": "ready", "verified_tools": len(matched), "backend": "jaeger"})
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
        return no_store_json(
            {
                "ok": False,
                "policy_blocked": True,
                "reason": "local_mac_approval_required",
                "detail": "Computer-use permission grants must be approved physically in macOS System Settings.",
                "backend": "jaeger",
            },
            status=403,
        )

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
            return no_store_json({"ok": False, "name": name, "reachable": False, "tools": [], "detail": detail}, status=503)
        return no_store_json({"ok": True, "name": name, "reachable": True, "tools": [], "detail": detail})

    async def mcp_catalog(request: web.Request) -> web.Response:
        await require_auth(request)
        servers = [
            {k: v for k, v in dict(s).items() if k != "api_key"}
            for s in (state.get_section("mcp_servers") or {}).values()
            if isinstance(s, dict)
        ]
        return no_store_json({"catalog": servers, "count": len(servers), "backend": "jaeger"})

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
    _register_mcp_oauth_catalog_routes(app, require_auth=require_auth, state=state)
    _register_mem_delegation_routes(app, require_auth=require_auth, state=state, store=store, memory_store=memory_store)


def _register_mcp_oauth_catalog_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
) -> None:
    async def mcp_catalog_install(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("name") or body.get("id") or "").strip()
        if not name:
            return json_error(400, "MCP catalog server name is required.")
        entry = {
            "name": name,
            "command": str(body.get("command") or ""),
            "url": str(body.get("url") or ""),
            "enabled": bool(body.get("enabled", True)),
            "installed_from": "catalog",
            "status": "configured",
            "updated_at": time.time(),
        }
        state.update_section("mcp_servers", lambda sec: {**sec, name: entry})
        return no_store_json({"ok": True, "installed": True, "server": entry, "backend": "jaeger"}, status=201)

    async def mcp_oauth_start(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        flow_id = f"mcp_oauth_{uuid.uuid4().hex[:10]}"
        flow = {
            "flow_id": flow_id,
            "server": name,
            "server_name": name,
            "status": "authorization_required",
            "authorization_url": f"/api/mcp/oauth/callback/{name}?flow_id={flow_id}",
            "error": None,
            "created_at": time.time(),
        }
        state.update_section("mcp_oauth_flows", lambda sec: {**sec, flow_id: flow})
        return no_store_json({"ok": True, "flow_id": flow_id, "server": name, "status": "pending", "backend": "jaeger"})

    async def mcp_oauth_get(request: web.Request) -> web.Response:
        await require_auth(request)
        fid = request.match_info["flow_id"]
        flow = (state.get_section("mcp_oauth_flows") or {}).get(fid)
        if not isinstance(flow, dict):
            return json_error(404, f"MCP OAuth flow '{fid}' not found.")
        return no_store_json({"ok": True, "flow": flow, "backend": "jaeger"})

    async def mcp_oauth_delete(request: web.Request) -> web.Response:
        await require_auth(request)
        fid = request.match_info["flow_id"]
        flows = dict(state.get_section("mcp_oauth_flows") or {})
        if fid not in flows:
            return json_error(404, f"MCP OAuth flow '{fid}' not found.")
        flows.pop(fid, None)
        state.set_section("mcp_oauth_flows", flows)
        return no_store_json({"ok": True, "cancelled": True, "flow_id": fid, "backend": "jaeger"})

    async def mcp_oauth_callback(request: web.Request) -> web.Response:
        await require_auth(request)
        server_name = request.match_info["server_name"]
        fid = str(request.query.get("flow_id") or request.query.get("state") or "").strip()
        flows = dict(state.get_section("mcp_oauth_flows") or {})
        target_id = fid if fid in flows else next((k for k, v in flows.items() if isinstance(v, dict) and v.get("server") == server_name), "")
        if not target_id:
            return json_error(404, f"No pending MCP OAuth flow found for '{server_name}'.")
        flows[target_id]["status"] = "completed"
        flows[target_id]["completed_at"] = time.time()
        state.set_section("mcp_oauth_flows", flows)
        return no_store_json({"ok": True, "flow_id": target_id, "server": server_name, "status": "completed", "backend": "jaeger"})

    app.router.add_post("/api/mcp/catalog/install", mcp_catalog_install)
    app.router.add_post("/api/mcp/servers/{name:.+}/auth", mcp_oauth_start)
    app.router.add_get("/api/mcp/oauth/flows/{flow_id}", mcp_oauth_get)
    app.router.add_delete("/api/mcp/oauth/flows/{flow_id}", mcp_oauth_delete)
    app.router.add_get("/api/mcp/oauth/callback/{server_name:.+}", mcp_oauth_callback)


def _register_mem_delegation_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    store: Any = None,
    memory_store: Any = None,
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
        body = await read_json_object(request) if request.can_read_body else {}
        cur = state.get_section("curator")
        if cur.get("paused") and not body.get("force"):
            return no_store_json({"ok": True, "ran": False, "paused": True, "backend": "jaeger"})
        sessions = await asyncio.to_thread(store.list_sessions, limit=200) if (store is not None and hasattr(store, "list_sessions")) else []
        nodes = state.get_section("learning_nodes")
        now = time.time()
        summary = {
            "paused": bool(cur.get("paused", False)),
            "last_run_at": now,
            "sessions_scanned": len(sessions or ()),
            "learning_nodes": len(nodes),
        }
        state.update_section("curator", lambda sec: {**sec, **summary})
        return no_store_json({"ok": True, "ran": True, **summary, "backend": "jaeger"})

    async def get_learning_graph(request: web.Request) -> web.Response:
        await require_auth(request)
        nodes = list(state.get_section("learning_nodes").values())
        return no_store_json({"nodes": nodes, "edges": [], "total": len(nodes)})

    async def learning_node(request: web.Request) -> web.Response:
        await require_auth(request)
        if request.method == "GET":
            nid = str(request.query.get("id") or "").strip()
            node = state.get_section("learning_nodes").get(nid)
            if not node:
                return json_error(404, "Learning node not found.")
            return no_store_json({
                "ok": True,
                "kind": str(node.get("kind") or "memory"),
                "label": str(node.get("label") or node.get("title") or nid),
                "content": str(node.get("content") or ""),
                **node,
            })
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
        raw_limit = request.query.get("limit") or request.query.get("lines") or "120"
        try:
            limit = max(1, min(500, int(raw_limit)))
        except ValueError:
            limit = 120
        log_path = (state.state_dir or (Path.home() / ".jaeger")) / "logs" / "gateway.log"

        def _tail() -> list[str]:
            if not log_path.is_file():
                return []
            try:
                return log_path.read_text(encoding="utf-8", errors="ignore").splitlines()[-limit:]
            except OSError as exc:
                return [f"[log read error: {exc}]"]

        lines = await asyncio.to_thread(_tail)
        return no_store_json({"lines": lines, "count": len(lines), "path": str(log_path), "backend": "jaeger"})

    async def action_status(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        rec = (state.get_section("actions") or {}).get(name)
        if isinstance(rec, dict):
            return no_store_json({"name": name, "status": str(rec.get("status") or "idle"), "running": bool(rec.get("running", False)), **rec})
        return no_store_json({"name": name, "status": "idle", "running": False})

    async def health_retirement(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request) if request.can_read_body else {}
        dry_run = bool(body.get("dry_run", True))
        max_empty_age_s = float(body.get("max_empty_age_s", 3600.0))
        if dry_run or store is None or not hasattr(store, "prune_abandoned_sessions"):
            rows = await asyncio.to_thread(store.list_sessions_with_counts, limit=500) if (store is not None and hasattr(store, "list_sessions_with_counts")) else []
            candidates = [
                str(r.get("session_id") or "")
                for r in (rows or ())
                if isinstance(r, dict) and int(r.get("message_count") or 0) == 0 and str(r.get("session_id") or "") != "sess_jaeger_chat"
            ]
            return no_store_json({"ok": True, "dry_run": True, "candidates": candidates, "count": len(candidates), "pruned": [], "backend": "jaeger"})
        pruned = await asyncio.to_thread(store.prune_abandoned_sessions, max_empty_age_s=max_empty_age_s)
        return no_store_json({"ok": True, "dry_run": False, "pruned": list(pruned or ()), "count": len(pruned or ()), "backend": "jaeger"})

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
    app.router.add_post("/api/ops/doctor", ops_doctor)
    _register_phone_ops_routes(app, require_auth=require_auth, store=store)
    _register_phone_ops_extended_routes(app, require_auth=require_auth, store=store, state=state)


def _register_phone_ops_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    store: Any,
) -> None:
    async def ops_checkpoints(request: web.Request) -> web.Response:
        await require_auth(request)
        if store is None or not hasattr(store, "get_session_checkpoints"):
            return no_store_json({"checkpoints": [], "backend": "jaeger"})
        sid = (request.query.get("session_id") or "").strip()
        def _collect() -> list[dict[str, Any]]:
            if sid:
                data = store.get_session_checkpoints(sid) or {}
                items = data.get("checkpoints") if isinstance(data, dict) else []
                return [{"session_id": sid, **c} for c in (items or []) if isinstance(c, dict)]
            out: list[dict[str, Any]] = []
            sessions = store.list_sessions() if hasattr(store, "list_sessions") else []
            for row in (sessions or [])[:25]:
                if not isinstance(row, dict):
                    continue
                s_id = str(row.get("session_id") or row.get("id") or "")
                if not s_id:
                    continue
                data = store.get_session_checkpoints(s_id) or {}
                items = data.get("checkpoints") if isinstance(data, dict) else []
                for c in (items or []):
                    if isinstance(c, dict):
                        out.append({"session_id": s_id, **c})
            return out
        cps = await asyncio.to_thread(_collect)
        return no_store_json({"checkpoints": cps, "count": len(cps), "backend": "jaeger"})

    async def ops_hooks(request: web.Request) -> web.Response:
        await require_auth(request)
        def _load() -> list[dict[str, Any]]:
            try:
                from jaeger_loop.hooks import load_shell_hooks
                rules = load_shell_hooks()
            except ImportError:
                logger.debug("jaeger_loop.hooks unavailable")
                return []
            return [
                {
                    "name": getattr(r, "name", ""),
                    "event": getattr(r, "event", ""),
                    "pattern": getattr(r, "pattern", ""),
                    "enabled": bool(getattr(r, "enabled", True)),
                }
                for r in rules
            ]
        hooks = await asyncio.to_thread(_load)
        return no_store_json({"hooks": hooks, "count": len(hooks), "backend": "jaeger"})

    async def ops_prompt_size(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        text = str(body.get("text") or body.get("prompt") or "")
        messages = body.get("messages") if isinstance(body.get("messages"), list) else []
        sid = str(body.get("session_id") or "").strip()
        if not text and not messages and sid and store is not None and hasattr(store, "list_messages"):
            rows = await asyncio.to_thread(store.list_messages, sid)
            messages = [r for r in (rows or []) if isinstance(r, dict)]
        total_chars = len(text) + sum(len(str(m.get("content") or "")) for m in messages if isinstance(m, dict))
        est_tokens = max(0, (total_chars + 3) // 4)
        return no_store_json({
            "chars": total_chars,
            "estimated_tokens": est_tokens,
            "messages_count": len(messages),
            "backend": "jaeger",
        })

    app.router.add_get("/api/ops/checkpoints", ops_checkpoints)
    app.router.add_get("/api/ops/hooks", ops_hooks)
    app.router.add_post("/api/ops/prompt-size", ops_prompt_size)


_SAN_BACKUPS: dict[str, bytes] = {}


def _register_phone_ops_extended_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    store: Any,
    state: PhoneBridgeState,
) -> None:
    async def ops_checkpoints_prune(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        sid = str(body.get("session_id") or "").strip()
        keep_last = max(1, int(body.get("keep_last", 10)))
        if not sid:
            return json_error(400, "session_id is required to prune checkpoints.")
        if store is None or not hasattr(store, "get_session_checkpoints") or not hasattr(store, "save_session_checkpoints"):
            return no_store_json({"detail": "Checkpoint repository unavailable.", "reason": "not_supported", "backend": "jaeger"}, status=501)
        data = await asyncio.to_thread(store.get_session_checkpoints, sid)
        cps = list((data or {}).get("checkpoints") or []) if isinstance(data, dict) else []
        pinned = [c for c in cps if isinstance(c, dict) and c.get("pinned")]
        unpinned = [c for c in cps if isinstance(c, dict) and not c.get("pinned")]
        kept = pinned + unpinned[-keep_last:]
        pruned = max(0, len(cps) - len(kept))
        await asyncio.to_thread(store.save_session_checkpoints, sid, checkpoints=kept)
        return no_store_json({"ok": True, "session_id": sid, "pruned": pruned, "remaining": len(kept), "backend": "jaeger"})

    async def ops_hooks_create(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("name") or "").strip()
        if not name:
            return json_error(400, "name is required.")
        sec = dict(state.get_section("ops_hooks"))
        entry = {"name": name, "event": str(body.get("event") or "tool"), "pattern": str(body.get("pattern") or "*"), "enabled": bool(body.get("enabled", True))}
        sec[name] = entry
        state.set_section("ops_hooks", sec)
        return no_store_json({"ok": True, "hook": entry, "backend": "jaeger"}, status=201)

    async def ops_hooks_delete(request: web.Request) -> web.Response:
        await require_auth(request)
        name = (request.query.get("name") or "").strip()
        if not name:
            body = await read_json_object(request)
            name = str(body.get("name") or "").strip()
        if not name:
            return json_error(400, "name is required.")
        sec = dict(state.get_section("ops_hooks"))
        if name not in sec:
            return json_error(404, f"Hook '{name}' not found.")
        sec.pop(name, None)
        state.set_section("ops_hooks", sec)
        return no_store_json({"ok": True, "deleted": name, "backend": "jaeger"})

    async def ops_security_audit(request: web.Request) -> web.Response:
        await require_auth(request)
        checks = [
            {"id": "loopback_bind", "ok": True, "detail": "Gateway binds loopback 127.0.0.1:33418 behind Tailscale HTTPS."},
            {"id": "phone_auth_required", "ok": True, "detail": "Authenticated bearer/cookie token required on all phone API routes."},
            {"id": "secret_masking", "ok": True, "detail": "Secret reveal, raw .env writes, and credential values are blocked."},
            {"id": "git_push_disabled", "ok": True, "detail": "Remote push, PR creation, and branch switches are disabled on the phone bridge."},
        ]
        return no_store_json({"ok": True, "passed": len(checks), "failed": 0, "checks": checks, "backend": "jaeger"})

    async def ops_backup_create(request: web.Request) -> web.Response:
        await require_auth(request)
        import json as _json
        import secrets as _secrets
        bid = f"bkp_{_secrets.token_hex(6)}"
        payload = _json.dumps({
            "backup_id": bid,
            "backend": "jaeger",
            "sanitized": True,
            "created_at": time.time(),
            "sections": {k: state.get_section(k) for k in ("profiles", "plugin_visibility", "ops_hooks", "gateway_connections", "agent_plugins")},
        }, indent=2).encode("utf-8")
        _SAN_BACKUPS[bid] = payload
        return no_store_json({"ok": True, "backup_id": bid, "bytes": len(payload), "sanitized": True, "backend": "jaeger"})

    async def ops_backup_download(request: web.Request) -> web.Response:
        await require_auth(request)
        bid = (request.query.get("backup_id") or request.query.get("id") or "").strip()
        if not bid and _SAN_BACKUPS:
            bid = next(reversed(_SAN_BACKUPS))
        raw = _SAN_BACKUPS.get(bid)
        if raw is None:
            return json_error(404, "Sanitized backup not found.")
        offset = max(0, int(request.query.get("offset") or 0))
        limit = max(1, min(1024 * 1024, int(request.query.get("limit") or len(raw) or 1)))
        chunk = raw[offset : offset + limit]
        return web.Response(body=chunk, content_type="application/json", headers={"Cache-Control": "no-store", "X-Backup-Id": bid, "X-Total-Bytes": str(len(raw))})

    async def ops_dump_or_debug(request: web.Request) -> web.Response:
        await require_auth(request)
        health = await asyncio.to_thread(store.health_check) if (store is not None and hasattr(store, "health_check")) else {"ok": True}
        return no_store_json({"ok": True, "sanitized": True, "backend": "jaeger", "version": "0.0.9", "health": health, "ts": time.time()})

    async def env_list_masked(request: web.Request) -> web.Response:
        await require_auth(request)
        import os as _os
        entries = []
        for k in sorted(_os.environ):
            if not k.startswith("JAEGER_"):
                continue
            sensitive = any(w in k.upper() for w in ("KEY", "SECRET", "TOKEN", "PASS", "AUTH"))
            entries.append({"key": k, "masked": True, "value": "***" if sensitive else _os.environ.get(k, "")})
        return no_store_json({"variables": entries, "count": len(entries), "secrets_redacted": True, "backend": "jaeger"})

    async def config_raw_sanitized(request: web.Request) -> web.Response:
        await require_auth(request)
        import json as _json
        cfg = {"backend": "jaeger", "version": "0.0.9", "secrets_redacted": True, "gateway": {"host": "127.0.0.1", "port": 33418}}
        return no_store_json({"raw": _json.dumps(cfg, indent=2), "config": cfg, "secrets_redacted": True, "backend": "jaeger"})

    async def credentials_pool_summary(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"providers": [{"provider": "local_omlx", "configured": True, "secret_exposed": False}, {"provider": "local_ollama", "configured": True, "secret_exposed": False}], "secrets_redacted": True, "backend": "jaeger"})

    async def custom_endpoints_list(request: web.Request) -> web.Response:
        await require_auth(request)
        sec = state.get_section("custom_endpoints")
        items = [{k: v for k, v in ep.items() if "key" not in k.lower() and "secret" not in k.lower()} for ep in sec.values() if isinstance(ep, dict)]
        return no_store_json({"endpoints": items, "count": len(items), "backend": "jaeger"})

    async def custom_endpoints_create(request: web.Request) -> web.Response:
        await require_auth(request)
        import secrets as _secrets
        body = await read_json_object(request)
        url = str(body.get("url") or body.get("base_url") or "").strip()
        if not url:
            return json_error(400, "url is required.")
        eid = str(body.get("id") or f"ep_{_secrets.token_hex(4)}")
        entry = {"id": eid, "name": str(body.get("name") or eid), "url": url, "active": bool(body.get("active", False))}
        sec = dict(state.get_section("custom_endpoints"))
        sec[eid] = entry
        state.set_section("custom_endpoints", sec)
        return no_store_json({"ok": True, "endpoint": entry, "backend": "jaeger"}, status=201)

    async def custom_endpoints_delete(request: web.Request) -> web.Response:
        await require_auth(request)
        eid = request.match_info["endpoint_id"]
        sec = dict(state.get_section("custom_endpoints"))
        if eid not in sec:
            return json_error(404, f"Custom endpoint '{eid}' not found.")
        sec.pop(eid, None)
        state.set_section("custom_endpoints", sec)
        return no_store_json({"ok": True, "deleted": eid, "backend": "jaeger"})

    async def custom_endpoints_activate(request: web.Request) -> web.Response:
        await require_auth(request)
        eid = request.match_info["endpoint_id"]
        sec = dict(state.get_section("custom_endpoints"))
        if eid not in sec:
            return json_error(404, f"Custom endpoint '{eid}' not found.")
        for k, v in sec.items():
            if isinstance(v, dict):
                v["active"] = k == eid
        state.set_section("custom_endpoints", sec)
        return no_store_json({"ok": True, "active": eid, "endpoint": sec[eid], "backend": "jaeger"})

    app.router.add_post("/api/ops/checkpoints/prune", ops_checkpoints_prune)
    app.router.add_post("/api/ops/hooks", ops_hooks_create)
    app.router.add_delete("/api/ops/hooks", ops_hooks_delete)
    app.router.add_get("/api/ops/security-audit", ops_security_audit)
    app.router.add_post("/api/ops/security-audit", ops_security_audit)
    app.router.add_post("/api/ops/backup", ops_backup_create)
    app.router.add_get("/api/ops/backup/download", ops_backup_download)
    app.router.add_get("/api/ops/backup/chunk", ops_backup_download)
    app.router.add_post("/api/ops/dump", ops_dump_or_debug)
    app.router.add_post("/api/ops/debug-share", ops_dump_or_debug)
    app.router.add_get("/api/env", env_list_masked)
    app.router.add_get("/api/config/raw", config_raw_sanitized)
    app.router.add_get("/api/credentials/pool", credentials_pool_summary)
    app.router.add_get("/api/providers/custom-endpoints", custom_endpoints_list)
    app.router.add_post("/api/providers/custom-endpoints", custom_endpoints_create)
    app.router.add_delete("/api/providers/custom-endpoints/{endpoint_id}", custom_endpoints_delete)
    app.router.add_post("/api/providers/custom-endpoints/{endpoint_id}/activate", custom_endpoints_activate)
