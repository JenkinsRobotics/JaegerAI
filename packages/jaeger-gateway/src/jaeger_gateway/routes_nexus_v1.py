"""Nexus WebUI v1 REST routes for composer models, group chats, pins, workspace cwd/reveal, and approvals."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aiohttp import web

from .compat.hermes.phone_api_state import PhoneBridgeState
from .compat.hermes.phone_ws_rpc_groups_relay import format_hermes_room
from .core_groups_store import CoreGroupStore
from .model_failure import provider_failure
from .routes_canonical_ws import PHONE_BRIDGE_STATE_KEY
from .routes_groups_core import CORE_GROUP_STORE_KEY
from .routes_helpers import (
    BOT_ROSTER_KEY,
    external_session_guard,
    has_owner_access,
    is_authenticated_owner_session,
    owner_local_only,
    strict_json_object,
)
from .routes_models import _decorate_session_routing, validate_chat_selection
from .runtime_modules.settings_history_store import record_ui_settings_revision

logger = logging.getLogger(__name__)

APPROVAL_MODE_KEY: web.AppKey[dict[str, str]] = web.AppKey("approval_mode_state", dict)
_VALID_APPROVAL_MODES = frozenset({
    "manual", "smart", "off",
    "ask", "auto", "safe", "plan", "strict", "balanced", "yolo", "unattended",
})
_APPROVAL_TO_AUTONOMY_MODE: dict[str, str] = {
    "manual": "ask_on_write",
    "ask": "ask_on_write",
    "safe": "ask_on_write",
    "strict": "ask_on_write",
    "plan": "ask_on_write",
    "balanced": "auto_accept_edits",
    "smart": "workspace_sandbox",
    "auto": "workspace_sandbox",
    "off": "full_access",
    "yolo": "full_access",
    "unattended": "full_access",
}


def autonomy_to_approval_mode(autonomy_mode: str | None) -> str:
    """Map canonical runtime ``autonomy_mode`` to Hermes/Nexus approval-mode vocabulary."""
    em = str(autonomy_mode or "").strip().lower()
    if em in ("full_access", "full", "never_ask", "elevated"):
        return "off"
    if em in ("ask_on_write", "ask", "supervised"):
        return "manual"
    if em in ("auto_accept_edits", "auto_edits", "accept_edits", "balanced"):
        return "balanced"
    return "smart"


def approval_mode_matches_autonomy(approval_mode: str | None, autonomy_mode: str | None) -> bool:
    """Return True when *approval_mode* accurately represents the enforced *autonomy_mode*."""
    am = str(approval_mode or "").strip().lower()
    em = str(autonomy_mode or "").strip().lower()
    if not am or not em:
        return False
    return _APPROVAL_TO_AUTONOMY_MODE.get(am) == em


def sync_approval_mode_from_autonomy(
    app: web.Application | None,
    state_dir: Path | None,
    autonomy_mode: str | None,
) -> str:
    """Keep ``APPROVAL_MODE_KEY``, ``approval_mode.json``, and ``PhoneBridgeState`` synced to live autonomy mode."""
    mapped = autonomy_to_approval_mode(autonomy_mode)
    if app is not None:
        cur_state = app.get(APPROVAL_MODE_KEY)
        if isinstance(cur_state, dict):
            cur_state["mode"] = mapped
        else:
            app[APPROVAL_MODE_KEY] = {"mode": mapped}
        pstate = app.get(PHONE_BRIDGE_STATE_KEY)
        if isinstance(pstate, PhoneBridgeState):
            pstate.update_section(
                "config_overrides",
                lambda s: {**s, "approval_mode": mapped, "approvals.mode": mapped, "yolo": mapped == "off"},
            )
            pstate.set_section("session_approval_mode", {})
    _save_approval_mode(state_dir, mapped)
    return mapped
_VALID_OPTION_KEYS = frozenset({"effort", "fast", "service_tier", "extended_context"})
_VALID_EFFORT_LEVELS = frozenset({"none", "minimal", "low", "medium", "high", "xhigh", "max", "ultra"})


def _options_path(state_dir: Path | None) -> Path | None:
    return (state_dir / "model_options.json") if state_dir is not None else None


def _approval_mode_path(state_dir: Path | None) -> Path | None:
    return (state_dir / "approval_mode.json") if state_dir is not None else None


def load_persisted_approval_mode(state_dir: Path | None) -> str:
    path = _approval_mode_path(state_dir)
    if path is None or not path.exists():
        return "ask"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        mode = str(raw.get("mode") or "ask").strip().lower()
        return mode if mode in _VALID_APPROVAL_MODES else "ask"
    except (OSError, ValueError, TypeError) as exc:
        logger.debug("Unable to read approval_mode.json: %s", exc)
        return "ask"


def _save_approval_mode(state_dir: Path | None, mode: str) -> None:
    path = _approval_mode_path(state_dir)
    if path is None:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"mode": mode, "updated_at": time.time()}, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_model_options_map(state_dir: Path | None) -> dict[str, dict[str, Any]]:
    path = _options_path(state_dir)
    if path is None or not path.exists():
        return {}
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
        return loaded if isinstance(loaded, dict) else {}
    except (OSError, ValueError) as exc:
        logger.debug("Unable to read model_options.json: %s", exc)
        return {}


def _update_model_options_file(
    state_dir: Path | None,
    provider: str,
    model: str,
    patch: dict[str, Any],
) -> dict[str, Any]:
    path = _options_path(state_dir)
    data = load_model_options_map(state_dir)
    key = f"{provider}:{model}" if provider and not model.startswith(f"{provider}:") else model
    current = dict(data.get(key) or {})
    for k, v in patch.items():
        if k not in _VALID_OPTION_KEYS:
            continue
        if k == "effort" and isinstance(v, str):
            norm = v.strip().lower()
            if norm not in _VALID_EFFORT_LEVELS:
                continue
            current[k] = norm
        else:
            current[k] = v
    data[key] = current
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        tmp.replace(path)
    return current


def _register_composer_model_routes(
    app: web.Application,
    *,
    store: Any,
    model_selector: Callable[[str], dict[str, Any]] | None,
    routing_provider: Callable[[], dict[str, Any]] | None,
    routing_updater: Callable[[dict[str, Any]], dict[str, Any]] | None,
    state_dir: Path | None,
) -> None:
    async def put_model_selection(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Model selection requires owner access."}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        sid = body.get("session_id")
        if sid is not None and not isinstance(sid, str):
            return web.json_response({"ok": False, "error": "session_id must be a string or null."}, status=400)
        provider = str(body.get("provider") or "").strip()
        model_id = str(body.get("model") or "").strip()
        if not model_id:
            return web.json_response({"ok": False, "error": "model is required."}, status=400)
        from .runtime_modules.planner_pair import validate_pair
        error = await validate_chat_selection(request, body)
        if error is None:
            error = await validate_pair(request, body)
        if error is not None:
            return error
        if sid:
            if not hasattr(store, "update_session_preferences"):
                return web.json_response({"ok": False, "error": "Session model overrides unavailable."}, status=501)
            if hasattr(store, "get_session") and store.get_session(sid) is None:
                return web.json_response({"ok": False, "error": f"Session {sid!r} not found."}, status=404)
            try:
                from jaeger_models import build_default_model

                if not model_id.startswith(("chatgpt:", "xai-oauth:")):
                    await asyncio.to_thread(build_default_model, model=model_id, state_dir=state_dir)
            except (ImportError, OSError, ValueError, RuntimeError) as exc:
                return web.json_response(provider_failure(exc), status=422)
            prev_sess = await asyncio.to_thread(store.get_session, sid)
            prev_session_model = str(((prev_sess or {}).get("metadata") or {}).get("model") or "")
            extra = {"model_effort": body["effort"]} if "effort" in body else {}
            if body.get("worker_pair"): extra["worker_pair"] = body["worker_pair"]
            if not await asyncio.to_thread(store.update_session_preferences, sid, model=model_id, workspace=None, **extra):
                return web.json_response({"ok": False, "error": "Chat no longer available."}, status=404)
            routing_info = await asyncio.to_thread(routing_provider) if routing_provider is not None else {}
            routing = dict(routing_info.get("routing") or {})

            await asyncio.to_thread(
                record_ui_settings_revision,
                state_dir,
                actor="ui_rest",
                reason=f"Selected session model {model_id} for {sid}",
                changed_keys=["session_model"],
                before={"session_model": prev_session_model, "routing": dict(routing)},
                after={"session_model": model_id, "routing": dict(routing)},
                session_id=sid,
            )
            confirmed = await _decorate_session_routing(
                dict(routing_info), store=store, session_id=sid, roster=request.app.get(BOT_ROSTER_KEY)
            )
            routing = confirmed["routing"]
            if routing.get("session_model") != model_id:
                return web.json_response({"ok": False, "error": "Selection changed. Refresh the chat."}, status=409)
            return web.json_response({
                "ok": True,
                "session_id": sid,
                "provider": provider,
                "active": model_id,
                "session_model": model_id,
                "routing": routing,
            })

        before_routing = dict(((await asyncio.to_thread(routing_provider)) if routing_provider is not None else {}).get("routing") or {})
        try:
            if model_selector is not None:
                await asyncio.to_thread(model_selector, model_id)
            elif routing_updater is not None:
                await asyncio.to_thread(routing_updater, {"primary": model_id, "primary_pinned": True})
        except (ImportError, OSError, ValueError, RuntimeError) as exc:
            return web.json_response(provider_failure(exc), status=422)
        routing_info = await asyncio.to_thread(routing_provider) if routing_provider is not None else {}
        routing = dict(routing_info.get("routing") or {})
        routing["primary"] = model_id

        await asyncio.to_thread(
            record_ui_settings_revision,
            state_dir,
            actor="ui_rest",
            reason=f"Selected global default model {model_id} via /v1/models/selection",
            changed_keys=["model"],
            before={"routing": before_routing},
            after={"routing": dict(routing)},
        )
        return web.json_response({
            "ok": True,
            "session_id": None,
            "provider": provider,
            "active": model_id,
            "routing": routing,
        })

    async def put_model_options(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Model options require owner access."}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        provider = str(body.get("provider") or "").strip()
        model_id = str(body.get("model") or "").strip()
        patch = body.get("patch")
        if not model_id or not isinstance(patch, dict):
            return web.json_response({"ok": False, "error": "model and patch object are required."}, status=400)
        saved = await asyncio.to_thread(_update_model_options_file, state_dir, provider, model_id, patch)
        raw_effort = patch.get("effort")
        effort = raw_effort.strip().lower() if isinstance(raw_effort, str) else ""
        if routing_updater is not None and effort in _VALID_EFFORT_LEVELS:
            try:
                await asyncio.to_thread(routing_updater, {"reasoning_effort": effort})
            except (ImportError, OSError, ValueError, RuntimeError) as exc:
                logger.warning("Failed to sync reasoning_effort to routing_updater: %s", exc)
        return web.json_response({"ok": True, "provider": provider, "model": model_id, "options": saved})

    async def post_follow_default(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Model routing requires owner access."}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        sid = body.get("session_id")
        if sid is not None and not isinstance(sid, str):
            return web.json_response({"ok": False, "error": "session_id must be a string or null."}, status=400)
        if sid and hasattr(store, "update_session_preferences"):
            prev_sess = await asyncio.to_thread(store.get_session, sid)
            prev_session_model = str(((prev_sess or {}).get("metadata") or {}).get("model") or "")
            if not await asyncio.to_thread(store.update_session_preferences, sid, model="", workspace=None):
                return web.json_response({"ok": False, "error": "Chat no longer available."}, status=404)

            await asyncio.to_thread(
                record_ui_settings_revision,
                state_dir,
                actor="ui_rest",
                reason=f"Cleared session model override for {sid} (follow default)",
                changed_keys=["session_model"],
                before={"session_model": prev_session_model},
                after={"session_model": ""},
                session_id=sid,
            )
        info = dict(await asyncio.to_thread(routing_provider)) if routing_provider is not None else {}
        payload = await _decorate_session_routing(info, store=store, session_id=sid or "", roster=request.app.get(BOT_ROSTER_KEY))
        return web.json_response({**payload, "ok": True, "session_id": sid, "follow_default": True})

    app.router.add_put("/v1/models/selection", put_model_selection)
    app.router.add_put("/v1/models/options", put_model_options)
    app.router.add_post("/v1/models/follow-default", post_follow_default)


def _register_session_group_and_pin_routes(app: web.Application, *, store: Any, bot_roster: Any = None) -> None:
    _register_session_group_routes(app, store=store)
    _register_session_with_agent_route(app, store=store, bot_roster=bot_roster)
    _register_session_pin_route(app, store=store)


def _register_session_group_routes(app: web.Application, *, store: Any) -> None:
    def _bridge_state() -> PhoneBridgeState:
        pstate = app.get(PHONE_BRIDGE_STATE_KEY)
        if isinstance(pstate, PhoneBridgeState):
            return pstate
        db_parent = Path(store.db_path).parent if getattr(store, "db_path", None) is not None else None
        return PhoneBridgeState(db_parent)

    def _core_group_store() -> CoreGroupStore | None:
        existing = app.get(CORE_GROUP_STORE_KEY)
        if isinstance(existing, CoreGroupStore):
            return existing
        attr_store = getattr(store, "core_group_store", None)
        if isinstance(attr_store, CoreGroupStore):
            return attr_store
        if hasattr(store, "_connect"):
            try:
                with store._connect() as conn:
                    row = conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'core_groups'"
                    ).fetchone()
                if row is not None:
                    return CoreGroupStore(store)
            except Exception:
                logger.debug("Could not probe core_groups table on store", exc_info=True)
        return None

    async def list_groups(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Group listing requires owner access."}, status=403)
        pstate = _bridge_state()
        raw_groups = await asyncio.to_thread(pstate.get_section, "groups")
        by_id: dict[str, dict[str, Any]] = {}
        for gid, rec in raw_groups.items():
            if not isinstance(rec, dict) or rec.get("archived"):
                continue
            formatted = format_hermes_room(rec)
            by_id[gid] = {
                "id": gid,
                "group_id": gid,
                "title": str(rec.get("title") or rec.get("name") or formatted.get("title") or "Group Chat"),
                "members": formatted.get("members") or [],
                "status": str(formatted.get("status") or "ready"),
                "updated_at": float(rec.get("updated_at") or rec.get("created_at") or 0.0),
                "session_id": str(rec.get("session_id") or f"group:{gid}"),
                "is_cross_gateway": any(isinstance(m, dict) and m.get("kind") == "peer"
                                        for m in formatted.get("members") or []),
            }
        core_store = _core_group_store()
        if core_store is not None:
            try:
                core_groups = await asyncio.to_thread(core_store.list_groups, include_archived=False, limit=200)
                for cg in core_groups:
                    gid = str(cg.get("group_id") or "").strip()
                    if not gid:
                        continue
                    cg_members = [
                        {"member_id": str(m.get("member_id") or ""), "profile": str(m.get("member_id") or ""),
                         "label": str(m.get("display_name") or m.get("member_id") or ""),
                         "kind": str(m.get("kind") or "agent"), "status": "ready"}
                        for m in (cg.get("members") or []) if isinstance(m, dict)
                    ]
                    meta = raw_meta if isinstance(raw_meta := cg.get("metadata"), dict) else {}
                    existing_rec = by_id.get(gid) or {}
                    g_settings = raw_settings if isinstance(raw_settings := meta.get("settings"), dict) else {}
                    by_id[gid] = {
                        "id": gid, "group_id": gid,
                        "title": str(cg.get("name") or existing_rec.get("title") or "Group Chat"),
                        "members": cg_members or existing_rec.get("members") or [],
                        "status": str(cg.get("status") or existing_rec.get("status") or "active"),
                        "conversation_mode": str(g_settings.get("conversation_mode") or "natural"),
                        "room_paused": bool(g_settings.get("room_paused", False)),
                        "settings": g_settings,
                        "updated_at": max(float(cg.get("updated_at") or cg.get("created_at") or 0.0), float(existing_rec.get("updated_at") or 0.0)),
                        "session_id": str(meta.get("session_id") or existing_rec.get("session_id") or f"group:{gid}"),
                        "is_cross_gateway": any(m.get("kind") == "peer" for m in cg_members),
                    }
            except Exception:
                logger.debug("Failed reading CoreGroupStore in /v1/sessions/groups", exc_info=True)
        hidden = await asyncio.to_thread(store.inactive_session_ids, [g["session_id"] for g in by_id.values()]) if by_id else set()
        visible = (g for g in by_id.values() if g["session_id"] not in hidden)
        groups = sorted(visible, key=lambda g: g["updated_at"], reverse=True)
        return web.json_response({"ok": True, "groups": groups})

    async def create_group(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Creating a group requires owner access."}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        title = str(body.get("title") or "").strip()[:200] or "Group Chat"
        raw_ids = body.get("agent_ids")
        agent_ids = [str(a).strip() for a in raw_ids if str(a).strip()] if isinstance(raw_ids, list) else ["jaeger"]
        if not agent_ids:
            agent_ids = ["jaeger"]
        from .group_settings import GroupPresetsStore
        from .room_connections import valid_locks

        room_options: dict[str, Any] = {}
        if "room_models" in body:
            locks = body["room_models"]
            if not valid_locks(locks, agent_ids):
                return web.json_response({"ok": False, "error": "Select two different model companies."}, status=400)
            room_options["room_models"] = locks
        db_parent = Path(store.db_path).parent if getattr(store, "db_path", None) is not None else None
        base_settings = GroupPresetsStore(db_parent).global_defaults()
        init_patch: dict[str, Any] = {}
        if isinstance(body.get("settings"), dict):
            init_patch.update(body["settings"])
        if body.get("conversation_mode"):
            init_patch["conversation_mode"] = str(body["conversation_mode"])
        initial_settings = base_settings.merged(init_patch).to_dict()
        room_options["group_settings"] = initial_settings
        gid = f"grp_{uuid.uuid4().hex[:10]}"
        now = time.time()
        sess = store.create_session(
            title=title,
            metadata={"kind": "group", "group_id": gid, "agent_ids": agent_ids, **room_options},
        )
        members = [
            {
                "member_id": aid,
                "profile": aid,
                "label": aid.title() if aid.islower() else aid,
                "kind": "local",
                "status": "ready",
            }
            for aid in agent_ids
        ]
        group_rec = {
            "group_id": gid,
            "room_id": gid,
            "title": title,
            "name": title,
            "session_id": sess["session_id"],
            "members": members,
            "messages": [],
            "events": [],
            "created_at": now,
            "updated_at": now,
        }
        pstate = _bridge_state()
        await asyncio.to_thread(pstate.update_section, "groups", lambda g: {**g, gid: group_rec})
        core_store = _core_group_store()
        if core_store is not None:
            core_members = [
                {
                    "member_id": aid,
                    "display_name": aid.title() if aid.islower() else aid,
                    "kind": "agent",
                    "role": "member",
                }
                for aid in agent_ids
            ]
            try:
                await asyncio.to_thread(
                    core_store.create_group,
                    name=title,
                    group_id=gid,
                    members=core_members,
                    metadata={
                        "session_id": sess["session_id"],
                        "source": "nexus_sessions_groups",
                        "settings": initial_settings,
                    },
                )
            except (FileExistsError, ValueError) as exc:
                logger.debug("CoreGroupStore sync skipped for %s: %s", gid, exc)
        return web.json_response({"ok": True, "group": group_rec, "session": sess}, status=201)

    app.router.add_get("/v1/sessions/groups", list_groups)
    app.router.add_post("/v1/sessions/groups", create_group)


def _register_session_with_agent_route(app: web.Application, *, store: Any, bot_roster: Any) -> None:
    async def create_session_with_agent(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Creating a chat requires owner access."}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        agent_id = str(body.get("agent_id") or "").strip()
        if not agent_id:
            return web.json_response({"ok": False, "error": "agent_id is required."}, status=400)
        persistent = body.get("persistent") is True
        if persistent:
            import re as _re
            import sqlite3 as _sqlite3

            from .agent_registry import resolve_agent_id
            from .compat.hermes.phone_profiles import home_id

            resolved = resolve_agent_id(agent_id)
            if resolved in ("jaeger", "default", "chief") or agent_id.lower() in ("jaeger", "default", "chief"):
                sess = await asyncio.to_thread(store.main_chat_session)
                return web.json_response(
                    {"ok": True, "session": {**sess, "agent_id": "jaeger", "is_dispatcher": True, "is_home": True}},
                    status=200,
                )
            try:
                hid = home_id(resolved, store)
            except ValueError:
                slug = _re.sub(r"[^a-z0-9_-]+", "_", resolved.lower()).strip("_") or "agent"
                hid = f"sess_phone_home_{slug}"
            if body.get("canonical") is True:
                from .runtime_modules.bot_dm_service import (
                    ensure_bot_dm_session_for_store,
                )

                effective_roster = bot_roster if bot_roster is not None else request.app.get(BOT_ROSTER_KEY)
                canonical_sid = await asyncio.to_thread(
                    ensure_bot_dm_session_for_store, store, resolved, bot_roster=effective_roster
                )
                sess = await asyncio.to_thread(store.get_session, canonical_sid)
                if sess is None:
                    return web.json_response({"ok": False, "error": "Could not open canonical session."}, status=500)
                session_payload: dict[str, Any] = {
                    **sess,
                    "agent_id": agent_id,
                    "is_home": True,
                    "canonical_session_id": canonical_sid,
                }
                legacy_sess = await asyncio.to_thread(store.get_session, hid)
                if legacy_sess is not None:
                    session_payload["legacy_session_id"] = hid
                return web.json_response({"ok": True, "session": session_payload}, status=200)
            sess = await asyncio.to_thread(store.get_session, hid)
            if sess is None:
                try:
                    sess = await asyncio.to_thread(
                        store.create_session,
                        session_id=hid,
                        title="Bot Chat",
                        metadata={"kind": "agent_chat", "bot_id": resolved, "agent_id": resolved},
                    )
                except _sqlite3.IntegrityError:
                    sess = await asyncio.to_thread(store.get_session, hid)
            if sess is None:
                return web.json_response({"ok": False, "error": "Could not open persistent session."}, status=500)
            return web.json_response(
                {"ok": True, "session": {**sess, "agent_id": agent_id, "is_home": True}},
                status=200,
            )
        from .agent_registry import resolve_agent_id

        resolved = resolve_agent_id(agent_id)
        title = str(body.get("title") or f"Chat · {agent_id}").strip()[:200]
        if resolved in ("jaeger", "default", "") or agent_id.lower() in ("jaeger", "default"):
            meta = {"kind": "chat", "agent_id": "jaeger"}
            canonical_id = "jaeger"
        else:
            meta = {"kind": "agent_chat", "bot_id": resolved, "agent_id": resolved}
            canonical_id = resolved or agent_id
        sess = store.create_session(title=title, metadata=meta)
        return web.json_response(
            {
                "ok": True,
                "session": {
                    **sess,
                    "agent_id": canonical_id,
                    "requested_agent_id": agent_id,
                },
            },
            status=201,
        )

    from .session_tab_restore import register_tab_restore
    register_tab_restore(app, store, bot_roster)
    app.router.add_post("/v1/sessions/with-agent", create_session_with_agent)


def _register_session_pin_route(app: web.Application, *, store: Any) -> None:
    async def put_session_pin(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        pinned = body.get("pinned")
        if not isinstance(pinned, bool):
            return web.json_response({"ok": False, "error": "pinned must be a boolean."}, status=400)
        updated = store.update_session_preferences(sid, model=None, workspace=None, pinned=pinned)
        if not updated:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        return web.json_response({"ok": True, "session_id": sid, "pinned": pinned})

    app.router.add_put("/v1/sessions/{session_id}/pin", put_session_pin)


def _register_footer_workspace_and_approval_routes(
    app: web.Application,
    *,
    store: Any,
    state_dir: Path | None,
    execution_mode_getter: Callable[[], dict[str, Any]] | None = None,
    execution_mode_setter: Callable[..., dict[str, Any]] | None = None,
) -> None:
    initial_mode = load_persisted_approval_mode(state_dir)
    if callable(execution_mode_getter):
        try:
            live_exec = execution_mode_getter()
            live_autonomy = str(live_exec.get("autonomy_mode") if isinstance(live_exec, dict) else live_exec or "").strip()
            if live_autonomy and not approval_mode_matches_autonomy(initial_mode, live_autonomy):
                initial_mode = autonomy_to_approval_mode(live_autonomy)
        except Exception:
            logger.debug("Could not reconcile initial approval_mode against execution_mode_getter", exc_info=True)
    app[APPROVAL_MODE_KEY] = {"mode": initial_mode}

    async def put_workspace_cwd(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Workspace folder change is owner-local only."}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        sid = str(body.get("session_id") or "").strip()
        raw_path = str(body.get("path") or "").strip()
        if not sid:
            return web.json_response({"ok": False, "error": "session_id is required."}, status=400)
        if not raw_path:
            updated = store.update_session_preferences(sid, model=None, workspace="")
            if not updated:
                return web.json_response({"ok": False, "error": "session not found"}, status=404)
            return web.json_response({"ok": True, "session_id": sid, "cwd": ""})
        resolved = Path(raw_path).expanduser().resolve()
        home_dir = Path.home().resolve()
        if resolved == home_dir or resolved == resolved.parent:
            return web.json_response(
                {"ok": False, "error": "Choose a project folder (not your home directory or filesystem root)."},
                status=400,
            )
        if not await asyncio.to_thread(resolved.is_dir):
            return web.json_response({"ok": False, "error": "Selected workspace folder does not exist."}, status=400)
        updated = store.update_session_preferences(sid, model=None, workspace=str(resolved))
        if not updated:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        return web.json_response({"ok": True, "session_id": sid, "cwd": str(resolved)})

    async def post_workspace_reveal(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Reveal in Finder is owner-local only."}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        raw_path = str(body.get("path") or "").strip()
        if not raw_path:
            return web.json_response({"ok": False, "error": "path is required."}, status=400)
        resolved = Path(raw_path).expanduser().resolve()
        if not await asyncio.to_thread(resolved.exists):
            return web.json_response({"ok": False, "error": "Path does not exist."}, status=404)
        if sys.platform == "darwin":
            cmd = ["open", "-R", str(resolved)] if resolved.is_file() else ["open", str(resolved)]
            try:
                await asyncio.to_thread(subprocess.run, cmd, check=False, timeout=5.0)
            except (OSError, subprocess.SubprocessError) as exc:
                logger.warning("Reveal command failed for %s: %s", resolved, exc)
                return web.json_response({"ok": False, "error": "Could not reveal path."}, status=500)
        return web.json_response({"ok": True, "path": str(resolved)})

    async def get_approval_mode(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Approval mode read requires owner access."}, status=403)
        autonomy_mode = ""
        mode = ""
        if callable(execution_mode_getter):
            try:
                live_exec = await asyncio.to_thread(execution_mode_getter)
                autonomy_mode = str(
                    live_exec.get("autonomy_mode") if isinstance(live_exec, dict) else live_exec or ""
                ).strip()
                if autonomy_mode:
                    mode = autonomy_to_approval_mode(autonomy_mode)
                    app[APPROVAL_MODE_KEY]["mode"] = mode
            except Exception:
                logger.debug("Could not read live execution mode in GET /v1/approvals/mode", exc_info=True)
        if not mode:
            mode = str(app[APPROVAL_MODE_KEY].get("mode") or load_persisted_approval_mode(state_dir))
            autonomy_mode = _APPROVAL_TO_AUTONOMY_MODE.get(mode, "workspace_sandbox")
        return web.json_response({"ok": True, "mode": mode, "autonomy_mode": autonomy_mode})

    async def put_approval_mode(request: web.Request) -> web.Response:
        if not is_authenticated_owner_session(request):
            return web.json_response({"ok": False, "error": "Approval mode change requires signed-in owner access."}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        mode = str(body.get("mode") or "").strip().lower()
        if mode not in _VALID_APPROVAL_MODES:
            return web.json_response({"ok": False, "error": f"Unsupported approval mode: {mode!r}."}, status=400)
        mapped = _APPROVAL_TO_AUTONOMY_MODE[mode]
        enforced: dict[str, Any] = {"autonomy_mode": mapped}
        if execution_mode_setter is not None:
            res = await asyncio.to_thread(execution_mode_setter, mode=mapped)
            if isinstance(res, dict) and not res.get("ok", True):
                return web.json_response(
                    {"ok": False, "mode": mode, "error": str(res.get("error") or "Execution mode rejected.")},
                    status=403,
                )
            if isinstance(res, dict):
                enforced = res
        app[APPROVAL_MODE_KEY]["mode"] = mode
        pstate = app.get(PHONE_BRIDGE_STATE_KEY)
        if isinstance(pstate, PhoneBridgeState):
            hermes_mode = autonomy_to_approval_mode(str(enforced.get("autonomy_mode") or mapped))
            pstate.update_section(
                "config_overrides",
                lambda s: {**s, "approval_mode": hermes_mode, "approvals.mode": hermes_mode, "yolo": hermes_mode == "off"},
            )
            pstate.set_section("session_approval_mode", {})
        await asyncio.to_thread(_save_approval_mode, state_dir, mode)
        return web.json_response(
            {"ok": True, "mode": mode, "autonomy_mode": str(enforced.get("autonomy_mode") or mapped)}
        )

    app.router.add_put("/v1/workspace/cwd", put_workspace_cwd)
    app.router.add_post("/v1/workspace/reveal", post_workspace_reveal)
    app.router.add_get("/v1/approvals/mode", get_approval_mode)
    app.router.add_put("/v1/approvals/mode", put_approval_mode)


def register_nexus_v1_routes(
    app: web.Application,
    *,
    store: Any,
    model_selector: Callable[[str], dict[str, Any]] | None = None,
    routing_provider: Callable[[], dict[str, Any]] | None = None,
    routing_updater: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    execution_mode_getter: Callable[[], dict[str, Any]] | None = None,
    execution_mode_setter: Callable[..., dict[str, Any]] | None = None,
    state_dir: Path | None = None,
    bot_roster: Any = None,
) -> None:
    """Register Nexus WebUI v1 REST routes for composer models, groups, pins, workspace cwd/reveal, and approvals."""
    _register_composer_model_routes(
        app,
        store=store,
        model_selector=model_selector,
        routing_provider=routing_provider,
        routing_updater=routing_updater,
        state_dir=state_dir,
    )
    _register_session_group_and_pin_routes(app, store=store, bot_roster=bot_roster)
    _register_footer_workspace_and_approval_routes(
        app,
        store=store,
        state_dir=state_dir,
        execution_mode_getter=execution_mode_getter,
        execution_mode_setter=execution_mode_setter,
    )


__all__ = [
    "APPROVAL_MODE_KEY",
    "approval_mode_matches_autonomy",
    "autonomy_to_approval_mode",
    "load_model_options_map",
    "load_persisted_approval_mode",
    "register_nexus_v1_routes",
    "sync_approval_mode_from_autonomy",
]
