"""Conversation lifecycle HTTP routes (new-conversation, reset-context, retire, archive, unarchive, branch)."""

from __future__ import annotations

import asyncio
from typing import Any

from aiohttp import web

from .routes_helpers import external_session_guard, is_owner_actor, optional_json_body
from .runtime_modules.session_lifecycle import (
    archive_session,
    branch_conversation,
    new_conversation,
    reset_context_boundary,
    retire_session,
    unarchive_session,
)


def register_session_lifecycle_routes(
    app: web.Application,
    *,
    store: Any,
    hub: Any = None,
    coordinator: Any = None,
    global_bus: Any = None,
) -> None:
    """Register rc010 Workstream B session lifecycle routes."""
    del coordinator

    def _guard_owner(request: web.Request, sid: str) -> web.Response | None:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Session lifecycle requires owner access."}, status=403)
        return external_session_guard(store, request, sid)

    async def handle_new_conversation(request: web.Request) -> web.Response:
        sid = str(request.match_info["session_id"]).strip()
        blocked = _guard_owner(request, sid)
        if blocked is not None:
            return blocked
        body = await optional_json_body(request)
        title = str(body.get("title") or "").strip() or None
        agent_id = str(body.get("agent_id") or "").strip() or None
        try:
            res = await asyncio.to_thread(
                new_conversation, store, sid, title=title, agent_id=agent_id, hub=hub, global_bus=global_bus,
            )
        except KeyError:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        return web.json_response(res)

    async def handle_reset_context(request: web.Request) -> web.Response:
        sid = str(request.match_info["session_id"]).strip()
        blocked = _guard_owner(request, sid)
        if blocked is not None:
            return blocked
        body = await optional_json_body(request)
        reason = str(body.get("reason") or "owner_reset_context").strip()
        try:
            res = await asyncio.to_thread(
                reset_context_boundary, store, sid, reason=reason, hub=hub, global_bus=global_bus,
            )
        except KeyError:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        return web.json_response(res)

    async def handle_retire(request: web.Request) -> web.Response:
        sid = str(request.match_info["session_id"]).strip()
        blocked = _guard_owner(request, sid)
        if blocked is not None:
            return blocked
        body = await optional_json_body(request)
        reason = str(body.get("reason") or "").strip()
        try:
            res = await asyncio.to_thread(
                retire_session, store, sid, reason=reason, hub=hub, global_bus=global_bus,
            )
        except KeyError:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        return web.json_response(res)

    async def handle_archive(request: web.Request) -> web.Response:
        sid = str(request.match_info["session_id"]).strip()
        blocked = _guard_owner(request, sid)
        if blocked is not None:
            return blocked
        try:
            res = await asyncio.to_thread(archive_session, store, sid, hub=hub, global_bus=global_bus)
        except KeyError:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        return web.json_response(res)

    async def handle_unarchive(request: web.Request) -> web.Response:
        sid = str(request.match_info["session_id"]).strip()
        blocked = _guard_owner(request, sid)
        if blocked is not None:
            return blocked
        try:
            res = await asyncio.to_thread(unarchive_session, store, sid, hub=hub, global_bus=global_bus)
        except KeyError:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        return web.json_response(res)

    async def handle_branch(request: web.Request) -> web.Response:
        sid = str(request.match_info["session_id"]).strip()
        blocked = _guard_owner(request, sid)
        if blocked is not None:
            return blocked
        body = await optional_json_body(request)
        raw_mid = body.get("message_id")
        message_id: int | None = None
        if raw_mid is not None:
            if type(raw_mid) is not int or raw_mid < 1:
                return web.json_response({"ok": False, "error": "message_id must be a positive integer"}, status=400)
            message_id = raw_mid
        title = str(body.get("title") or "").strip() or None
        try:
            res = await asyncio.to_thread(branch_conversation, store, sid, message_id=message_id, title=title)
        except KeyError:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        return web.json_response(res)

    app.router.add_post("/v1/sessions/{session_id}/new-conversation", handle_new_conversation)
    app.router.add_post("/v1/sessions/{session_id}/reset-context", handle_reset_context)
    app.router.add_post("/v1/sessions/{session_id}/retire", handle_retire)
    app.router.add_post("/v1/sessions/{session_id}/archive", handle_archive)
    app.router.add_post("/v1/sessions/{session_id}/unarchive", handle_unarchive)
    app.router.add_post("/v1/sessions/{session_id}/branch", handle_branch)


__all__ = ["register_session_lifecycle_routes"]
