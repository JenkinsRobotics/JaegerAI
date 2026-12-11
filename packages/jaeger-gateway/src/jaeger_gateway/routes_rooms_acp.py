"""Modular aiohttp routes for Group Rooms, Context Channels, 1-file TEAM.md Packs & ACP Coding Agents."""

from __future__ import annotations

import asyncio
from typing import Any, Mapping

from aiohttp import web

from jaeger_rooms import RoomError

from .routes_helpers import emit_global, is_owner_actor, optional_json_body, owner_local_only, strict_json_object


def _err_resp(exc: Exception) -> web.Response:
    if isinstance(exc, RoomError):
        return web.json_response({"ok": False, "code": exc.code, "error": str(exc)}, status=exc.status)
    return web.json_response({"ok": False, "error": str(exc)}, status=400)


def register_rooms_acp_routes(
    app: web.Application,
    *,
    grokbot_team: Mapping[str, Any] | None = None,
    global_bus: Any = None,
    store: Any = None,
) -> None:
    """Register `/v1/rooms*`, `/v1/team-packs/*`, and `/v1/acp/*`."""
    ctx = dict(grokbot_team or {})
    rooms = ctx.get("rooms")
    room_poster = ctx.get("post_room_message")
    pack_importer = ctx.get("import_team_pack")
    pack_exporter = ctx.get("export_team_pack")
    acp_bridge = ctx.get("acp_bridge")

    # ── Group Rooms & Context Channels ───────────────────────────────────────
    async def list_rooms_route(request: web.Request) -> web.Response:
        if rooms is None:
            return web.json_response({"ok": False, "error": "Group rooms unavailable"}, status=503)
        kind = (request.query.get("kind") or "").strip() or None
        items = []
        for rm in rooms.list_rooms(kind=kind):
            d = rm.to_dict()
            if global_bus is not None:
                d["badge"] = global_bus.chat_badge(rm.room_id)
            items.append(d)
        return web.json_response({"ok": True, "rooms": items, "count": len(items)})

    async def create_room_route(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Owner authentication required"}, status=403)
        if rooms is None:
            return web.json_response({"ok": False, "error": "Group rooms unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            rm = rooms.upsert_room(
                name=str(body.get("name") or ""),
                members=body.get("members") or (),
                slug=str(body.get("slug") or ""),
                kind=str(body.get("kind") or "group"),
                description=str(body.get("description") or ""),
                working_folder=str(body.get("working_folder") or ""),
                shared_instructions=str(body.get("shared_instructions") or ""),
                lead_bot_id=str(body.get("lead_bot_id") or ""),
                auto_route=bool(body.get("auto_route", True)),
                max_rounds=int(body.get("max_rounds") or 3),
                max_replies=int(body.get("max_replies") or 10),
                pinned=bool(body.get("pinned", False)),
                room_id=str(body.get("room_id") or ""),
            )
            emit_global(global_bus, "room.updated", {"room_id": rm.room_id, "slug": rm.slug})
            return web.json_response({"ok": True, "room": rm.to_dict()}, status=201)
        except Exception as exc:  # noqa: BLE001
            return _err_resp(exc)

    async def get_room_route(request: web.Request) -> web.Response:
        if rooms is None:
            return web.json_response({"ok": False, "error": "Group rooms unavailable"}, status=503)
        rm = rooms.get(request.match_info["room_id"])
        if rm is None:
            return web.json_response({"ok": False, "error": "Room not found"}, status=404)
        d = rm.to_dict()
        if global_bus is not None:
            d["badge"] = global_bus.chat_badge(rm.room_id)
        return web.json_response({"ok": True, "room": d})

    async def delete_room_route(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Owner authentication required"}, status=403)
        if rooms is None:
            return web.json_response({"ok": False, "error": "Group rooms unavailable"}, status=503)
        rid = request.match_info["room_id"]
        if not rooms.delete_room(rid):
            return web.json_response({"ok": False, "error": "Room not found"}, status=404)
        emit_global(global_bus, "room.deleted", {"room_id": rid})
        return web.json_response({"ok": True, "deleted": True, "room_id": rid})

    async def list_room_messages_route(request: web.Request) -> web.Response:
        if rooms is None:
            return web.json_response({"ok": False, "error": "Group rooms unavailable"}, status=503)
        rm = rooms.get(request.match_info["room_id"])
        if rm is None:
            return web.json_response({"ok": False, "error": "Room not found"}, status=404)
        limit = int(request.query.get("limit") or "100")
        msgs = [m.to_dict() for m in rooms.list_messages(rm.room_id, limit=limit)]
        return web.json_response({"ok": True, "room": rm.to_dict(), "messages": msgs, "count": len(msgs)})

    async def post_room_message_route(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Owner authentication required"}, status=403)
        if room_poster is None:
            return web.json_response({"ok": False, "error": "Room poster unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        rid = request.match_info["room_id"]
        try:
            res = await asyncio.to_thread(
                room_poster,
                rid,
                sender=str(body.get("sender") or "owner"),
                text=str(body.get("text") or body.get("content") or ""),
                sender_kind=str(body.get("sender_kind") or "user"),
                reply_to_id=str(body.get("reply_to_id") or ""),
                async_turn=bool(body.get("async_turn", True)),
            )
            status = 201 if res.get("ok") else 400
            return web.json_response(res, status=status)
        except Exception as exc:  # noqa: BLE001
            return _err_resp(exc)

    async def react_room_message_route(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Owner authentication required"}, status=403)
        if rooms is None:
            return web.json_response({"ok": False, "error": "Group rooms unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        try:
            msg = rooms.toggle_reaction(
                request.match_info["room_id"],
                request.match_info["entry_id"],
                emoji=str(body.get("emoji") or ""),
                actor=str(body.get("actor") or "owner"),
            )
            emit_global(global_bus, "room.reaction", {"room_id": msg.room_id, "entry_id": msg.entry_id})
            return web.json_response({"ok": True, "message": msg.to_dict()})
        except Exception as exc:  # noqa: BLE001
            return _err_resp(exc)

    # ── 1-File TEAM.md Packs ─────────────────────────────────────────────────
    async def import_team_pack_route(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Owner authentication required"}, status=403)
        if pack_importer is None:
            return web.json_response({"ok": False, "error": "Team pack importer unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        md = str(body.get("markdown") or body.get("content") or "")
        try:
            res = await asyncio.to_thread(pack_importer, md)
            return web.json_response(res, status=201)
        except Exception as exc:  # noqa: BLE001
            return _err_resp(exc)

    async def export_team_pack_route(request: web.Request) -> web.Response:
        if pack_exporter is None:
            return web.json_response({"ok": False, "error": "Team pack exporter unavailable"}, status=503)
        name = (request.query.get("name") or "Jaeger Team").strip()
        md = pack_exporter(name=name)
        if (request.query.get("format") or "").lower() == "markdown":
            return web.Response(text=md, content_type="text/markdown")
        return web.json_response({"ok": True, "name": name, "markdown": md})

    # ── Wave 3 ACP External Coding Agents ────────────────────────────────────
    async def list_acp_agents_route(_request: web.Request) -> web.Response:
        if acp_bridge is None:
            return web.json_response({"ok": True, "agents": [], "count": 0, "available": False})
        agents = acp_bridge.list_agents()
        return web.json_response({"ok": True, "agents": agents, "count": len(agents), "available": True})

    async def discover_acp_agents_route(_request: web.Request) -> web.Response:
        if acp_bridge is None:
            return web.json_response({"ok": False, "error": "ACP bridge unavailable"}, status=503)
        agents = await asyncio.to_thread(acp_bridge.discover, True)
        return web.json_response({"ok": True, "agents": agents, "count": len(agents)})

    async def run_acp_route(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Owner authentication required"}, status=403)
        if acp_bridge is None:
            return web.json_response({"ok": False, "error": "ACP bridge unavailable"}, status=503)
        body = await optional_json_body(request)
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return web.json_response({"ok": False, "error": "prompt is required"}, status=400)
        try:
            res = await asyncio.to_thread(
                acp_bridge.run_prompt,
                agent_ids=body.get("agent_ids") or ([str(body["agent_id"])] if body.get("agent_id") else None),
                prompt=prompt,
                cwd=str(body.get("cwd") or "") or None,
                thread_id=str(body.get("thread_id") or ""),
                use_worktree=bool(body.get("use_worktree", False)),
                timeout_s=float(body.get("timeout_s") or 120.0),
            )
            return web.json_response(res, status=200 if res.get("ok") else 502)
        except Exception as exc:  # noqa: BLE001
            return _err_resp(exc)

    async def acp_continuation_route(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "ACP continuation requires the local owner."}, status=403)
        if store is None:
            return web.json_response({"ok": False, "error": "ACP continuation unavailable."}, status=503)
        session_id, agent_id = request.match_info["session_id"], request.match_info["agent_id"]
        if request.method == "POST":
            body = await strict_json_object(request)
            if isinstance(body, web.Response):
                return body
            request_id = body.get("request_id")
            if not isinstance(request_id, str) or not request_id:
                return web.json_response({"ok": False, "error": "The reviewed request_id is required."}, status=400)
            reviewed = await asyncio.to_thread(store.review_acp_dispatch, session_id, agent_id, request_id)
            if not reviewed:
                return web.json_response({"ok": False, "error": "That receipt is no longer current or is still running."}, status=409)
        receipt = await asyncio.to_thread(store.acp_continuation, session_id, agent_id)
        return web.json_response({"ok": True, "receipt": receipt})

    app.router.add_get("/v1/rooms", list_rooms_route)
    app.router.add_post("/v1/rooms", create_room_route)
    app.router.add_get("/v1/rooms/{room_id}", get_room_route)
    app.router.add_delete("/v1/rooms/{room_id}", delete_room_route)
    app.router.add_get("/v1/rooms/{room_id}/messages", list_room_messages_route)
    app.router.add_post("/v1/rooms/{room_id}/messages", post_room_message_route)
    app.router.add_post("/v1/rooms/{room_id}/messages/{entry_id}/reactions", react_room_message_route)
    app.router.add_post("/v1/team-packs/import", import_team_pack_route)
    app.router.add_get("/v1/team-packs/export", export_team_pack_route)
    app.router.add_get("/v1/acp/agents", list_acp_agents_route)
    app.router.add_post("/v1/acp/discover", discover_acp_agents_route)
    app.router.add_post("/v1/acp/run", run_acp_route)
    continuation_path = "/v1/sessions/{session_id}/acp-continuation/{agent_id}"
    app.router.add_get(continuation_path, acp_continuation_route)
    app.router.add_post(continuation_path, acp_continuation_route)


__all__ = ["register_rooms_acp_routes"]
