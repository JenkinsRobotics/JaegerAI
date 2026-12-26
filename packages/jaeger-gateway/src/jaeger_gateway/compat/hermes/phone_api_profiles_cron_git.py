"""Jaeger-backed extended profile, cron, plugins, skills hub, webhooks, pairing, messaging, and git routes."""

from __future__ import annotations

import asyncio
from pathlib import Path
import json
import re
import time
import uuid
from typing import Any, Callable

from aiohttp import web

from .phone_api_state import PhoneBridgeState, json_error, no_store_json, read_json_object

_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")


def register_phone_profiles_cron_git_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    store: Any = None,
    channel_hub: Any = None,
    workspace_root: Path | None = None,
) -> None:
    """Register extended profile management, cron drafts/fire, webhooks, pairing, plugins, skills hub, and git guard routes."""

    async def create_profile(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("name") or "").strip()
        if not name or _SAFE_NAME.fullmatch(name) is None or ".." in name:
            return json_error(400, "Valid profile name is required.")
        if name == "default" or name in state.get_section("custom_profiles"):
            return json_error(409, f"Profile '{name}' already exists.")
        entry = {
            "id": name,
            "name": name,
            "display_name": str(body.get("display_name") or name).strip()[:80],
            "description": str(body.get("description") or "").strip()[:500],
            "source": "jaeger",
        }
        state.update_section("custom_profiles", lambda sec: {**sec, name: entry})
        return no_store_json({"ok": True, "profile": entry}, status=201)

    async def rename_profile(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        custom = state.get_section("custom_profiles")
        if name not in custom:
            return json_error(403, f"Built-in or unknown profile '{name}' cannot be renamed.")
        body = await read_json_object(request)
        new_name = str(body.get("name") or body.get("display_name") or "").strip()
        if not new_name or _SAFE_NAME.fullmatch(new_name) is None or new_name in custom or new_name == "default":
            return json_error(400, "Invalid or conflicting target profile name.")
        row = dict(custom[name])
        row["id"] = new_name
        row["name"] = new_name
        row["display_name"] = str(body.get("display_name") or new_name).strip()[:80]
        state.update_section("custom_profiles", lambda sec: {**{k: v for k, v in sec.items() if k != name}, new_name: row})
        return no_store_json({"ok": True, "profile": row})

    async def delete_profile(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        custom = state.get_section("custom_profiles")
        if name not in custom:
            return json_error(403, f"Built-in or unknown profile '{name}' cannot be deleted.")
        state.update_section("custom_profiles", lambda sec: {k: v for k, v in sec.items() if k != name})
        return no_store_json({"ok": True, "deleted": name})

    async def profile_describe_auto(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        desc = str(state.get_section("profile_descriptions").get(name) or f"Jaeger {name} profile")
        return no_store_json({"profile": name, "description": desc})

    async def profile_desktop_overlay(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"profile": request.match_info["name"], "overlay": None})

    async def profile_export(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        payload = {
            "name": name,
            "description": state.get_section("profile_descriptions").get(name, ""),
            "soul": state.get_section("profile_souls").get(name, ""),
            "model": (state.get_section("model_assignments").get(name) or {}).get("main", {}),
            "backend": "jaeger",
        }
        return web.Response(
            text=json.dumps(payload, indent=2),
            content_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{name}-profile.json"', "Cache-Control": "no-store"},
        )

    async def profile_setup_command(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"command": "jaeger gateway", "profile": request.match_info["name"]})

    async def profile_open_terminal(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json(
            {
                "ok": False,
                "policy_blocked": True,
                "reason": "local_mac_gui_blocked",
                "detail": "Opening a desktop Terminal.app window is blocked from the Jaeger phone bridge; use WebUI Workbench or WS /api/pty instead.",
                "backend": "jaeger",
            },
            status=403,
        )

    async def profile_sessions_prs(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"pull_requests": [], "backend": "jaeger"})

    async def cron_paused_draft(request: web.Request) -> web.Response:
        await require_auth(request)
        draft_id = request.match_info["draft_id"]
        if request.method == "GET":
            return no_store_json({"draft_id": draft_id, "profile": "default", "backend": "jaeger"})
        body = await read_json_object(request)
        jid = f"paused_{draft_id}"
        rec = {
            "job_id": jid,
            "prompt": str(body.get("prompt") or ""),
            "status": "paused",
            "created_at": time.time(),
            "metadata": {"name": str(body.get("name") or draft_id), "paused": True, "profile": str(body.get("profile") or "default")},
        }
        state.update_section("cron_jobs", lambda sec: {**sec, jid: rec})
        return no_store_json({"ok": True, "id": jid, "paused": True}, status=201)

    async def cron_blueprints_instantiate(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        bp_id = str(body.get("blueprint_id") or body.get("id") or "").strip()
        catalog = {
            "daily-summary": {
                "name": "Daily Summary",
                "interval_seconds": 86400,
                "prompt": "Provide a concise daily summary of active tasks and recent updates.",
            },
            "weekly-maintenance": {
                "name": "Weekly Maintenance Check",
                "interval_seconds": 604800,
                "prompt": "Check repository status, health checks, and open maintenance items.",
            },
        }
        bp = catalog.get(bp_id)
        if bp is None:
            return json_error(404, f"Cron blueprint '{bp_id}' not found on Jaeger.")
        if store is None or not hasattr(store, "create_scheduled_job"):
            return no_store_json(
                {"detail": "Jaeger scheduler store is unavailable to instantiate cron blueprints.", "reason": "not_supported", "backend": "jaeger"},
                status=501,
            )
        now = time.time()
        interval = int(body.get("interval_seconds") or bp["interval_seconds"])
        created = await asyncio.to_thread(
            store.create_scheduled_job,
            session_id=str(body.get("session_id") or getattr(store, "dispatch_id", "sess_jaeger_chat")),
            prompt=str(body.get("prompt") or bp["prompt"]),
            due_at=now + interval,
            recurrence={"interval_s": interval},
            metadata={"blueprint_id": bp_id, "name": str(body.get("name") or bp["name"]), "source": "phone_cron_blueprint"},
        )
        jid = str(created.get("job_id") or created.get("id") or "")
        return no_store_json({"ok": True, "blueprint_id": bp_id, "job_id": jid, "job": created, "backend": "jaeger"}, status=201)

    async def cron_fire(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        jid = str(body.get("job_id") or body.get("id") or "").strip()
        if not jid:
            return json_error(400, "job_id is required.")
        if store is None or not hasattr(store, "get_scheduled_job") or not hasattr(store, "create_scheduled_job"):
            return no_store_json(
                {"detail": "Jaeger scheduler store is unavailable to fire cron jobs.", "reason": "not_supported", "backend": "jaeger"},
                status=501,
            )
        row = await asyncio.to_thread(store.get_scheduled_job, jid)
        if not isinstance(row, dict):
            return json_error(404, f"Cron job '{jid}' not found.")
        now = time.time()
        created = await asyncio.to_thread(
            store.create_scheduled_job,
            session_id=str(row.get("session_id") or getattr(store, "dispatch_id", "sess_jaeger_chat")),
            prompt=str(row.get("prompt") or ""),
            due_at=now,
            recurrence=None,
            metadata={"one_shot_trigger": True, "triggered_from": jid, "source": "phone_cron_fire"},
        )
        return no_store_json({
            "ok": True,
            "job_id": jid,
            "run_job_id": str(created.get("job_id") or created.get("id") or ""),
            "due_at": created.get("due_at", now),
        })

    app.router.add_post("/api/profiles", create_profile)
    app.router.add_patch("/api/profiles/{name}", rename_profile)
    app.router.add_delete("/api/profiles/{name}", delete_profile)
    app.router.add_post("/api/profiles/{name}/describe-auto", profile_describe_auto)
    app.router.add_get("/api/profiles/{name}/desktop-overlay", profile_desktop_overlay)
    app.router.add_post("/api/profiles/{name}/export", profile_export)
    app.router.add_post("/api/profiles/{name}/export/download", profile_export)
    app.router.add_get("/api/profiles/{name}/setup-command", profile_setup_command)
    app.router.add_post("/api/profiles/{name}/open-terminal", profile_open_terminal)
    app.router.add_post("/api/profiles/sessions/pull-requests", profile_sessions_prs)

    app.router.add_route("GET", "/api/cron/jobs/paused/{draft_id}", cron_paused_draft)
    app.router.add_route("POST", "/api/cron/jobs/paused/{draft_id}", cron_paused_draft)
    app.router.add_post("/api/cron/blueprints/instantiate", cron_blueprints_instantiate)
    app.router.add_post("/api/cron/fire", cron_fire)

    _register_dashboard_plugins_skills_routes(
        app, require_auth=require_auth, state=state, workspace_root=workspace_root,
    )
    _register_webhooks_git_routes(app, require_auth=require_auth, state=state, channel_hub=channel_hub)


def _register_dashboard_plugins_skills_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    workspace_root: Path | None = None,
) -> None:
    async def dashboard_plugins(request: web.Request) -> web.Response:
        await require_auth(request)
        settings = state.get_section("plugin_settings")
        visibility = state.get_section("plugin_visibility")
        agent_plugins = list((state.get_section("agent_plugins") or {}).values())
        providers = list((state.get_section("plugin_providers") or {}).values())
        return no_store_json({
            "plugins": agent_plugins,
            "providers": providers,
            "catalog": agent_plugins,
            "auto_update": bool(settings.get("auto_update", False)),
            "visibility": visibility,
            "backend": "jaeger",
        })

    async def dashboard_plugin_providers_put(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        raw_providers = body.get("providers")
        if isinstance(raw_providers, list):
            sec = {
                str(p.get("id") or p.get("name") or f"provider_{i}"): dict(p)
                for i, p in enumerate(raw_providers)
                if isinstance(p, dict)
            }
            state.set_section("plugin_providers", sec)
        elif isinstance(body.get("id") or body.get("name"), str):
            pid = str(body.get("id") or body.get("name")).strip()
            state.update_section("plugin_providers", lambda cur: {**cur, pid: dict(body)})
        else:
            return json_error(400, "providers list or provider id/name is required.")
        return no_store_json({"ok": True, "providers": list(state.get_section("plugin_providers").values()), "backend": "jaeger"})

    async def dashboard_plugins_auto_update(request: web.Request) -> web.Response:
        await require_auth(request)
        if request.method == "GET":
            settings = state.get_section("plugin_settings")
            return no_store_json({"ok": True, "auto_update": bool(settings.get("auto_update", False)), "backend": "jaeger"})
        body = await read_json_object(request)
        enabled = bool(body.get("auto_update", body.get("enabled", False)))
        state.update_section("plugin_settings", lambda sec: {**sec, "auto_update": enabled})
        return no_store_json({"ok": True, "auto_update": enabled})

    async def dashboard_plugins_rescan(request: web.Request) -> web.Response:
        await require_auth(request)
        pdir = (workspace_root / "plugins") if workspace_root is not None else (Path.home() / ".jaeger" / "plugins")

        def _scan() -> list[str]:
            if not pdir.is_dir():
                return []
            return [e.name for e in sorted(pdir.iterdir()) if not e.name.startswith(".")]

        found = await asyncio.to_thread(_scan)
        reg = dict(state.get_section("agent_plugins"))
        for name in found:
            reg.setdefault(name, {"name": name, "enabled": True, "installed": True, "source": "jaeger_local"})
        state.set_section("agent_plugins", reg)
        return no_store_json({"ok": True, "rescanned": len(found), "plugins": found, "root": str(pdir), "backend": "jaeger"})

    async def dashboard_plugin_visibility(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        body = await read_json_object(request)
        visible = bool(body.get("visible", True))
        state.update_section("plugin_visibility", lambda sec: {**sec, name: visible})
        return no_store_json({"ok": True, "name": name, "visible": visible})

    async def skills_hub_read(request: web.Request) -> web.Response:
        await require_auth(request)
        query = str(request.query.get("q") or request.query.get("query") or "").strip().lower()
        roots = [p for p in ((workspace_root / "skills") if workspace_root is not None else None, Path.home() / ".jaeger" / "skills") if p is not None]

        def _scan_skills() -> list[dict[str, Any]]:
            found: dict[str, dict[str, Any]] = {}
            for sdir in roots:
                if not sdir.is_dir():
                    continue
                for entry in sorted(sdir.iterdir()):
                    if entry.name.startswith("."):
                        continue
                    if entry.is_dir() or entry.suffix == ".md":
                        sname = entry.stem if entry.is_file() else entry.name
                        if query and query not in sname.lower():
                            continue
                        found.setdefault(sname, {"name": sname, "id": sname, "path": str(entry), "installed": True, "source": "jaeger_local"})
            return list(found.values())

        skills = await asyncio.to_thread(_scan_skills)
        return no_store_json({"skills": skills, "sources": ["jaeger_local"], "updates": [], "count": len(skills), "backend": "jaeger"})

    app.router.add_get("/api/dashboard/plugins", dashboard_plugins)
    app.router.add_get("/api/dashboard/plugins/catalog", dashboard_plugins)
    app.router.add_get("/api/dashboard/plugin-providers", dashboard_plugins)
    app.router.add_put("/api/dashboard/plugin-providers", dashboard_plugin_providers_put)
    app.router.add_get("/api/dashboard/plugins/rescan", dashboard_plugins_rescan)
    app.router.add_post("/api/dashboard/plugins/rescan", dashboard_plugins_rescan)
    app.router.add_get("/api/dashboard/plugins/auto-update", dashboard_plugins_auto_update)
    app.router.add_put("/api/dashboard/plugins/auto-update", dashboard_plugins_auto_update)
    app.router.add_put("/api/dashboard/plugins/{name:.+}/visibility", dashboard_plugin_visibility)
    app.router.add_post("/api/dashboard/plugins/{name:.+}/visibility", dashboard_plugin_visibility)

    for p in (
        "/api/skills/hub/official",
        "/api/skills/hub/sources",
        "/api/skills/hub/search",
        "/api/skills/hub/preview",
        "/api/skills/hub/scan",
        "/api/skills/hub/updates",
    ):
        app.router.add_get(p, skills_hub_read)


def _register_webhooks_git_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    channel_hub: Any = None,
) -> None:
    async def webhooks_collection(request: web.Request) -> web.Response:
        await require_auth(request)
        if request.method == "GET":
            hooks = list(state.get_section("webhooks").values())
            return no_store_json({"webhooks": hooks, "enabled": bool(state.get_section("webhooks_meta").get("enabled", False))})
        body = await read_json_object(request)
        name = str(body.get("name") or f"hook_{uuid.uuid4().hex[:8]}").strip()
        entry = {"name": name, "enabled": bool(body.get("enabled", True)), "url": str(body.get("url") or "")}
        state.update_section("webhooks", lambda sec: {**sec, name: entry})
        return no_store_json({"ok": True, "webhook": entry}, status=201)

    async def webhooks_enable(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        enabled = bool(body.get("enabled", True))
        state.update_section("webhooks_meta", lambda sec: {**sec, "enabled": enabled})
        return no_store_json({"ok": True, "enabled": enabled})

    async def webhook_item(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        hooks = state.get_section("webhooks")
        if request.method == "GET":
            return no_store_json(hooks[name]) if name in hooks else json_error(404, "Webhook not found.")
        if request.method == "DELETE":
            if name not in hooks:
                return json_error(404, "Webhook not found.")
            state.update_section("webhooks", lambda sec: {k: v for k, v in sec.items() if k != name})
            return no_store_json({"ok": True, "deleted": name})
        body = await read_json_object(request)
        updated = {**hooks.get(name, {"name": name}), **body, "name": name}
        state.update_section("webhooks", lambda sec: {**sec, name: updated})
        return no_store_json({"ok": True, "webhook": updated})

    async def pairing_list(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"pending": [], "approved": [], "backend": "jaeger"})

    async def pairing_action(request: web.Request) -> web.Response:
        await require_auth(request)
        action = request.path.rsplit("/", 1)[-1]
        pending = dict(state.get_section("pairing_pending"))
        approved = dict(state.get_section("pairing_approved"))
        if action not in ("approve", "revoke"):
            cleared = len(pending)
            state.set_section("pairing_pending", {})
            return no_store_json({"ok": True, "cleared": cleared, "backend": "jaeger"})
        body = await read_json_object(request)
        code = str(body.get("code") or body.get("id") or "").strip()
        if action == "approve":
            if not code:
                return json_error(400, "code is required.")
            entry = pending.pop(code, None) or {"code": code, "platform": str(body.get("platform") or "phone")}
            entry["approved_at"] = time.time()
            approved[code] = entry
            state.set_section("pairing_pending", pending)
            state.set_section("pairing_approved", approved)
            return no_store_json({"ok": True, "approved": code, "entry": entry, "backend": "jaeger"})
        if action == "revoke":
            if not code:
                return json_error(400, "code is required.")
            if approved.pop(code, None) is None:
                return json_error(404, f"Approved pairing '{code}' not found.")
            state.set_section("pairing_approved", approved)
            return no_store_json({"ok": True, "revoked": code, "backend": "jaeger"})
        cleared = len(pending)
        state.set_section("pairing_pending", {})
        return no_store_json({"ok": True, "cleared": cleared, "backend": "jaeger"})
    async def messaging_platform_update(request: web.Request) -> web.Response:
        await require_auth(request)
        pid = request.match_info["platform_id"]
        body = await read_json_object(request)
        state.update_section("messaging_platforms", lambda sec: {**sec, pid: {**sec.get(pid, {}), **body}})
        return no_store_json({"ok": True, "platform_id": pid})

    async def messaging_platform_test(request: web.Request) -> web.Response:
        await require_auth(request)
        pid = request.match_info["platform_id"].strip().lower()
        connected = False
        configured = False
        if channel_hub is not None and hasattr(channel_hub, "status"):
            raw = await asyncio.to_thread(channel_hub.status)
            if isinstance(raw, dict):
                if isinstance(raw.get(pid), dict):
                    connected = bool(raw[pid].get("connected", False))
                    configured = True
                adapters = raw.get("adapters")
                if isinstance(adapters, dict) and isinstance(adapters.get(pid), dict):
                    connected = connected or bool(adapters[pid].get("connected", False))
                    configured = True
                elif isinstance(adapters, (list, tuple)) and pid in {str(x).lower() for x in adapters}:
                    configured = True
                cfg_list = raw.get("configured_adapters")
                if isinstance(cfg_list, (list, tuple)) and pid in {str(x).lower() for x in cfg_list}:
                    configured = True
        if not connected:
            return no_store_json(
                {
                    "ok": False,
                    "platform_id": pid,
                    "configured": configured,
                    "reachable": False,
                    "detail": "Platform is configured but not currently live-connected on Jaeger." if configured else "Platform is not configured or connected on Jaeger.",
                },
                status=503,
            )
        return no_store_json({"ok": True, "platform_id": pid, "configured": True, "reachable": True})

    async def git_readonly_info(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({"authenticated": False, "pull_requests": [], "can_ship": False, "backend": "jaeger"})


    app.router.add_route("GET", "/api/webhooks", webhooks_collection)
    app.router.add_route("POST", "/api/webhooks", webhooks_collection)
    app.router.add_put("/api/webhooks/enable", webhooks_enable)
    app.router.add_post("/api/webhooks/enable", webhooks_enable)
    app.router.add_route("GET", "/api/webhooks/{name}", webhook_item)
    app.router.add_route("PUT", "/api/webhooks/{name}", webhook_item)
    app.router.add_route("DELETE", "/api/webhooks/{name}", webhook_item)
    app.router.add_put("/api/webhooks/{name}/enabled", webhook_item)
    app.router.add_get("/api/pairing", pairing_list)
    app.router.add_post("/api/pairing/approve", pairing_action)
    app.router.add_post("/api/pairing/clear-pending", pairing_action)
    app.router.add_post("/api/pairing/revoke", pairing_action)
    app.router.add_put("/api/messaging/platforms/{platform_id}", messaging_platform_update)
    app.router.add_post("/api/messaging/platforms/{platform_id}/test", messaging_platform_test)
    app.router.add_get("/api/git/gh-auth", git_readonly_info)
    app.router.add_get("/api/git/github-pr", git_readonly_info)
    app.router.add_post("/api/git/review/pr-list", git_readonly_info)
    app.router.add_get("/api/git/review/ship-info", git_readonly_info)

