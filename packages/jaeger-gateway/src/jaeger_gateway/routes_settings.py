"""Owner-only Nexus preferences; no runtime configuration or credential storage."""
from __future__ import annotations

import asyncio
import json
import sqlite3

from aiohttp import web

from .routes_helpers import SCOPES_KEY, is_owner_actor
from typing import Any, Callable

from . import ultra_signin
from .monitoring_insights import build_usage_insights
from .settings_providers import handle_providers_action, read_providers_settings
from .store import GatewayStore

# First allowed value is the default. Exact type checks keep bool distinct from int.
OPTIONS = {
    "appearance": {"theme": ("dark", "system", "light"), "font_size": (14, 12, 13, 15, 16, 17, 18, 19, 20),
                   "reduced_motion": (False, True)},
    "sessions": {"archive_days": (3, 0, 1, 7, 30, 60, 90), "idle_hide_hours": (24, 12, 48, 168, 0),
                 "start_view": ("new", "last")},
    "notifications": {"sound": (False, True), "desktop": (False, True)},
}


def _valid(tab, patch, *, complete=False):
    fields = OPTIONS[tab]
    if not isinstance(patch, dict) or not patch or not patch.keys() <= fields.keys():
        return False
    if complete and patch.keys() != fields.keys():
        return False
    return all(type(value) is type(fields[key][0]) and value in fields[key]
               for key, value in patch.items())


def _preferences(store: GatewayStore, changes: dict) -> dict:
    with store._connect() as conn:
        if changes:
            conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT payload FROM nexus_preferences WHERE id=1").fetchone()
        if row:
            prefs = json.loads(row[0])
            if isinstance(prefs, dict):
                for tab, fields in OPTIONS.items():
                    tab_vals = prefs.get(tab)
                    if isinstance(tab_vals, dict):
                        for key, choices in fields.items():
                            tab_vals.setdefault(key, choices[0])
            if not _snapshot(prefs):
                raise ValueError("Invalid stored preferences")
        else:
            prefs = {tab: {key: choices[0] for key, choices in fields.items()}
                     for tab, fields in OPTIONS.items()}
        if changes:
            for tab, patch in changes.items():
                prefs[tab].update(patch)
            conn.execute("INSERT OR REPLACE INTO nexus_preferences(id,payload) VALUES(1,?)",
                         (json.dumps(prefs),))
        return prefs


def _snapshot(value):
    return (isinstance(value, dict) and value.keys() == OPTIONS.keys()
            and all(_valid(tab, fields, complete=True) for tab, fields in value.items()))


def _error(message, status=400):
    return web.json_response({"ok": False, "error": message}, status=status)


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate key")
    return obj


