"""Core `/v1/groups` GroupChat CRUD & guarded message-relay API (independent of `compat/hermes`).

Mounts SQLite WAL-backed GroupChat endpoints ready for Nexus GroupChat UI integration:
- Group CRUD (`GET/POST /v1/groups`, `GET/PATCH/DELETE /v1/groups/{group_id}`)
- Member management (`POST /v1/groups/{group_id}/members`, `DELETE .../members/{member_id}`)
- Monotonic message log (`GET/POST /v1/groups/{group_id}/messages`)
- Guarded message relay (`POST /v1/groups/{group_id}/relay`, `POST /v1/groups/{group_id}/stop`)
  with fail-closed E-Stop checking, hop-count limits, relay-chain cycle detection, and
  idempotency conflict protection.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aiohttp import web

from .core_groups_store import (
    CoreGroupStore,
    GroupRelayGuardError,
    is_group_estop_active,
)
from .group_settings import (
    CONVERSATION_MODES,
    SPEAKER_SELECTIONS,
    GroupPresetsStore,
    load_group_room_settings,
    save_group_room_settings,
)
from .routes_helpers import (
    emit_global,
    has_owner_access,
    is_owner_actor,
    optional_json_body,
    strict_json_object,
)

CORE_GROUP_STORE_KEY: web.AppKey[CoreGroupStore] = web.AppKey("core_group_store", CoreGroupStore)
CORE_GROUPS_CONFIG_KEY: web.AppKey[dict[str, Any]] = web.AppKey("core_groups_config", dict)


def _err(status: int, code: str, message: str) -> web.Response:
    return web.json_response({"ok": False, "code": code, "error": message}, status=status)


def _register_group_crud_routes(app: web.Application, cfg: dict[str, Any]) -> None:
    async def list_groups(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return _err(403, "forbidden", "Owner access required")
        inc = request.query.get("include_archived", "").lower() in {"1", "true", "yes"}
        try:
            limit = int(request.query.get("limit", "100"))
        except ValueError:
            return _err(400, "invalid_argument", "limit must be an integer")
        groups = await asyncio.to_thread(cfg["store"].list_groups, include_archived=inc, limit=limit)
        return web.json_response({"ok": True, "groups": groups, "count": len(groups)})

    async def create_group(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            group = await asyncio.to_thread(
                cfg["store"].create_group,
                name=body.get("name"),
                description=body.get("description", ""),
                group_id=body.get("group_id"),
                max_hops=body.get("max_hops"),
                members=body.get("members"),
                metadata=body.get("metadata"),
            )
        except FileExistsError as exc:
            return _err(409, "already_exists", str(exc))
        except ValueError as exc:
            return _err(400, "invalid_argument", str(exc))
        emit_global(cfg["bus"], "groups.created", {"group_id": group["group_id"]})
        return web.json_response({"ok": True, "group": group}, status=201)

    async def get_group(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return _err(403, "forbidden", "Owner access required")
        group = await asyncio.to_thread(cfg["store"].get_group, request.match_info["group_id"])
        return web.json_response({"ok": True, "group": group}) if group else _err(404, "not_found", "Group not found")

    async def patch_group(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            group = await asyncio.to_thread(cfg["store"].update_group, request.match_info["group_id"], body)
        except ValueError as exc:
            return _err(400, "invalid_argument", str(exc))
        if group is None:
            return _err(404, "not_found", "Group not found")
        emit_global(cfg["bus"], "groups.updated", {"group_id": group["group_id"]})
        return web.json_response({"ok": True, "group": group})

    async def delete_group(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        gid = request.match_info["group_id"]
        if not await asyncio.to_thread(cfg["store"].delete_group, gid):
            return _err(404, "not_found", "Group not found")
        emit_global(cfg["bus"], "groups.deleted", {"group_id": gid})
        return web.json_response({"ok": True, "deleted": True, "group_id": gid})

    async def upsert_member(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            group = await asyncio.to_thread(cfg["store"].upsert_member, request.match_info["group_id"], body)
        except ValueError as exc:
            return _err(400, "invalid_argument", str(exc))
        return web.json_response({"ok": True, "group": group}) if group else _err(404, "not_found", "Group not found")

    async def remove_member(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        group = await asyncio.to_thread(
            cfg["store"].remove_member, request.match_info["group_id"], request.match_info["member_id"]
        )
        return web.json_response({"ok": True, "group": group}) if group else _err(404, "not_found", "Group not found")

    app.router.add_get("/v1/groups", list_groups)
    app.router.add_post("/v1/groups", create_group)
    app.router.add_get("/v1/groups/presets", _build_get_presets(cfg))
    app.router.add_post("/v1/groups/presets", _build_save_preset(cfg))
    app.router.add_get("/v1/groups/{group_id}", get_group)
    app.router.add_patch("/v1/groups/{group_id}", patch_group)
    app.router.add_delete("/v1/groups/{group_id}", delete_group)
    app.router.add_get("/v1/groups/{group_id}/settings", _build_get_group_settings(cfg))
    app.router.add_patch("/v1/groups/{group_id}/settings", _build_patch_group_settings(cfg))
    app.router.add_post("/v1/groups/{group_id}/members", upsert_member)
    app.router.add_delete("/v1/groups/{group_id}/members/{member_id}", remove_member)


def _build_get_presets(cfg: dict[str, Any]) -> Any:
    async def get_presets(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return _err(403, "forbidden", "Owner access required")
        data = await asyncio.to_thread(GroupPresetsStore(cfg.get("state_dir")).load_all)
        return web.json_response({
            "ok": True,
            "modes": list(CONVERSATION_MODES),
            "speaker_selections": list(SPEAKER_SELECTIONS),
            **data,
        })

    return get_presets


def _build_save_preset(cfg: dict[str, Any]) -> Any:
    async def save_preset(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        store = GroupPresetsStore(cfg.get("state_dir"))
        if body.get("set_global_defaults") is True and isinstance(body.get("settings"), dict):
            defaults = await asyncio.to_thread(store.save_global_defaults, body["settings"])
            return web.json_response({"ok": True, "global_defaults": defaults.to_dict()})
        settings_obj = body.get("settings")
        if not isinstance(settings_obj, dict):
            return _err(400, "invalid_argument", "settings object is required")
        entry = await asyncio.to_thread(
            store.upsert_preset,
            preset_id=str(body.get("id") or body.get("name") or "preset"),
            name=str(body.get("name") or "Custom Preset"),
            description=str(body.get("description") or ""),
            settings=settings_obj,
        )
        return web.json_response({"ok": True, "preset": entry}, status=201)

    return save_preset


def _build_get_group_settings(cfg: dict[str, Any]) -> Any:
    async def get_settings(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return _err(403, "forbidden", "Owner access required")
        gid = request.match_info["group_id"]
        group = await asyncio.to_thread(cfg["store"].get_group, gid)
        if group is None:
            return _err(404, "not_found", "Group not found")
        sid = str((group.get("metadata") or {}).get("session_id") or "")
        settings = await asyncio.to_thread(
            load_group_room_settings,
            cfg["store"],
            cfg.get("session_store"),
            group_id=gid,
            session_id=sid,
            state_dir=cfg.get("state_dir"),
        )
        return web.json_response({"ok": True, "group": group, "settings": settings.to_dict()})

    return get_settings


def _build_patch_group_settings(cfg: dict[str, Any]) -> Any:
    async def patch_settings(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        gid = request.match_info["group_id"]
        group = await asyncio.to_thread(cfg["store"].get_group, gid)
        if group is None:
            return _err(404, "not_found", "Group not found")
        sid = str((group.get("metadata") or {}).get("session_id") or "")
        updated = await asyncio.to_thread(
            save_group_room_settings,
            cfg["store"],
            cfg.get("session_store"),
            group_id=gid,
            session_id=sid,
            patch=body,
            state_dir=cfg.get("state_dir"),
        )
        refreshed = await asyncio.to_thread(cfg["store"].get_group, gid)
        emit_global(cfg["bus"], "groups.updated", {"group_id": gid, "settings": updated.to_dict()})
        hub = cfg.get("hub")
        if hub is not None and sid and callable(getattr(hub, "publish", None)):
            hub.publish(sid, "group.settings_updated", {"group_id": gid, "settings": updated.to_dict()})
        return web.json_response({"ok": True, "group": refreshed, "settings": updated.to_dict()})

    return patch_settings


def _register_group_message_routes(app: web.Application, cfg: dict[str, Any]) -> None:
    async def list_messages(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return _err(403, "forbidden", "Owner access required")
        try:
            after_seq = int(request.query.get("after_seq", "0"))
            limit = int(request.query.get("limit", "100"))
        except ValueError:
            return _err(400, "invalid_argument", "after_seq and limit must be integers")
        msgs = await asyncio.to_thread(
            cfg["store"].list_messages, request.match_info["group_id"], after_seq=after_seq, limit=limit
        )
        if msgs is None:
            return _err(404, "not_found", "Group not found")
        return web.json_response({"ok": True, "messages": msgs, "count": len(msgs)})

    async def _handle_send(request: web.Request, *, is_relay: bool) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        if is_relay and await asyncio.to_thread(is_group_estop_active, cfg["state_dir"], cfg["governor"]):
            return _err(423, "estop_active", "Group message relay blocked while E-Stop is active.")
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        gid = request.match_info["group_id"]
        try:
            msg, replayed = await asyncio.to_thread(
                cfg["store"].append_message,
                gid,
                sender_id=body.get("sender_id") or ("" if is_relay else "owner"),
                content=body.get("content"),
                sender_kind=body.get("sender_kind", "agent" if is_relay else "human"),
                hop_count=body.get("hop_count", 0),
                relay_chain=body.get("relay_chain") or (),
                origin_message_id=body.get("origin_message_id", ""),
                idempotency_key=body.get("idempotency_key", ""),
                mentions=body.get("mentions"),
                metadata=body.get("metadata"),
                is_relay=is_relay,
            )
        except GroupRelayGuardError as exc:
            return _err(exc.status, exc.code, str(exc))
        except ValueError as exc:
            return _err(400, "invalid_argument", str(exc))
        dispatched: Any = None
        relay_dispatcher = cfg["relay_dispatcher"]
        if is_relay and not replayed and relay_dispatcher is not None:
            group = await asyncio.to_thread(cfg["store"].get_group, gid)
            maybe = relay_dispatcher(group or {"group_id": gid}, msg)
            dispatched = await maybe if asyncio.iscoroutine(maybe) else maybe
        if not replayed:
            emit_global(cfg["bus"], "groups.relay" if is_relay else "groups.message", {"group_id": gid, "message": msg})
        payload: dict[str, Any] = {"ok": True, "message": msg, "replayed": replayed}
        if is_relay:
            payload["dispatched"] = dispatched
        return web.json_response(payload, status=200 if replayed else 201)

    async def post_message(request: web.Request) -> web.Response:
        return await _handle_send(request, is_relay=False)

    async def relay_message(request: web.Request) -> web.Response:
        return await _handle_send(request, is_relay=True)

    async def stop_group(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        body = await optional_json_body(request)
        gid = request.match_info["group_id"]
        keep_active = isinstance(body, dict) and body.get("keep_active") is True
        group = await asyncio.to_thread(cfg["store"].get_group, gid)
        if group is None:
            return _err(404, "not_found", "Group not found")
        if not keep_active:
            group = await asyncio.to_thread(cfg["store"].update_group, gid, {"status": "stopped"})
        cancelled_info: dict[str, Any] = {}
        sid = str((group.get("metadata") or {}).get("session_id") or f"sess_group_{gid}")
        coord = cfg.get("coordinator")
        if coord is not None and callable(getattr(coord, "cancel_active", None)):
            cancelled_info = coord.cancel_active(sid, reason="Group stopped by owner", cancel_queued=True)
        emit_global(cfg["bus"], "groups.stopped", {"group_id": gid, "cancelled": cancelled_info})
        return web.json_response({"ok": True, "group": group, "cancelled": cancelled_info})

    async def pause_or_resume_group(request: web.Request, *, paused: bool) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        await optional_json_body(request)
        gid = request.match_info["group_id"]
        group = await asyncio.to_thread(cfg["store"].get_group, gid)
        if group is None:
            return _err(404, "not_found", "Group not found")
        if not paused and group.get("status") == "stopped":
            group = await asyncio.to_thread(cfg["store"].update_group, gid, {"status": "active"})
        sid = str((group.get("metadata") or {}).get("session_id") or "")
        settings = await asyncio.to_thread(
            save_group_room_settings,
            cfg["store"],
            cfg.get("session_store"),
            group_id=gid,
            session_id=sid,
            patch={"room_paused": paused},
            state_dir=cfg.get("state_dir"),
        )
        if paused and cfg.get("coordinator") is not None and sid and callable(getattr(cfg["coordinator"], "cancel_active", None)):
            cfg["coordinator"].cancel_active(sid, reason="Group paused by owner", cancel_queued=True)
        hub = cfg.get("hub")
        if hub is not None and sid and callable(getattr(hub, "publish", None)):
            hub.publish(sid, "group.settings_updated", {"group_id": gid, "settings": settings.to_dict()})
        return web.json_response({"ok": True, "group": group, "settings": settings.to_dict()})

    async def pause_group(request: web.Request) -> web.Response:
        return await pause_or_resume_group(request, paused=True)

    async def resume_group(request: web.Request) -> web.Response:
        return await pause_or_resume_group(request, paused=False)

    async def react_message(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        gid = request.match_info["group_id"]
        emoji = str(body.get("emoji") or "").strip()
        actor_id = str(body.get("actor_id") or "owner").strip()
        actor_name = str(body.get("actor_name") or "Owner").strip()
        target_msg_id = str(body.get("message_id") or "").strip()
        session_row_id = body.get("session_message_id")
        group = await asyncio.to_thread(cfg["store"].get_group, gid)
        if group is None:
            return _err(404, "not_found", "Group not found")
        sid = str((group.get("metadata") or {}).get("session_id") or "")
        updated_msg = None
        if target_msg_id and target_msg_id.startswith("gmsg_"):
            try:
                updated_msg = await asyncio.to_thread(
                    cfg["store"].toggle_reaction, gid, target_msg_id,
                    emoji=emoji, actor_id=actor_id, actor_name=actor_name,
                )
            except ValueError as exc:
                return _err(400, "invalid_argument", str(exc))
        reactions_list = _mirror_reaction_to_session_store(
            cfg.get("session_store"), sid, session_row_id or target_msg_id,
            emoji=emoji, actor_id=actor_id, actor_name=actor_name,
        )
        final_reactions = (updated_msg.get("metadata", {}).get("reactions") if updated_msg else None) or reactions_list
        hub = cfg.get("hub")
        if hub is not None and sid and callable(getattr(hub, "publish", None)):
            hub.publish(sid, "group.reaction", {
                "group_id": gid,
                "message_id": str(session_row_id or target_msg_id),
                "reactions": final_reactions,
            })
        return web.json_response({"ok": True, "reactions": final_reactions, "message": updated_msg})

    app.router.add_get("/v1/groups/{group_id}/messages", list_messages)
    app.router.add_post("/v1/groups/{group_id}/messages", post_message)
    app.router.add_post("/v1/groups/{group_id}/relay", relay_message)
    app.router.add_post("/v1/groups/{group_id}/stop", stop_group)
    app.router.add_post("/v1/groups/{group_id}/pause", pause_group)
    app.router.add_post("/v1/groups/{group_id}/resume", resume_group)
    app.router.add_post("/v1/groups/{group_id}/reactions", react_message)


def _mirror_reaction_to_session_store(
    session_store: Any,
    session_id: str,
    raw_message_id: Any,
    *,
    emoji: str,
    actor_id: str,
    actor_name: str,
) -> list[dict[str, Any]]:
    if session_store is None or not session_id or not hasattr(session_store, "_connect"):
        return []
    import json as _json

    clean_emoji = str(emoji or "").strip()[:16]
    if not clean_emoji:
        return []
    raw_str = str(raw_message_id or "").strip().removeprefix("msg_")
    if not raw_str.isdigit():
        return []
    mid_int = int(raw_str)
    with session_store._connect() as conn:
        row = conn.execute(
            "SELECT id, metadata_json FROM messages WHERE session_id = ? AND id = ?",
            (session_id, mid_int),
        ).fetchone()
        if row is None:
            return []
        meta = _json.loads(str(row["metadata_json"] or "{}"))
        reactions = list(meta.get("reactions") or []) if isinstance(meta.get("reactions"), list) else []
        updated: list[dict[str, Any]] = []
        matched = False
        for entry in reactions:
            if not isinstance(entry, dict) or str(entry.get("emoji") or "") != clean_emoji:
                if isinstance(entry, dict):
                    updated.append(dict(entry))
                continue
            matched = True
            actors = [dict(a) for a in (entry.get("actors") or []) if isinstance(a, dict)]
            if any(str(a.get("id") or "") == actor_id for a in actors):
                actors = [a for a in actors if str(a.get("id") or "") != actor_id]
            else:
                actors.append({"id": actor_id, "name": actor_name[:80]})
            if actors:
                updated.append({"emoji": clean_emoji, "actors": actors, "count": len(actors)})
        if not matched:
            updated.append({"emoji": clean_emoji, "actors": [{"id": actor_id, "name": actor_name[:80]}], "count": 1})
        meta["reactions"] = updated
        conn.execute("UPDATE messages SET metadata_json = ? WHERE id = ?", (_json.dumps(meta), mid_int))
        return updated


def register_core_groups_routes(
    app: web.Application,
    store_or_path: Any,
    *,
    group_store: CoreGroupStore | None = None,
    governor: Any = None,
    state_dir: Path | None = None,
    global_bus: Any = None,
    relay_dispatcher: Callable[[dict[str, Any], dict[str, Any]], Any] | None = None,
    coordinator: Any = None,
    hub: Any = None,
) -> CoreGroupStore:
    """Mount (or reconfigure) native `/v1/groups*` GroupChat CRUD and guarded relay endpoints."""
    repo = group_store or CoreGroupStore(store_or_path)
    session_store = store_or_path if hasattr(store_or_path, "get_session") else None
    app[CORE_GROUP_STORE_KEY] = repo
    shared_vals = {
        "store": repo,
        "session_store": session_store,
        "governor": governor,
        "state_dir": state_dir,
        "bus": global_bus,
        "relay_dispatcher": relay_dispatcher,
        "coordinator": coordinator,
        "hub": hub,
    }
    if CORE_GROUPS_CONFIG_KEY in app:
        app[CORE_GROUPS_CONFIG_KEY].update(shared_vals)
        return repo
    cfg: dict[str, Any] = dict(shared_vals)
    app[CORE_GROUPS_CONFIG_KEY] = cfg
    _register_group_crud_routes(app, cfg)
    _register_group_message_routes(app, cfg)
    return repo


__all__ = [
    "CORE_GROUP_STORE_KEY",
    "CoreGroupStore",
    "GroupRelayGuardError",
    "is_group_estop_active",
    "register_core_groups_routes",
]
