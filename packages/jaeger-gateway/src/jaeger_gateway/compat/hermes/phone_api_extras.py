"""Additional Jaeger-backed Hermes phone bridge routes (UI prefs, messaging, tools, MCP, memory, git, system)."""

from __future__ import annotations

import asyncio
import hashlib
import os
import platform
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

from aiohttp import web

from .phone_api_kanban import register_phone_kanban_routes
from .phone_api_state import PhoneBridgeState, json_error, no_store_json, read_json_object

_BAD_GIT_REF_CHARS = set(" \t\n\r;|&$<>") | {chr(96)}


def _git_cmd(cwd: Path, args: list[str], timeout: float = 4.0) -> tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", "-C", str(cwd), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, "", str(exc)


def _provider_usage_summary(data: Any) -> dict[str, dict[str, Any]]:
    providers_usage: dict[str, dict[str, Any]] = {}
    for m in (data.get("models") if isinstance(data, dict) else []) or ():
        if not isinstance(m, dict):
            continue
        prov = str(m.get("provider") or "")
        u = m.get("provider_usage")
        if prov and prov not in providers_usage and isinstance(u, dict):
            providers_usage[prov] = {"label": str(m.get("provider_label") or prov), **u}
    return providers_usage


def register_phone_extra_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    workspace_root: Path,
    store: Any = None,
    tools_provider: Callable[[], Any] | None = None,
    mcp_provider: Callable[[], Any] | None = None,
    memory_store: Any = None,
    channel_hub: Any = None,
    models_provider: Callable[[], dict[str, Any]] | None = None,
    install_id: str = "",
) -> None:
    """Register Jaeger-backed routes for preferences, messaging, tools, MCP, memory, config, analytics, git, audio, system."""

    started_at = time.time()
    root = Path(workspace_root).resolve()

    async def get_ui_preferences(request: web.Request) -> web.Response:
        await require_auth(request)
        prefs = state.get_section("ui_preferences")
        return no_store_json({"values": prefs, "revision": int(prefs.get("_rev") or 0)})

    async def patch_ui_preferences(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        values = body.get("values") if isinstance(body.get("values"), dict) else body
        if not isinstance(values, dict):
            return json_error(400, "values must be an object")

        def _upd(sec: dict[str, Any]) -> dict[str, Any]:
            for k, v in values.items():
                if k == "_rev":
                    continue
                if v is None:
                    sec.pop(k, None)
                else:
                    sec[k] = v
            sec["_rev"] = int(sec.get("_rev") or 0) + 1
            return sec

        updated = state.update_section("ui_preferences", _upd)
        return no_store_json({"values": updated, "revision": int(updated.get("_rev") or 0)})

    def _platform_rows() -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        if channel_hub is not None and hasattr(channel_hub, "status"):
            raw = channel_hub.status()
            if isinstance(raw, dict):
                for pid, info in raw.items():
                    if isinstance(info, dict):
                        rows.append({
                            "id": str(pid),
                            "name": str(info.get("name") or pid),
                            "configured": bool(info.get("configured", False)),
                            "connected": bool(info.get("connected", False)),
                            "state": str(info.get("state") or ("connected" if info.get("connected") else "disconnected")),
                        })
        return rows

    async def get_messaging_platforms(request: web.Request) -> web.Response:
        await require_auth(request)
        platforms = await asyncio.to_thread(_platform_rows)
        sig = hashlib.sha256(repr(platforms).encode("utf-8")).hexdigest()[:16]
        return no_store_json({
            "signature": sig,
            "gateway_start_command": "jaeger gateway",
            "platforms": platforms,
            "available": [],
            "backend": "jaeger",
        })

    async def get_messaging_signature(request: web.Request) -> web.Response:
        await require_auth(request)
        platforms = await asyncio.to_thread(_platform_rows)
        sig = hashlib.sha256(repr(platforms).encode("utf-8")).hexdigest()[:16]
        return no_store_json({"signature": sig})

    async def get_toolsets(request: web.Request) -> web.Response:
        await require_auth(request)
        tools = await asyncio.to_thread(tools_provider) if tools_provider else []
        names = []
        for item in tools or ():
            if isinstance(item, dict) and item.get("name"):
                names.append(str(item["name"]))
            elif isinstance(item, str):
                names.append(item)
        return no_store_json({
            "toolsets": [
                {"name": "jaeger", "label": "Jaeger Built-in Tools", "enabled": True, "tools": sorted(set(names))}
            ]
        })

    async def get_mcp_servers(request: web.Request) -> web.Response:
        await require_auth(request)
        raw = await asyncio.to_thread(mcp_provider) if mcp_provider else []
        servers = raw.get("servers", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        return no_store_json({"servers": servers})

    async def get_memory(request: web.Request) -> web.Response:
        await require_auth(request)
        entries: list[dict[str, Any]] = []
        if memory_store is not None:
            for attr in ("list_memories", "list_facts", "list_entries"):
                fn = getattr(memory_store, attr, None)
                if callable(fn):
                    res = await asyncio.to_thread(fn)
                    if isinstance(res, list):
                        entries = [x for x in res if isinstance(x, dict)]
                    break
        return no_store_json({"entries": entries, "total": len(entries), "provider": "jaeger"})

    async def get_config(request: web.Request) -> web.Response:
        await require_auth(request)
        custom = state.get_section("config")
        return no_store_json({
            **custom,
            "backend": "jaeger",
            "version": "0.0.9",
            "bound_host": "127.0.0.1",
            "model": state.get_section("model_assignments").get("default", {}).get("main", {}),
            "ui_preferences": state.get_section("ui_preferences"),
        })

    async def put_config(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        blocked = ("api_key", "secret", "token", "password", "passwd", "credential")
        safe_patch = {
            k: v
            for k, v in body.items()
            if isinstance(k, str) and not any(b in k.lower() for b in blocked)
        }
        updated = state.update_section("config", lambda sec: {**sec, **safe_patch})
        return no_store_json({"ok": True, "config": updated, "backend": "jaeger"})

    async def get_config_defaults(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"backend": "jaeger", "defaults": {"bound_host": "127.0.0.1", "port": 33418}})

    async def get_config_issues(request: web.Request) -> web.Response:
        await require_auth(request)
        issues: list[dict[str, Any]] = []
        if store is not None and hasattr(store, "health_check"):
            hc = await asyncio.to_thread(store.health_check)
            if isinstance(hc, dict) and not hc.get("ok", True):
                issues.append({"code": "store_unhealthy", "severity": "error", "message": "SQLite session store reported unhealthy.", "hint": "Run `./jaeger doctor` to inspect the SQLite WAL database."})
        if models_provider is not None:
            data = await asyncio.to_thread(models_provider)
            models = data.get("models") if isinstance(data, dict) else []
            if not models:
                issues.append({"code": "no_models_available", "severity": "warning", "message": "No local or subscription models are currently discovered.", "hint": "Sign in to Codex/Grok/Antigravity CLI or start local oMLX."})
        return no_store_json({"issues": issues, "ok": not issues, "backend": "jaeger"})

    async def get_egress_status(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"ok": True, "mode": "loopback", "backend": "jaeger"})

    async def get_analytics_usage(request: web.Request) -> web.Response:
        await require_auth(request)
        sessions = 0
        messages = 0
        if store is not None and hasattr(store, "list_sessions_with_counts"):
            rows = await asyncio.to_thread(store.list_sessions_with_counts, limit=500)
            sessions = len(rows)
            messages = sum(int(r.get("message_count") or 0) for r in rows if isinstance(r, dict))
        data = await asyncio.to_thread(models_provider) if models_provider is not None else {}
        return no_store_json({
            "sessions": sessions,
            "messages": messages,
            "providers": _provider_usage_summary(data),
            "backend": "jaeger",
        })

    async def get_analytics_models(request: web.Request) -> web.Response:
        await require_auth(request)
        data = await asyncio.to_thread(models_provider) if models_provider else {}
        models = data.get("models") if isinstance(data, dict) else []
        return no_store_json({"models": models if isinstance(models, list) else [], "backend": "jaeger"})

    async def get_system_stats(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({
            "ok": True,
            "backend": "jaeger",
            "version": "0.0.9",
            "uptime_s": round(time.time() - started_at, 1),
            "pid": os.getpid(),
            "platform": platform.system(),
            "machine": platform.machine(),
        })

    async def get_host_identity(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({
            "hostname": socket.gethostname(),
            "install_id": install_id,
            "backend": "jaeger",
            "version": "0.0.9",
        })

    async def get_health_idle(request: web.Request) -> web.Response:
        await require_auth(request)
        active_runs = 0
        if store is not None and hasattr(store, "list_sessions"):
            rows = await asyncio.to_thread(store.list_sessions, limit=100)
            active_runs = sum(
                1 for r in (rows or ()) if isinstance(r, dict) and str(r.get("execution_state") or "idle") != "idle"
            )
        return no_store_json({"idle": active_runs == 0, "active_runs": active_runs, "backend": "jaeger"})

    app.router.add_get("/api/ui-preferences", get_ui_preferences)
    app.router.add_patch("/api/ui-preferences", patch_ui_preferences)
    app.router.add_get("/api/messaging/platforms", get_messaging_platforms)
    app.router.add_get("/api/messaging/platforms/signature", get_messaging_signature)
    app.router.add_get("/api/tools/toolsets", get_toolsets)
    app.router.add_get("/api/mcp/servers", get_mcp_servers)
    app.router.add_get("/api/memory", get_memory)
    app.router.add_get("/api/config", get_config)
    app.router.add_put("/api/config", put_config)
    app.router.add_get("/api/config/defaults", get_config_defaults)
    app.router.add_get("/api/config/issues", get_config_issues)
    app.router.add_get("/api/egress/status", get_egress_status)
    app.router.add_get("/api/analytics/usage", get_analytics_usage)
    app.router.add_get("/api/analytics/models", get_analytics_models)
    app.router.add_get("/api/system/stats", get_system_stats)
    app.router.add_get("/api/host/identity", get_host_identity)
    app.router.add_get("/api/health/idle", get_health_idle)
    _register_git_extra_routes(app, require_auth=require_auth, root=root)
    register_phone_kanban_routes(app, require_auth=require_auth, state_dir=state.state_dir, models_provider=models_provider)


def _register_git_extra_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    root: Path,
) -> None:
    async def git_branches(request: web.Request) -> web.Response:
        await require_auth(request)
        rc, out, err = await asyncio.to_thread(_git_cmd, root, ["branch", "--format=%(refname:short)"])
        if rc != 0:
            return json_error(400, err.strip() or "Not a git repository")
        rc2, cur, _ = await asyncio.to_thread(_git_cmd, root, ["rev-parse", "--abbrev-ref", "HEAD"])
        branches = [b.strip() for b in out.splitlines() if b.strip()]
        return no_store_json({"current": cur.strip() if rc2 == 0 else "", "branches": branches})

    async def git_rev_parse(request: web.Request) -> web.Response:
        await require_auth(request)
        ref = str(request.query.get("ref") or "HEAD").strip()
        if any(c in _BAD_GIT_REF_CHARS for c in ref) or ref.startswith("-"):
            return json_error(400, "Invalid git ref")
        rc, out, err = await asyncio.to_thread(_git_cmd, root, ["rev-parse", ref])
        if rc != 0:
            return json_error(404, err.strip() or "Ref not found")
        return no_store_json({"ref": ref, "sha": out.strip()})

    async def git_review_list(request: web.Request) -> web.Response:
        await require_auth(request)
        rc, out, err = await asyncio.to_thread(_git_cmd, root, ["status", "--porcelain"])
        if rc != 0:
            return json_error(400, err.strip() or "Not a git repository")
        files = []
        for line in out.splitlines():
            if len(line) >= 4:
                files.append({"status": line[:2].strip(), "path": line[3:]})
        return no_store_json({"files": files})

    async def git_file_diff(request: web.Request) -> web.Response:
        await require_auth(request)
        rel = str(request.query.get("path") or "").strip()
        if not rel or rel.startswith("-") or ".." in Path(rel).parts:
            return json_error(400, "Invalid file path")
        rc, out, err = await asyncio.to_thread(_git_cmd, root, ["diff", "--", rel])
        if rc != 0:
            return json_error(400, err.strip() or "Could not compute diff")
        return no_store_json({"path": rel, "diff": out})

    app.router.add_get("/api/git/branches", git_branches)
    app.router.add_get("/api/git/base-branches", git_branches)
    app.router.add_get("/api/git/review/rev-parse", git_rev_parse)
    app.router.add_get("/api/git/review/list", git_review_list)
    app.router.add_get("/api/git/file-diff", git_file_diff)
