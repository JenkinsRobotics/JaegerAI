"""Owner-local aiohttp routes for unified memory transparency and project memory scope (P2-6).

Exposes:
- GET    /v1/memory/records                 (list/filter/search across facts, learning, wiki)
- GET    /v1/memory/records/{record_id}/why (provenance, reason, optional source turn excerpt)
- GET    /v1/memory/records/{record_id}     (inspect one unified record)
- PATCH  /v1/memory/records/{record_id}     (edit text/scope/project_id/reason; emits memory.updated)
- DELETE /v1/memory/records/{record_id}     (forget record; emits memory.updated)
- POST   /v1/memory/citations               (emit memory.cited for a turn)
- GET    /v1/projects/{project_id}/memory-scope
- PUT    /v1/projects/{project_id}/memory-scope
"""

from __future__ import annotations

import logging

import asyncio
from typing import Any, Callable, Sequence
from urllib.parse import unquote

from aiohttp import web

logger = logging.getLogger(__name__)

from jaeger_memory.transparency import (
    MemoryTransparencyService,
    TransparencyError,
)

from .routes_helpers import emit_global, owner_local_only, strict_json_object

_NOT_FOUND_CODES = frozenset({"not_found"})


def _error_response(exc: TransparencyError) -> web.Response:
    status = 404 if exc.code in _NOT_FOUND_CODES else 400
    return web.json_response({"ok": False, "code": exc.code, "error": str(exc)}, status=status)


def emit_memory_updated(
    global_bus: Any,
    *,
    records: Sequence[str],
    action: str,
    session_id: str | None = None,
    turn_id: str | None = None,
) -> None:
    """Publish a memory.updated event on the gateway GlobalEventBus."""
    emit_global(
        global_bus,
        "memory.updated",
        {
            "session_id": session_id,
            "turn_id": turn_id,
            "records": list(records),
            "action": action,
        },
    )


def emit_memory_cited(
    global_bus: Any,
    *,
    records: Sequence[str],
    turn_id: str | None = None,
    session_id: str | None = None,
) -> None:
    """Publish a memory.cited event on the gateway GlobalEventBus."""
    emit_global(
        global_bus,
        "memory.cited",
        {
            "session_id": session_id,
            "turn_id": turn_id,
            "records": list(records),
        },
    )


def _make_turn_excerpt_resolver(store: Any) -> Callable[[str, str | None], str | None]:
    def _resolve(session_id: str, turn_id: str | None) -> str | None:
        if store is None or not session_id:
            return None
        getter = getattr(store, "get_messages", None) or getattr(store, "list_messages", None)
        if getter is None:
            return None
        try:
            messages = getter(session_id)
        except Exception:  # noqa: BLE001
            logger.warning("Failed to resolve turn excerpt for session %s", session_id, exc_info=True)
            return None
        if not messages:
            return None
        if turn_id:
            for msg in reversed(messages):
                if isinstance(msg, dict) and str(msg.get("id") or msg.get("turn_id") or "") == turn_id:
                    content = str(msg.get("content") or msg.get("text") or "").strip()
                    if content:
                        return content[:400]
        for msg in reversed(messages):
            if isinstance(msg, dict) and msg.get("role") == "user":
                content = str(msg.get("content") or msg.get("text") or "").strip()
                if content:
                    return content[:400]
        return None

    return _resolve


