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
from .routes_helpers import (
    emit_global,
    has_owner_access,
    is_owner_actor,
    optional_json_body,
    strict_json_object,
)

CORE_GROUP_STORE_KEY: web.AppKey[CoreGroupStore] = web.AppKey("core_group_store", CoreGroupStore)


def _err(status: int, code: str, message: str) -> web.Response:
    return web.json_response({"ok": False, "code": code, "error": message}, status=status)


def _register_group_crud_routes(app: web.Application, gs: CoreGroupStore, bus: Any) -> None:
    async def list_groups(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return _err(403, "forbidden", "Owner access required")
        inc = request.query.get("include_archived", "").lower() in {"1", "true", "yes"}
        try:
            limit = int(request.query.get("limit", "100"))
        except ValueError:
            return _err(400, "invalid_argument", "limit must be an integer")
        groups = await asyncio.to_thread(gs.list_groups, include_archived=inc, limit=limit)
        return web.json_response({"ok": True, "groups": groups, "count": len(groups)})

    async def create_group(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            group = await asyncio.to_thread(
                gs.create_group,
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
        emit_global(bus, "groups.created", {"group_id": group["group_id"]})
        return web.json_response({"ok": True, "group": group}, status=201)

    async def get_group(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return _err(403, "forbidden", "Owner access required")
        group = await asyncio.to_thread(gs.get_group, request.match_info["group_id"])
        return web.json_response({"ok": True, "group": group}) if group else _err(404, "not_found", "Group not found")

    async def patch_group(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            group = await asyncio.to_thread(gs.update_group, request.match_info["group_id"], body)
        except ValueError as exc:
            return _err(400, "invalid_argument", str(exc))
        if group is None:
            return _err(404, "not_found", "Group not found")
        emit_global(bus, "groups.updated", {"group_id": group["group_id"]})
        return web.json_response({"ok": True, "group": group})

    async def delete_group(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        gid = request.match_info["group_id"]
        if not await asyncio.to_thread(gs.delete_group, gid):
            return _err(404, "not_found", "Group not found")
        emit_global(bus, "groups.deleted", {"group_id": gid})
        return web.json_response({"ok": True, "deleted": True, "group_id": gid})

    async def upsert_member(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            group = await asyncio.to_thread(gs.upsert_member, request.match_info["group_id"], body)
        except ValueError as exc:
            return _err(400, "invalid_argument", str(exc))
        return web.json_response({"ok": True, "group": group}) if group else _err(404, "not_found", "Group not found")

    async def remove_member(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        group = await asyncio.to_thread(
            gs.remove_member, request.match_info["group_id"], request.match_info["member_id"]
        )
        return web.json_response({"ok": True, "group": group}) if group else _err(404, "not_found", "Group not found")

    app.router.add_get("/v1/groups", list_groups)
    app.router.add_post("/v1/groups", create_group)
    app.router.add_get("/v1/groups/{group_id}", get_group)
    app.router.add_patch("/v1/groups/{group_id}", patch_group)
    app.router.add_delete("/v1/groups/{group_id}", delete_group)
    app.router.add_post("/v1/groups/{group_id}/members", upsert_member)
    app.router.add_delete("/v1/groups/{group_id}/members/{member_id}", remove_member)


def _register_group_message_routes(
    app: web.Application,
    gs: CoreGroupStore,
    *,
    governor: Any,
    state_dir: Path | None,
    bus: Any,
    relay_dispatcher: Callable[[dict[str, Any], dict[str, Any]], Any] | None,
) -> None:
    async def list_messages(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return _err(403, "forbidden", "Owner access required")
        try:
            after_seq = int(request.query.get("after_seq", "0"))
            limit = int(request.query.get("limit", "100"))
        except ValueError:
            return _err(400, "invalid_argument", "after_seq and limit must be integers")
        msgs = await asyncio.to_thread(
            gs.list_messages, request.match_info["group_id"], after_seq=after_seq, limit=limit
        )
        if msgs is None:
            return _err(404, "not_found", "Group not found")
        return web.json_response({"ok": True, "messages": msgs, "count": len(msgs)})

    async def _handle_send(request: web.Request, *, is_relay: bool) -> web.Response:
        if not has_owner_access(request):
            return _err(403, "forbidden", "Owner access required")
        if is_relay and await asyncio.to_thread(is_group_estop_active, state_dir, governor):
            return _err(423, "estop_active", "Group message relay blocked while E-Stop is active.")
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        gid = request.match_info["group_id"]
        try:
            msg, replayed = await asyncio.to_thread(
                gs.append_message,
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
        if is_relay and not replayed and relay_dispatcher is not None:
            group = await asyncio.to_thread(gs.get_group, gid)
            maybe = relay_dispatcher(group or {"group_id": gid}, msg)
            dispatched = await maybe if asyncio.iscoroutine(maybe) else maybe
        if not replayed:
            emit_global(bus, "groups.relay" if is_relay else "groups.message", {"group_id": gid, "message": msg})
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
        await optional_json_body(request)
        gid = request.match_info["group_id"]
        group = await asyncio.to_thread(gs.update_group, gid, {"status": "stopped"})
        if group is None:
            return _err(404, "not_found", "Group not found")
        emit_global(bus, "groups.stopped", {"group_id": gid})
        return web.json_response({"ok": True, "group": group})

    app.router.add_get("/v1/groups/{group_id}/messages", list_messages)
    app.router.add_post("/v1/groups/{group_id}/messages", post_message)
    app.router.add_post("/v1/groups/{group_id}/relay", relay_message)
    app.router.add_post("/v1/groups/{group_id}/stop", stop_group)


def register_core_groups_routes(
    app: web.Application,
    store_or_path: Any,
    *,
    group_store: CoreGroupStore | None = None,
    governor: Any = None,
    state_dir: Path | None = None,
    global_bus: Any = None,
    relay_dispatcher: Callable[[dict[str, Any], dict[str, Any]], Any] | None = None,
) -> CoreGroupStore:
    """Mount native `/v1/groups*` GroupChat CRUD and guarded relay endpoints."""
    repo = group_store or CoreGroupStore(store_or_path)
    app[CORE_GROUP_STORE_KEY] = repo
    _register_group_crud_routes(app, repo, global_bus)
    _register_group_message_routes(
        app, repo, governor=governor, state_dir=state_dir, bus=global_bus, relay_dispatcher=relay_dispatcher
    )
    return repo


__all__ = [
    "CORE_GROUP_STORE_KEY",
    "CoreGroupStore",
    "GroupRelayGuardError",
    "is_group_estop_active",
    "register_core_groups_routes",
]