def register_settings_routes(
    app: web.Application,
    store: GatewayStore,
    *,
    model_ledger: Any = None,
    plugin_runtime: Any = None,
    model_providers_getter: Callable[[], dict[str, Any]] | None = None,
) -> None:
    ultra = ultra_signin.UltraSignIn(store)
    app.on_cleanup.append(ultra.cleanup)
    # health: allow JH008 -- pre-existing structure on master; split tracked separately
    async def settings(request: web.Request) -> web.Response:
        if not is_owner_actor(request) or "*" not in request.get(SCOPES_KEY, ()):
            return _error("Owner access required", 403)
        if request.content_type != "application/json":
            return _error("Expected JSON", 415)
        try:
            raw = await request.read()
            if len(raw) > 8192:
                return _error("Settings payload too large", 413)
            body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        except (ValueError, RecursionError):
            return _error("Invalid settings JSON")
        if not isinstance(body, dict) or not isinstance(body.get("tab"), str):
            return _error("Expected settings tab")
        tab = body["tab"]
        op = request.match_info["operation"]
        changes = {}
        if tab in OPTIONS and op == "save":
            if set(body) != {"tab", "patch"} or not _valid(tab, body["patch"]):
                return _error("Invalid settings patch")
            changes = {tab: body["patch"]}
        elif tab in OPTIONS and op == "read":
            if set(body) != {"tab"}:
                return _error("Invalid settings read")
        elif tab == "usage" and op == "read":
            if set(body) != {"tab"}:
                return _error("Invalid usage read")
            try:
                report = await asyncio.to_thread(
                    build_usage_insights, store, model_ledger=model_ledger, period_days=30, agent_id="all",
                )
            except (sqlite3.Error, ValueError):
                return _error("Usage analytics unavailable", 503)
            return web.json_response({"ok": True, "result": report}, headers={"Cache-Control": "no-store"})
        elif tab == "usage" and op == "action":
            if set(body) != {"tab", "action", "input"} or body["action"] != "analytics":
                return _error("Unsupported usage action")
            data = body["input"]
            if not isinstance(data, dict) or not data.keys() <= {"period_days", "agent_id"}:
                return _error("Invalid usage analytics input")
            period_days = data.get("period_days", 30)
            agent_id = data.get("agent_id", "all")
            if type(period_days) is not int or not (1 <= period_days <= 365):
                return _error("period_days must be an integer between 1 and 365")
            if not isinstance(agent_id, str) or not agent_id.strip() or len(agent_id.strip()) > 128:
                return _error("agent_id must be a non-empty string up to 128 characters")
            try:
                report = await asyncio.to_thread(
                    build_usage_insights,
                    store,
                    model_ledger=model_ledger,
                    period_days=period_days,
                    agent_id=agent_id.strip(),
                )
            except (sqlite3.Error, ValueError):
                return _error("Usage analytics unavailable", 503)
            return web.json_response({"ok": True, "result": report}, headers={"Cache-Control": "no-store"})
        elif tab == "plugins" and op == "read":
            if set(body) != {"tab"}:
                return _error("Invalid plugins read")
            if plugin_runtime is None:
                return _error("Plugin runtime unavailable", 503)
            try:
                snap = await asyncio.to_thread(plugin_runtime.settings_snapshot)
            except (sqlite3.Error, ValueError):
                return _error("Plugin settings unavailable", 503)
            return web.json_response({"ok": True, "result": snap}, headers={"Cache-Control": "no-store"})
        elif tab == "plugins" and op == "action":
            if set(body) != {"tab", "action", "input"}:
                return _error("Unsupported plugins action")
            if plugin_runtime is None:
                return _error("Plugin runtime unavailable", 503)
            data = body["input"]
            if not isinstance(data, dict):
                return _error("Invalid plugins action input")
            action = body["action"]
            if action == "manage":
                return web.json_response({"ok": True, "result": {"tab": "integrations"}})
            if action == "profile":
                profile = data.get("profile", "default")
                if not isinstance(profile, str) or not profile.strip():
                    return _error("Invalid plugin profile")
                try:
                    snap = await asyncio.to_thread(plugin_runtime.settings_snapshot, profile=profile.strip())
                except ValueError as exc:
                    return _error(str(exc), 400)
                return web.json_response({"ok": True, "result": snap}, headers={"Cache-Control": "no-store"})
            if action == "settings":
                key = data.get("key")
                values = data.get("values")
                if not isinstance(key, str) or not key.strip() or not isinstance(values, dict):
                    return _error("Expected plugin key and values object")
                try:
                    updated = await asyncio.to_thread(plugin_runtime.update_settings, key.strip(), values)
                except KeyError:
                    return _error("Plugin not installed", 404)
                except ValueError as exc:
                    return _error(str(exc), 400)
                return web.json_response({"ok": True, "result": {"plugin": updated}}, headers={"Cache-Control": "no-store"})
            return _error("Unsupported plugins action")
        elif tab == "providers" and op == "read":
            if set(body) != {"tab"}:
                return _error("Invalid providers read")
            try:
                snap = await asyncio.to_thread(
                    read_providers_settings,
                    store,
                    model_providers_getter=model_providers_getter,
                )
            except (sqlite3.Error, ValueError):
                return _error("Provider settings unavailable", 503)
            return web.json_response({"ok": True, "result": snap}, headers={"Cache-Control": "no-store"})
        elif tab == "providers" and op == "action":
            if set(body) != {"tab", "action", "input"}:
                return _error("Unsupported providers action")
            data = body["input"]
            if not isinstance(data, dict) or not isinstance(body.get("action"), str):
                return _error("Invalid providers action input")
            try:
                if body["action"] in ultra_signin.ACTIONS:
                    res = await ultra.action(request, body["action"], data)
                    return web.json_response({"ok": True, "result": res}, headers={"Cache-Control": "no-store"})
                res = await asyncio.to_thread(
                    handle_providers_action,
                    store,
                    body["action"],
                    data,
                    model_providers_getter=model_providers_getter,
                )
            except KeyError:
                return _error("Endpoint not found", 404)
            except ValueError as exc:
                return _error(str(exc), 400)
            except sqlite3.Error:
                return _error("Provider settings storage unavailable", 503)
            return web.json_response({"ok": True, "result": res}, headers={"Cache-Control": "no-store"})
        elif tab == "backup" and op == "action":
            if set(body) != {"tab", "action", "input"}:
                return _error("Unsupported backup request")
            data = body["input"]
            if body["action"] == "import":
                if not isinstance(data, dict) or set(data) != {"preferences"} or not _snapshot(data["preferences"]):
                    return _error("Expected a complete Nexus preferences backup")
                changes = data["preferences"]
            elif body["action"] != "export" or data != {}:
                return _error("Unsupported backup action or input")
        else:
            return _error("Unsupported settings tab or action", 400)
        try:
            before_prefs = await asyncio.to_thread(_preferences, store, {}) if changes else None
            prefs = await asyncio.to_thread(_preferences, store, changes)
        except (sqlite3.Error, ValueError, RecursionError):
            return _error("Preference storage unavailable", 503)
        if changes and before_prefs is not None:
            from pathlib import Path

            from .runtime_modules.settings_history_store import record_ui_settings_revision

            db_parent = Path(store.db_path).parent if getattr(store, "db_path", None) is not None else None
            changed_keys = [f"{t}.{k}" for t, fields in changes.items() for k in fields]
            await asyncio.to_thread(
                record_ui_settings_revision,
                db_parent,
                actor="ui_rest",
                reason=f"Updated Nexus UI preferences ({', '.join(changed_keys)})",
                changed_keys=changed_keys,
                before={"preferences": before_prefs},
                after={"preferences": prefs},
            )
        result = {"preferences": prefs} if tab == "backup" else prefs[tab]
        return web.json_response({"ok": True, "result": result})

    app.router.add_post("/v1/settings/{operation}", settings)
