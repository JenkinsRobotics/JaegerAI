"""Jaeger-backed gateway controls, desktop/agent plugins, webapp tickets, SSE events, and messaging setup."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import socket
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable

from aiohttp import web

from .phone_api_state import PhoneBridgeState, json_error, no_store_json, read_json_object

_TICKETS: dict[str, dict[str, Any]] = {}
_DRAIN_STATE: dict[str, Any] = {"draining": False, "updated_at": 0.0}


def _default_connection() -> dict[str, Any]:
    return {
        "id": "jaeger-local",
        "name": "Jaeger Local Gateway",
        "url": "http://127.0.0.1:33418",
        "primary": True,
        "backend": "jaeger",
        "last_used_at": time.time(),
    }


def _loopback_probe(raw_url: str) -> tuple[bool, str]:
    parsed = urllib.parse.urlparse(raw_url)
    host = (parsed.hostname or "").lower()
    if host not in ("127.0.0.1", "localhost", "::1"):
        return False, "Only loopback gateway connections can be probed from the phone bridge."
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=1.5):
            return True, f"TCP reachable at {host}:{port}"
    except OSError as exc:
        return False, f"Unreachable at {host}:{port}: {exc}"


def register_phone_gateway_desktop_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    workspace_root: Path | None,
    channel_hub: Any = None,
    gateway_restarter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> None:
    """Register Jaeger gateway control, desktop plugin, webapp ticket, and messaging setup routes."""
    plugins_dir = (Path.home() / ".jaeger" / "plugins") if workspace_root is None else (workspace_root / "plugins")
    _register_gateway_routes(app, require_auth=require_auth, state=state, gateway_restarter=gateway_restarter)
    _register_desktop_webapp_routes(app, require_auth=require_auth, state=state, plugins_dir=plugins_dir)
    _register_messaging_setup_routes(app, require_auth=require_auth, state=state, channel_hub=channel_hub)


def _register_gateway_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    gateway_restarter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> None:
    def _conns() -> dict[str, dict[str, Any]]:
        sec = dict(state.get_section("gateway_connections"))
        if not sec:
            sec = {"jaeger-local": _default_connection()}
        return sec

    async def list_conns(request: web.Request) -> web.Response:
        await require_auth(request)
        items = list(_conns().values())
        return no_store_json({"connections": items, "count": len(items), "backend": "jaeger"})

    async def create_conn(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        url = str(body.get("url") or "").strip()
        if not url:
            return json_error(400, "url is required.")
        cid = str(body.get("id") or f"conn_{secrets.token_hex(4)}")
        entry = {
            "id": cid,
            "name": str(body.get("name") or cid),
            "url": url,
            "primary": bool(body.get("primary", False)),
            "backend": "jaeger",
            "last_used_at": time.time(),
        }
        sec = _conns()
        sec[cid] = entry
        state.set_section("gateway_connections", sec)
        return no_store_json({"ok": True, "connection": entry}, status=201)

    async def get_conn(request: web.Request) -> web.Response:
        await require_auth(request)
        cid = request.match_info["connection_id"]
        entry = _conns().get(cid)
        if not entry:
            return json_error(404, f"Connection '{cid}' not found.")
        return no_store_json({"connection": entry, **entry})

    async def delete_conn(request: web.Request) -> web.Response:
        await require_auth(request)
        cid = request.match_info["connection_id"]
        if cid == "jaeger-local":
            return json_error(400, "Cannot delete the default Jaeger local gateway connection.")
        sec = _conns()
        if cid not in sec:
            return json_error(404, f"Connection '{cid}' not found.")
        sec.pop(cid, None)
        state.set_section("gateway_connections", sec)
        return no_store_json({"ok": True, "deleted": cid})

    async def set_primary(request: web.Request) -> web.Response:
        await require_auth(request)
        cid = request.match_info["connection_id"]
        sec = _conns()
        if cid not in sec:
            return json_error(404, f"Connection '{cid}' not found.")
        for k, v in sec.items():
            v["primary"] = k == cid
            if k == cid:
                v["last_used_at"] = time.time()
        state.set_section("gateway_connections", sec)
        return no_store_json({"ok": True, "primary": cid, "connection": sec[cid]})

    async def test_conn(request: web.Request) -> web.Response:
        await require_auth(request)
        cid = request.match_info["connection_id"]
        entry = _conns().get(cid)
        if not entry:
            return json_error(404, f"Connection '{cid}' not found.")
        ok, detail = await asyncio.to_thread(_loopback_probe, str(entry.get("url") or ""))
        return no_store_json({"ok": ok, "reachable": ok, "id": cid, "detail": detail}, status=200 if ok else 503)

    async def last_used(request: web.Request) -> web.Response:
        await require_auth(request)
        if request.method == "POST":
            body = await read_json_object(request)
            cid = str(body.get("connection_id") or body.get("id") or "jaeger-local").strip()
            sec = _conns()
            if cid not in sec:
                return json_error(404, f"Connection '{cid}' not found.")
            sec[cid]["last_used_at"] = time.time()
            state.set_section("gateway_connections", sec)
            return no_store_json({"ok": True, "connection": sec[cid], "backend": "jaeger"})
        items = sorted(_conns().values(), key=lambda x: float(x.get("last_used_at") or 0), reverse=True)
        return no_store_json({"connection": items[0] if items else _default_connection(), "backend": "jaeger"})

    async def get_launch_mode(request: web.Request) -> web.Response:
        await require_auth(request)
        mode = str(state.get_section("gateway_settings").get("launch_mode") or "local")
        return no_store_json({"launch_mode": mode, "backend": "jaeger"})

    async def put_launch_mode(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        mode = str(body.get("launch_mode") or body.get("mode") or "").strip()
        if mode not in ("local", "remote", "auto"):
            return json_error(400, "launch_mode must be 'local', 'remote', or 'auto'.")
        sec = dict(state.get_section("gateway_settings"))
        sec["launch_mode"] = mode
        state.set_section("gateway_settings", sec)
        return no_store_json({"ok": True, "launch_mode": mode, "backend": "jaeger"})

    async def gw_drain(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        _DRAIN_STATE["draining"] = bool(body.get("draining", True))
        _DRAIN_STATE["updated_at"] = time.time()
        return no_store_json({"ok": True, **_DRAIN_STATE, "backend": "jaeger"})

    async def gw_lifecycle(request: web.Request) -> web.Response:
        await require_auth(request)
        action = request.path.rsplit("/", 1)[-1]
        if action == "start":
            return no_store_json({"ok": True, "state": "running", "already_running": True, "backend": "jaeger"})
        if action == "stop":
            return no_store_json(
                {
                    "ok": False,
                    "policy_blocked": True,
                    "detail": "Jaeger gateway is supervised by launchd KeepAlive and cannot be stopped from the phone HTTP API.",
                    "reason": "supervised_service_protected",
                    "backend": "jaeger",
                },
                status=403,
            )
        raw_body = await request.read()
        body: dict[str, Any] = {}
        if raw_body.strip():
            try:
                parsed = json.loads(raw_body.decode("utf-8"))
                if isinstance(parsed, dict):
                    body = parsed
            except (UnicodeDecodeError, ValueError):
                return json_error(400, "Invalid JSON payload.")
        dry_run = bool(body.get("dry_run", False))
        if not dry_run and os.environ.get("JAEGER_PHONE_ALLOW_LIFECYCLE") != "1":
            return no_store_json(
                {
                    "detail": "Gateway restart from the phone bridge requires dry_run=true or JAEGER_PHONE_ALLOW_LIFECYCLE=1.",
                    "reason": "lifecycle_guard",
                    "backend": "jaeger",
                },
                status=403,
            )
        if gateway_restarter is None:
            return no_store_json(
                {"detail": "Jaeger gateway_restarter service is unavailable.", "reason": "not_supported", "backend": "jaeger"},
                status=501,
            )
        res = await asyncio.to_thread(gateway_restarter, {"reason": "phone_requested", "dry_run": dry_run})
        ok = bool((res or {}).get("ok", False)) if isinstance(res, dict) else False
        return no_store_json({"ok": ok, "action": "restart", "dry_run": dry_run, "result": res, "backend": "jaeger"}, status=200 if ok else 503)

    async def gw_migrate_info(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({
            "backend": "jaeger",
            "architecture": "modular-standalone",
            "storage": "sqlite",
            "migration_required": False,
            "steps": [],
            "draining": _DRAIN_STATE["draining"],
        })

    app.router.add_get("/api/gateway-connections", list_conns)
    app.router.add_post("/api/gateway-connections", create_conn)
    app.router.add_get("/api/gateway-connections/last-used", last_used)
    app.router.add_post("/api/gateway-connections/last-used", last_used)
    app.router.add_get("/api/gateway-connections/launch-mode", get_launch_mode)
    app.router.add_put("/api/gateway-connections/launch-mode", put_launch_mode)
    app.router.add_post("/api/gateway-connections/launch-mode", put_launch_mode)
    app.router.add_get("/api/gateway-connections/{connection_id}", get_conn)
    app.router.add_delete("/api/gateway-connections/{connection_id}", delete_conn)
    app.router.add_post("/api/gateway-connections/{connection_id}/primary", set_primary)
    app.router.add_post("/api/gateway-connections/{connection_id}/test", test_conn)
    app.router.add_post("/api/gateway/drain", gw_drain)
    app.router.add_post("/api/gateway/start", gw_lifecycle)
    app.router.add_post("/api/gateway/stop", gw_lifecycle)
    app.router.add_post("/api/gateway/restart", gw_lifecycle)
    app.router.add_get("/api/gateway/migrate/plan", gw_migrate_info)
    app.router.add_get("/api/gateway/migrate/backends/plan", gw_migrate_info)
    app.router.add_get("/api/gateway/migrate/backends/status", gw_migrate_info)


def _register_desktop_webapp_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    plugins_dir: Path,
) -> None:
    def _scan_plugins() -> list[dict[str, Any]]:
        if not plugins_dir.is_dir():
            return []
        out: list[dict[str, Any]] = []
        for entry in sorted(plugins_dir.iterdir()):
            if entry.name.startswith("."):
                continue
            out.append({
                "name": entry.name,
                "path": str(entry),
                "is_dir": entry.is_dir(),
                "enabled": True,
                "backend": "jaeger",
            })
        return out

    async def dp_root(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"root": str(plugins_dir), "exists": plugins_dir.is_dir(), "backend": "jaeger"})

    async def dp_list(request: web.Request) -> web.Response:
        await require_auth(request)
        items = await asyncio.to_thread(_scan_plugins)
        return no_store_json({"plugins": items, "count": len(items), "root": str(plugins_dir), "backend": "jaeger"})

    async def dp_read(request: web.Request) -> web.Response:
        await require_auth(request)
        rel = (request.query.get("path") or request.query.get("name") or "").strip()
        if not rel:
            return json_error(400, "path is required.")
        base = plugins_dir.resolve()
        target = (base / rel).resolve()
        if target != base and base not in target.parents:
            return json_error(403, "Path outside plugins root is forbidden.")
        if not target.is_file():
            return json_error(404, "Plugin file not found.")
        text = await asyncio.to_thread(target.read_text, encoding="utf-8", errors="replace")
        return no_store_json({"path": rel, "content": text, "backend": "jaeger"})

    async def dp_reconcile(request: web.Request) -> web.Response:
        await require_auth(request)
        items = await asyncio.to_thread(_scan_plugins)
        reg = dict(state.get_section("agent_plugins"))
        for item in items:
            reg.setdefault(item["name"], {"name": item["name"], "enabled": True, "installed": True, "source": "jaeger_local"})
        state.set_section("agent_plugins", reg)
        return no_store_json({"ok": True, "reconciled": len(items), "plugins": list(reg.values()), "backend": "jaeger"})

    async def ap_get(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        entry = state.get_section("agent_plugins").get(name)
        if not entry:
            return json_error(404, f"Agent plugin '{name}' not found.")
        return no_store_json({"plugin": entry, **entry})

    async def ap_delete(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        reg = dict(state.get_section("agent_plugins"))
        if name not in reg:
            return json_error(404, f"Agent plugin '{name}' not found.")
        reg.pop(name, None)
        state.set_section("agent_plugins", reg)
        return no_store_json({"ok": True, "deleted": name, "backend": "jaeger"})

    async def ap_install(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("name") or body.get("id") or "").strip()
        if not name:
            return json_error(400, "name is required.")
        reg = dict(state.get_section("agent_plugins"))
        entry = {"name": name, "enabled": True, "installed": True, "version": str(body.get("version") or "local"), "updated_at": time.time()}
        reg[name] = entry
        state.set_section("agent_plugins", reg)
        return no_store_json({"ok": True, "plugin": entry}, status=201)

    async def ap_toggle(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        action = request.path.rsplit("/", 1)[-1]
        reg = dict(state.get_section("agent_plugins"))
        entry = dict(reg.get(name) or {"name": name, "installed": True})
        if action == "enable":
            entry["enabled"] = True
        elif action == "disable":
            entry["enabled"] = False
        elif action == "update":
            entry["updated_at"] = time.time()
        reg[name] = entry
        state.set_section("agent_plugins", reg)
        return no_store_json({"ok": True, "plugin": entry})

    async def ap_activate_or_update_all(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        reg = dict(state.get_section("agent_plugins"))
        if request.path.endswith("/activate"):
            name = str(body.get("name") or "").strip()
            if not name:
                return json_error(400, "name is required.")
            entry = dict(reg.get(name) or {"name": name, "installed": True})
            entry["enabled"] = True
            entry["active"] = True
            reg[name] = entry
            state.set_section("agent_plugins", reg)
            return no_store_json({"ok": True, "plugin": entry})
        now = time.time()
        for v in reg.values():
            v["updated_at"] = now
        state.set_section("agent_plugins", reg)
        return no_store_json({"ok": True, "updated": len(reg), "plugins": list(reg.values())})

    async def webapp_ticket(request: web.Request) -> web.Response:
        await require_auth(request)
        kind = "socket" if "socket-ticket" in request.path else "window"
        tok = secrets.token_urlsafe(24)
        _TICKETS[tok] = {"kind": kind, "expires_at": time.time() + 120.0}
        return no_store_json({"ok": True, "ticket": tok, "kind": kind, "expires_in": 120, "backend": "jaeger"})

    async def webapp_status(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"running": True, "enabled": True, "port": 33418, "backend": "jaeger"})

    async def webapp_access_control(request: web.Request) -> web.Response:
        await require_auth(request)
        action = request.path.rsplit("/", 1)[-1]
        if action == "stop":
            return no_store_json(
                {
                    "ok": False,
                    "policy_blocked": True,
                    "reason": "supervised_service_protected",
                    "detail": "Nexus WebUI is served inline by the supervised Jaeger Gateway and cannot be stopped from the phone API.",
                    "backend": "jaeger",
                },
                status=403,
            )
        return no_store_json({
            "ok": True,
            "action": action,
            "running": True,
            "enabled": True,
            "ui": "nexus",
            "url": "/",
            "port": 33418,
            "managed_by": "jaeger_gateway",
            "backend": "jaeger",
        })

    async def webapp_launch_or_window(request: web.Request) -> web.Response:
        await require_auth(request)
        if request.method == "POST" and request.path.endswith("/window-session"):
            tok = secrets.token_urlsafe(24)
            _TICKETS[tok] = {"kind": "window_session", "expires_at": time.time() + 120.0}
            return no_store_json({
                "ok": True,
                "ticket": tok,
                "url": f"/?window_ticket={tok}",
                "ui": "nexus",
                "expires_in": 120,
                "backend": "jaeger",
            })
        return no_store_json({
            "ok": True,
            "running": True,
            "ui": "nexus",
            "url": "/",
            "port": 33418,
            "backend": "jaeger",
        })

    async def sse_events(request: web.Request) -> web.StreamResponse:
        await require_auth(request)
        resp = web.StreamResponse(
            status=200,
            headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "Connection": "keep-alive"},
        )
        await resp.prepare(request)
        payload = json.dumps({"type": "connected", "backend": "jaeger", "ts": time.time()})
        await resp.write(f"event: status\ndata: {payload}\n\n".encode("utf-8"))
        if request.query.get("once") == "1":
            await resp.write_eof()
        return resp

    async def pub_meta(request: web.Request) -> web.Response:
        return no_store_json({"service": "jaeger-gateway", "version": "0.0.9", "backend": "jaeger"})

    app.router.add_get("/api/desktop-plugins/root", dp_root)
    app.router.add_get("/api/desktop-plugins/list", dp_list)
    app.router.add_get("/api/desktop-plugins/read", dp_read)
    app.router.add_post("/api/desktop-plugins/adopt", dp_reconcile)
    app.router.add_post("/api/desktop-plugins/reconcile", dp_reconcile)
    app.router.add_post("/api/dashboard/agent-plugins/activate", ap_activate_or_update_all)
    app.router.add_post("/api/dashboard/agent-plugins/install", ap_install)
    app.router.add_post("/api/dashboard/agent-plugins/update-all", ap_activate_or_update_all)
    app.router.add_get("/api/dashboard/agent-plugins/{name:.+}", ap_get)
    app.router.add_delete("/api/dashboard/agent-plugins/{name:.+}", ap_delete)
    app.router.add_post("/api/dashboard/agent-plugins/{name:.+}/enable", ap_toggle)
    app.router.add_post("/api/dashboard/agent-plugins/{name:.+}/disable", ap_toggle)
    app.router.add_post("/api/dashboard/agent-plugins/{name:.+}/update", ap_toggle)
    app.router.add_post("/api/webapp/socket-ticket", webapp_ticket)
    app.router.add_post("/api/webapp/window-ticket", webapp_ticket)
    app.router.add_get("/api/webapp-access/status", webapp_status)
    app.router.add_post("/api/webapp-access/start", webapp_access_control)
    app.router.add_post("/api/webapp-access/stop", webapp_access_control)
    app.router.add_post("/api/webapp-access/restart", webapp_access_control)
    app.router.add_get("/webapp/launch", webapp_launch_or_window)
    app.router.add_get("/webapp/window", webapp_launch_or_window)
    app.router.add_post("/webapp/window-session", webapp_launch_or_window)
    app.router.add_get("/api/events", sse_events)
    app.router.add_get("/api/pub", pub_meta)


def _register_messaging_setup_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    channel_hub: Any,
) -> None:
    async def catalog_install(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"].strip().lower()
        hub_status = channel_hub.status() if (channel_hub is not None and hasattr(channel_hub, "status")) else {}
        from jaeger_channels.relay import SUPPORTED_CHANNELS

        if not isinstance(hub_status, dict):
            hub_status = {}
        adapters = hub_status.get("adapters", {})
        details = {str(k).lower(): v for k, v in adapters.items()} if isinstance(adapters, dict) else {}
        registered_names = set(details)
        for names in (adapters, hub_status.get("configured_adapters")):
            if isinstance(names, (list, tuple)):
                registered_names.update(x.lower() for x in names if isinstance(x, str))
        registered = sorted(registered_names)
        supported = hub_status.get("supported_channels")
        if not isinstance(supported, (list, tuple)):
            supported = SUPPORTED_CHANNELS
        # WhatsApp has a separate onboarding route even without a relay adapter.
        if name not in supported and name not in registered_names and name != "whatsapp":
            return json_error(404, "Unknown messaging channel.")
        detail = details.get(name)
        live_connected = isinstance(detail, dict) and detail.get("connected") is True
        entry = {
            "id": name,
            "name": name,
            "installed": True,
            "enabled": True,
            "live_connected": live_connected,
            "installed_at": time.time(),
        }
        state.update_section("messaging_platforms", lambda sec: {**sec, name: {**sec.get(name, {}), **entry}})
        return no_store_json({
            "ok": True,
            "installed": True,
            "adapter": name,
            "live_connected": live_connected,
            "registered_adapters": registered,
            "hub": hub_status,
            "backend": "jaeger",
        })

    async def relay_status(request: web.Request) -> web.Response:
        await require_auth(request)
        links = dict(state.get_section("messaging_relay_links"))
        hub_status = channel_hub.status() if channel_hub and hasattr(channel_hub, "status") else {}
        return no_store_json({"ok": True, "links": list(links.values()), "hub": hub_status, "backend": "jaeger"})

    async def relay_create_link(request: web.Request) -> web.Response:
        await require_auth(request)
        platform = request.match_info["platform"]
        code = secrets.token_hex(4).upper()
        links = dict(state.get_section("messaging_relay_links"))
        entry = {"code": code, "platform": platform, "status": "pending", "created_at": time.time()}
        links[code] = entry
        state.set_section("messaging_relay_links", links)
        return no_store_json({"ok": True, **entry, "backend": "jaeger"})

    async def relay_get_code(request: web.Request) -> web.Response:
        await require_auth(request)
        code = request.match_info["code"]
        entry = state.get_section("messaging_relay_links").get(code)
        if not entry:
            return json_error(404, f"Relay code '{code}' not found.")
        return no_store_json({"ok": True, **entry, "backend": "jaeger"})

    async def relay_redeem_code(request: web.Request) -> web.Response:
        await require_auth(request)
        code = request.match_info["code"]
        links = dict(state.get_section("messaging_relay_links"))
        entry = links.get(code)
        if not entry:
            return json_error(404, f"Relay code '{code}' not found.")
        entry["status"] = "linked"
        entry["linked_at"] = time.time()
        links[code] = entry
        state.set_section("messaging_relay_links", links)
        return no_store_json({"ok": True, **entry, "backend": "jaeger"})

    async def relay_unlink(request: web.Request) -> web.Response:
        await require_auth(request)
        platform = request.match_info["platform"]
        uid = request.match_info["platform_user_id"]
        links = dict(state.get_section("messaging_relay_links"))
        removed = 0
        for k in list(links.keys()):
            v = links[k]
            if v.get("platform") == platform and (v.get("platform_user_id") == uid or k == uid):
                links.pop(k, None)
                removed += 1
        state.set_section("messaging_relay_links", links)
        return no_store_json({"ok": True, "removed": removed, "platform": platform, "platform_user_id": uid})

    async def onboarding_start(request: web.Request) -> web.Response:
        await require_auth(request)
        platform = "telegram" if "/telegram/" in request.path else "whatsapp"
        pid = f"{platform[:2]}_{secrets.token_hex(6)}"
        sec = dict(state.get_section("messaging_onboarding"))
        entry = {"pairing_id": pid, "platform": platform, "status": "awaiting_confirmation", "created_at": time.time()}
        sec[pid] = entry
        state.set_section("messaging_onboarding", sec)
        return no_store_json({"ok": True, **entry, "backend": "jaeger"})

    async def onboarding_get(request: web.Request) -> web.Response:
        await require_auth(request)
        pid = request.match_info["pairing_id"]
        entry = state.get_section("messaging_onboarding").get(pid)
        if not entry:
            return json_error(404, f"Onboarding session '{pid}' not found.")
        return no_store_json({"ok": True, **entry, "backend": "jaeger"})

    async def onboarding_apply(request: web.Request) -> web.Response:
        await require_auth(request)
        pid = request.match_info["pairing_id"]
        body = await read_json_object(request)
        sec = dict(state.get_section("messaging_onboarding"))
        entry = sec.get(pid)
        if not entry:
            return json_error(404, f"Onboarding session '{pid}' not found.")
        safe_meta = {k: v for k, v in body.items() if not any(s in k.lower() for s in ("token", "secret", "key", "password"))}
        entry["status"] = "applied"
        entry["applied_at"] = time.time()
        entry["settings"] = safe_meta
        sec[pid] = entry
        state.set_section("messaging_onboarding", sec)
        return no_store_json({"ok": True, **entry, "backend": "jaeger"})

    async def onboarding_delete(request: web.Request) -> web.Response:
        await require_auth(request)
        pid = request.match_info["pairing_id"]
        sec = dict(state.get_section("messaging_onboarding"))
        if pid not in sec:
            return json_error(404, f"Onboarding session '{pid}' not found.")
        sec.pop(pid, None)
        state.set_section("messaging_onboarding", sec)
        return no_store_json({"ok": True, "deleted": pid, "backend": "jaeger"})

    app.router.add_post("/api/messaging/catalog/{name}/install", catalog_install)
    app.router.add_get("/api/messaging/relay", relay_status)
    app.router.add_post("/api/messaging/relay/{platform}/link", relay_create_link)
    app.router.add_get("/api/messaging/relay/link/{code}", relay_get_code)
    app.router.add_post("/api/messaging/relay/link/{code}", relay_redeem_code)
    app.router.add_delete("/api/messaging/relay/{platform}/accounts/{platform_user_id}", relay_unlink)
    app.router.add_post("/api/messaging/telegram/onboarding/start", onboarding_start)
    app.router.add_get("/api/messaging/telegram/onboarding/{pairing_id}", onboarding_get)
    app.router.add_delete("/api/messaging/telegram/onboarding/{pairing_id}", onboarding_delete)
    app.router.add_post("/api/messaging/telegram/onboarding/{pairing_id}/apply", onboarding_apply)
    app.router.add_post("/api/messaging/whatsapp/onboarding/start", onboarding_start)
    app.router.add_get("/api/messaging/whatsapp/onboarding/{pairing_id}", onboarding_get)
    app.router.add_delete("/api/messaging/whatsapp/onboarding/{pairing_id}", onboarding_delete)
    app.router.add_post("/api/messaging/whatsapp/onboarding/{pairing_id}/apply", onboarding_apply)