def register_memory_transparency_routes(
    app: web.Application,
    *,
    store: Any = None,
    global_bus: Any = None,
    memory_store: Any = None,
    learning_store: Any = None,
    wiki_store: Any = None,
    transparency_service: MemoryTransparencyService | None = None,
) -> MemoryTransparencyService:
    """Register owner-local /v1/memory/records* and /v1/projects/{pid}/memory-scope routes."""
    service = transparency_service or MemoryTransparencyService(
        memory_store=memory_store,
        learning_store=learning_store,
        wiki_store=wiki_store,
        turn_excerpt_resolver=_make_turn_excerpt_resolver(store),
    )

    def _owner_guard(request: web.Request) -> web.Response | None:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Local owner access required."}, status=403)
        return None

    async def list_records(request: web.Request) -> web.Response:
        guard = _owner_guard(request)
        if guard is not None:
            return guard
        scope = (request.query.get("scope") or "").strip() or None
        project_id = (request.query.get("project_id") or "").strip() or None
        kind = (request.query.get("kind") or "").strip() or None
        q = (request.query.get("q") or request.query.get("query") or "").strip() or None
        respect_mode = (request.query.get("respect_project_mode") or "").lower() in ("1", "true", "yes")
        try:
            limit = int(request.query.get("limit", "100"))
        except ValueError:
            return web.json_response({"ok": False, "error": "limit must be an integer"}, status=400)
        try:
            records = await asyncio.to_thread(
                service.list_records,
                scope=scope,
                project_id=project_id,
                kind=kind,
                query=q,
                limit=limit,
                respect_project_mode=respect_mode,
            )
        except TransparencyError as exc:
            return _error_response(exc)
        return web.json_response(
            {"ok": True, "records": [r.to_dict() for r in records], "count": len(records)},
            headers={"Cache-Control": "no-store"},
        )

    async def get_record(request: web.Request) -> web.Response:
        guard = _owner_guard(request)
        if guard is not None:
            return guard
        record_id = unquote(request.match_info["record_id"])
        try:
            record = await asyncio.to_thread(service.get_record, record_id)
        except TransparencyError as exc:
            return _error_response(exc)
        if record is None:
            return web.json_response({"ok": False, "code": "not_found", "error": "Memory record not found"}, status=404)
        return web.json_response({"ok": True, "record": record.to_dict()}, headers={"Cache-Control": "no-store"})

    async def explain_record(request: web.Request) -> web.Response:
        guard = _owner_guard(request)
        if guard is not None:
            return guard
        record_id = unquote(request.match_info["record_id"])
        try:
            explanation = await asyncio.to_thread(service.explain_record, record_id)
        except TransparencyError as exc:
            return _error_response(exc)
        return web.json_response(
            {"ok": True, "explanation": explanation.to_dict()},
            headers={"Cache-Control": "no-store"},
        )

    async def update_record(request: web.Request) -> web.Response:
        guard = _owner_guard(request)
        if guard is not None:
            return guard
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        record_id = unquote(request.match_info["record_id"])
        text = body.get("text") if "text" in body else None
        scope = body.get("scope") if "scope" in body else None
        project_id = body.get("project_id") if "project_id" in body else None
        reason = body.get("reason") if "reason" in body else None
        if text is None and scope is None and project_id is None and reason is None:
            return web.json_response({"ok": False, "error": "No updatable fields provided"}, status=400)
        try:
            updated = await asyncio.to_thread(
                service.update_record,
                record_id,
                text=str(text) if text is not None else None,
                scope=str(scope) if scope is not None else None,
                project_id=str(project_id) if project_id is not None else None,
                reason=str(reason) if reason is not None else None,
            )
        except TransparencyError as exc:
            return _error_response(exc)
        emit_memory_updated(
            global_bus,
            records=[updated.id],
            action="updated",
            session_id=str(body["session_id"]) if body.get("session_id") else updated.source_session_id,
            turn_id=str(body["turn_id"]) if body.get("turn_id") else updated.source_turn_id,
        )
        return web.json_response({"ok": True, "record": updated.to_dict()}, headers={"Cache-Control": "no-store"})

    async def delete_record(request: web.Request) -> web.Response:
        guard = _owner_guard(request)
        if guard is not None:
            return guard
        record_id = unquote(request.match_info["record_id"])
        cascade = request.query.get("cascade", "true").lower() not in ("0", "false", "no")
        try:
            result = await asyncio.to_thread(service.forget_record, record_id, cascade=cascade)
        except TransparencyError as exc:
            return _error_response(exc)
        emit_memory_updated(
            global_bus,
            records=result["removed"],
            action="forgotten",
            session_id=(request.query.get("session_id") or "").strip() or None,
            turn_id=(request.query.get("turn_id") or "").strip() or None,
        )
        return web.json_response({"ok": True, **result}, headers={"Cache-Control": "no-store"})

    async def record_citations(request: web.Request) -> web.Response:
        guard = _owner_guard(request)
        if guard is not None:
            return guard
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        raw_records = body.get("records")
        if not isinstance(raw_records, list) or not all(isinstance(r, str) and r.strip() for r in raw_records):
            return web.json_response({"ok": False, "error": "records must be a list of non-empty record ids"}, status=400)
        turn_id = str(body.get("turn_id") or "").strip() or None
        session_id = str(body.get("session_id") or "").strip() or None
        emit_memory_cited(global_bus, records=raw_records, turn_id=turn_id, session_id=session_id)
        return web.json_response({"ok": True, "records": raw_records, "turn_id": turn_id, "session_id": session_id})

    async def get_project_scope(request: web.Request) -> web.Response:
        guard = _owner_guard(request)
        if guard is not None:
            return guard
        project_id = unquote(request.match_info["project_id"])
        try:
            result = await asyncio.to_thread(service.get_project_memory_scope, project_id)
        except TransparencyError as exc:
            return _error_response(exc)
        return web.json_response({"ok": True, **result}, headers={"Cache-Control": "no-store"})

    async def put_project_scope(request: web.Request) -> web.Response:
        guard = _owner_guard(request)
        if guard is not None:
            return guard
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        project_id = unquote(request.match_info["project_id"])
        mode = str(body.get("mode") or "").strip()
        try:
            result = await asyncio.to_thread(service.set_project_memory_scope, project_id, mode)
        except TransparencyError as exc:
            return _error_response(exc)
        emit_global(global_bus, "memory.scope_changed", result)
        return web.json_response({"ok": True, **result}, headers={"Cache-Control": "no-store"})

    app.router.add_get("/v1/memory/records", list_records)
    app.router.add_post("/v1/memory/citations", record_citations)
    app.router.add_get(r"/v1/memory/records/{record_id:.+}/why", explain_record)
    app.router.add_get(r"/v1/memory/records/{record_id:.+}", get_record)
    app.router.add_patch(r"/v1/memory/records/{record_id:.+}", update_record)
    app.router.add_delete(r"/v1/memory/records/{record_id:.+}", delete_record)
    app.router.add_get(r"/v1/projects/{project_id}/memory-scope", get_project_scope)
    app.router.add_put(r"/v1/projects/{project_id}/memory-scope", put_project_scope)
    return service


__all__ = [
    "emit_memory_cited",
    "emit_memory_updated",
    "register_memory_transparency_routes",
]
