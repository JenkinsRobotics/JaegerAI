"""Modular aiohttp route registrations for conversation archive, deep research, memory facts, learning, goals, and wiki."""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote
from zipfile import BadZipFile

from aiohttp import web

from .conversation_archive import MAX_ZIP, ConversationArchive
from .routes_helpers import emit_global, owner_local_only, strict_json_object
from jaeger_memory.transparency import make_fact_record_id, make_learning_record_id
from .routes_memory_transparency import emit_memory_updated, register_memory_transparency_routes
import logging

logger = logging.getLogger(__name__)


def register_memory_research_routes(
    app: web.Application,
    *,
    store: Any,
    global_bus: Any = None,
    memory_store: Any = None,
    learning_store: Any = None,
    wiki_store: Any = None,
    on_goal_status_change: Callable[[str, str], dict[str, Any]] | None = None,
    research_runner: Callable[..., dict[str, Any]] | None = None,
    research_lister: Callable[..., list[dict[str, Any]]] | None = None,
) -> None:
    """Register `/v1/memory/*`, `/v1/research/*`, and `/v1/conversation-archive*` routes."""
    archive_instance: ConversationArchive | None = None
    transparency_service = register_memory_transparency_routes(
        app,
        store=store,
        global_bus=global_bus,
        memory_store=memory_store,
        learning_store=learning_store,
        wiki_store=wiki_store,
    )
    archive_upload = asyncio.Lock()

    def _conversation_archive() -> ConversationArchive:
        nonlocal archive_instance
        if archive_instance is None:
            archive_instance = ConversationArchive(store)
        return archive_instance

    def _archive_guard(request: web.Request) -> web.Response | None:
        origin = request.headers.get("Origin")
        if (
            not owner_local_only(request)
            or request.headers.get("X-Jaeger-Import") != "1"
            or request.headers.get("Sec-Fetch-Site") == "cross-site"
            or origin not in (None, f"{request.scheme}://{request.host}")
        ):
            return web.json_response({"ok": False, "error": "Import & Sync requires the local owner."}, status=403)
        return None

    async def conversation_upload(request: web.Request) -> web.Response:
        guard = _archive_guard(request)
        if guard is not None:
            return guard
        if request.content_type not in ("application/zip", "application/octet-stream"):
            return web.json_response({"ok": False, "error": "Choose a ChatGPT export or a ZIP of selected Codex rollouts."}, status=415)
        if request.content_length is not None and request.content_length > MAX_ZIP:
            return web.json_response({"ok": False, "error": "ZIP exceeds the 512 MiB upload limit."}, status=413)
        if archive_upload.locked():
            return web.json_response({"ok": False, "error": "Another import is in progress."}, status=409)
        async with archive_upload:
            preview = request.match_info["operation"] == "preview"
            try:
                with tempfile.TemporaryDirectory(prefix="jaeger-chat-import-", dir=store.db_path.parent) as temp:
                    path = Path(temp) / "export.zip"
                    size = 0
                    with path.open("wb") as target:
                        async for chunk in request.content.iter_chunked(256 * 1024):
                            size += len(chunk)
                            if size > MAX_ZIP:
                                return web.json_response({"ok": False, "error": "ZIP exceeds the 512 MiB upload limit."}, status=413)
                            target.write(chunk)
                    worker = asyncio.create_task(asyncio.to_thread(
                        lambda: _conversation_archive().reconcile(path, preview=preview, expected_sha256=request.headers.get("X-Jaeger-Export-SHA256", ""))
                    ))
                    try:
                        result = await asyncio.shield(worker)
                    except asyncio.CancelledError:
                        await asyncio.gather(worker, return_exceptions=True)
                        raise
            except (BadZipFile, ValueError, UnicodeError, RecursionError, NotImplementedError, RuntimeError) as exc:
                message = str(exc) if isinstance(exc, ValueError) and type(exc) is ValueError else "Invalid, encrypted, or unsupported ZIP export."
                return web.json_response({"ok": False, "error": message}, status=400)
        if result["batch"] is not None:
            emit_global(global_bus, "conversation_archive.imported", {
                "batch": result["batch"], "provider": result["provider"], "added": result["added"], "revised": result["revised"],
            })
        return web.json_response(result)

    async def conversation_archive_read(request: web.Request) -> web.Response:
        guard = _archive_guard(request)
        if guard is not None:
            return guard
        action = request.match_info.get("action") or "search"

        def read():
            archive = _conversation_archive()
            if action == "batches":
                return {"batches": archive.batches()}
            if action == "thread":
                return archive.read(int(request.match_info["id"]), after=max(0, int(request.query.get("after", "0"))))
            return {"results": archive.search(request.query.get("q", ""))}

        try:
            result = await asyncio.to_thread(read)
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid archive cursor."}, status=400)
        return web.json_response({"ok": result is not None, **(result or {})}, status=200 if result is not None else 404, headers={"Cache-Control": "no-store"})

    async def conversation_attachment(request: web.Request) -> web.Response:
        guard = _archive_guard(request)
        if guard is not None:
            return guard
        row = await asyncio.to_thread(lambda: _conversation_archive().attachment(int(request.match_info["id"])))
        if row is None:
            return web.Response(status=404)
        return web.Response(body=row["data"], content_type="application/octet-stream", headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(row["name"], safe=""),
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        })

    async def conversation_rollback(request: web.Request) -> web.Response:
        guard = _archive_guard(request)
        if guard is not None:
            return guard
        if archive_upload.locked():
            return web.json_response({"ok": False, "error": "An import is in progress."}, status=409)
        async with archive_upload:
            batch = int(request.match_info["id"])
            removed = await asyncio.to_thread(lambda: _conversation_archive().rollback(batch))
        if not removed:
            return web.json_response({"ok": False, "error": "Only the latest import can be rolled back."}, status=409)
        emit_global(global_bus, "conversation_archive.rolled_back", {"batch": batch})
        return web.json_response({"ok": True, "batch": batch})

    async def conversation_remember(request: web.Request) -> web.Response:
        guard = _archive_guard(request)
        if guard is not None:
            return guard
        if memory_store is None:
            return web.json_response({"ok": False, "error": "Memory store unavailable."}, status=501)
        length = request.content_length or 0
        if not 0 < length <= 16384:
            return web.json_response({"ok": False, "error": "Invalid fact request size."}, status=413)
        try:
            body = json.loads(await request.content.readexactly(length))
            label, value, category = (body[k].strip() for k in ("label", "value", "category"))
            if body.get("confirmed") is not True or not 1 <= len(label) <= 80 or not 1 <= len(value) <= 2000:
                raise ValueError
            if category not in ("preference", "project_decision", "goal", "personal_context"):
                raise ValueError
        except (TypeError, KeyError, AttributeError, ValueError, asyncio.IncompleteReadError):
            return web.json_response({"ok": False, "error": "Review and confirm a short fact, label, and category."}, status=400)
        message = int(request.match_info["id"])

        def save_fact():
            archive = _conversation_archive()
            with archive.store._lock:  # noqa: SLF001
                source = archive.memory_source(message)
                if source is None:
                    return None
                key = f"archive:{source['provider']}:{source['revision']}:{message}:{label}"
                memory_store.remember(key, value, subject="user", category=category)
                return key

        key = await asyncio.to_thread(save_fact)
        if key is None:
            return web.json_response({"ok": False, "error": "The source is not an archived user message."}, status=404)
        emit_global(global_bus, "conversation_archive.memory_confirmed", {"message": message})
        return web.json_response({"ok": True, "key": key}, status=201, headers={"Cache-Control": "no-store"})

    async def run_deep_research(request: web.Request) -> web.Response:
        if research_runner is None:
            return web.json_response({"ok": False, "error": "deep research unavailable"}, status=501)
        body = await request.json()
        topic = str(body.get("topic") or "").strip()
        if not topic:
            return web.json_response({"ok": False, "error": "topic is required"}, status=400)
        try:
            res = await asyncio.to_thread(
                research_runner,
                topic=topic,
                max_queries=int(body.get("max_queries") or 3),
                max_sources=int(body.get("max_sources") or 6),
                fetch_pages=bool(body.get("fetch_pages", True)),
            )
            return web.json_response(res)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def list_research_reports_route(request: web.Request) -> web.Response:
        if research_lister is None:
            return web.json_response({"ok": True, "reports": []})
        limit = int(request.query.get("limit") or "25")
        rows = await asyncio.to_thread(research_lister, limit)
        return web.json_response({"ok": True, "reports": rows, "count": len(rows)})

    async def change_learning_sharing(request: web.Request) -> web.Response:
        if (
            not owner_local_only(request)
            or request.headers.get("Sec-Fetch-Site") != "same-origin"
            or request.headers.get("Origin") not in (None, f"{request.scheme}://{request.host}")
        ):
            return web.json_response({"error": "Use the local owner's workbench."}, status=403)
        if learning_store is None:
            return web.json_response({"error": "Learning store unavailable."}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        if set(body) != {"share_across_projects"} or type(body["share_across_projects"]) is not bool:
            return web.json_response({"error": "Expected a boolean share_across_projects."}, status=400)
        enabled = body["share_across_projects"]
        eid = request.match_info["entry_id"]
        changed = await asyncio.to_thread(learning_store.set_sharing, eid, enabled=enabled)
        if not changed:
            return web.json_response({"error": "Learning entry no longer exists."}, status=404)
        return web.json_response({"entry_id": eid, "share_across_projects": enabled}, headers={"Cache-Control": "no-store"})

    async def list_learning(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"error": "Local owner access required."}, status=403)
        if request.query.get("review") == "1":
            if request.headers.get("Sec-Fetch-Site") != "same-origin":
                return web.json_response({"error": "Open the local workbench."}, status=403)
            if learning_store is None:
                return web.json_response({"error": "Learning store unavailable."}, status=503)
            try:
                offset = int(request.query.get("offset", "0"))
                if not 0 <= offset < 2**63:
                    raise ValueError
            except ValueError:
                return web.json_response({"error": "Invalid offset."}, status=400)
            entries = await asyncio.to_thread(learning_store.list_entries, limit=21, offset=offset)
            return web.json_response({
                "entries": [{"entry_id": e.entry_id, "scope": e.scope, "content": e.content,
                             "share_across_projects": e.share_across_projects, "generalized": e.generalized}
                            for e in entries[:20]],
                "has_more": len(entries) > 20,
            }, headers={"Cache-Control": "no-store"})
        if learning_store is None:
            return web.json_response({"ok": True, "entries": []})
        q = (request.query.get("q") or "").strip()
        scope = (request.query.get("scope") or "").strip() or None
        limit = int(request.query.get("limit", "50"))
        items = learning_store.recall(q, scopes=[scope] if scope else None, limit=limit) if q else learning_store.list_entries(scope=scope, limit=limit)
        return web.json_response({"ok": True, "entries": [e.to_dict() for e in items], "count": len(items)})

    async def add_learning(request: web.Request) -> web.Response:
        if learning_store is None:
            return web.json_response({"ok": False, "error": "learning store unavailable"}, status=501)
        body = await request.json()
        content = str(body.get("content") or "").strip()
        if not content:
            return web.json_response({"ok": False, "error": "content is required"}, status=400)
        entry = learning_store.add(
            scope=str(body.get("scope") or "learned_knowledge"),
            subject=str(body.get("subject") or "owner"),
            content=content,
            importance=float(body.get("importance", 0.6)),
            tags=list(body.get("tags") or []),
            parent_ids=list(body.get("parent_ids") or []),
        )
        rec_id = make_learning_record_id(entry.entry_id)
        if body.get("session_id") or body.get("turn_id") or body.get("reason") or body.get("project_id"):
            transparency_service.record_provenance(
                rec_id,
                scope="project" if body.get("project_id") else "global",
                project_id=str(body["project_id"]) if body.get("project_id") else None,
                source_session_id=str(body["session_id"]) if body.get("session_id") else None,
                source_turn_id=str(body["turn_id"]) if body.get("turn_id") else None,
                reason=str(body["reason"]) if body.get("reason") else None,
            )
        emit_memory_updated(
            global_bus,
            records=[rec_id],
            action="saved",
            session_id=str(body["session_id"]) if body.get("session_id") else None,
            turn_id=str(body["turn_id"]) if body.get("turn_id") else None,
        )
        return web.json_response({"ok": True, "entry": entry.to_dict()}, status=201)

    async def forget_learning(request: web.Request) -> web.Response:
        if learning_store is None:
            return web.json_response({"ok": False, "error": "learning store unavailable"}, status=501)
        eid = request.match_info["entry_id"]
        cascade = request.query.get("cascade", "true").lower() not in ("0", "false", "no")
        removed = learning_store.forget(eid, cascade=cascade)
        if removed:
            emit_memory_updated(
                global_bus,
                records=[make_learning_record_id(rid) for rid in removed],
                action="forgotten",
            )
        return web.json_response({"ok": True, "removed": removed, "count": len(removed)})

    async def list_wiki_pages(request: web.Request) -> web.Response:
        if wiki_store is None:
            return web.json_response({"ok": True, "pages": []})
        path = (request.query.get("path") or "").strip()
        if path:
            try:
                return web.json_response({"ok": True, "page": wiki_store.read_page(path)})
            except Exception as exc:  # noqa: BLE001
                logger.debug("Handled exception", exc_info=True)
                return web.json_response({"ok": False, "error": str(exc)}, status=404)
        q = (request.query.get("q") or "").strip()
        if q:
            hits = wiki_store.search(q, limit=int(request.query.get("limit", "15")))
            return web.json_response({"ok": True, "results": hits, "count": len(hits)})
        section = (request.query.get("section") or "").strip() or None
        pages = wiki_store.browse(section=section)
        return web.json_response({"ok": True, "pages": pages, "count": len(pages)})

    async def write_wiki_page(request: web.Request) -> web.Response:
        if wiki_store is None:
            return web.json_response({"ok": False, "error": "wiki store unavailable"}, status=501)
        body = await request.json()
        try:
            saved = wiki_store.write_page(
                section=str(body.get("section") or "notes"),
                name=str(body.get("name") or ""),
                content=str(body.get("content") or ""),
            )
            return web.json_response({"ok": True, "page": saved}, status=201)
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def list_goals(request: web.Request) -> web.Response:
        if learning_store is None:
            return web.json_response({"ok": True, "goals": []})
        domain = (request.query.get("domain") or "").strip() or None
        status = (request.query.get("status") or "").strip() or None
        goals = learning_store.list_goals(domain=domain, status=status)
        return web.json_response({"ok": True, "goals": [g.to_dict() for g in goals], "count": len(goals)})

    def _goal_response(goal: Any, *, status_changed: bool, status: int) -> web.Response:
        response: dict[str, Any] = {"ok": True, "goal": goal.to_dict()}
        if status_changed and on_goal_status_change is not None and str(goal.status).lower() in ("paused", "completed", "abandoned"):
            try:
                cascade = on_goal_status_change(goal.goal_id, goal.status)
                if cascade:
                    response["cascade_cancelled"] = cascade
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        return web.json_response(response, status=status)

    async def upsert_goal(request: web.Request) -> web.Response:
        if learning_store is None:
            return web.json_response({"ok": False, "error": "learning store unavailable"}, status=501)
        body = await request.json()
        title = str(body.get("title") or "").strip()
        if not title:
            return web.json_response({"ok": False, "error": "title is required"}, status=400)
        gid = body.get("goal_id")
        if "checkpoint" in body and isinstance(body.get("checkpoint"), dict):
            checkpoint_payload = dict(body["checkpoint"])
        else:
            existing = next(
                (g for g in learning_store.list_goals(status=None) if gid and g.goal_id == str(gid)),
                None,
            )
            checkpoint_payload = dict(existing.checkpoint or {}) if existing is not None else {}
        goal = learning_store.upsert_goal(
            goal_id=gid,
            domain=str(body.get("domain") or "business"),
            title=title,
            status=str(body.get("status") or "active"),
            priority=int(body.get("priority", 2)),
            checkpoint=checkpoint_payload,
            notes=str(body.get("notes") or ""),
        )
        return _goal_response(goal, status_changed=True, status=201)

    async def edit_goal(request: web.Request) -> web.Response:
        if learning_store is None:
            return web.json_response({"ok": False, "error": "learning store unavailable"}, status=501)
        body = await request.json()
        if not isinstance(body, dict) or not body or body.keys() - {"title", "status", "notes"}:
            return web.json_response({"ok": False, "error": "Send changes to the goal title, status or notes"}, status=400)
        if any(not isinstance(value, str) for value in body.values()):
            return web.json_response({"ok": False, "error": "Goal changes must be text"}, status=400)
        changes = {field: value.strip() for field, value in body.items()}
        if "title" in changes and not changes["title"]:
            return web.json_response({"ok": False, "error": "title is required"}, status=400)
        if "status" in changes and changes["status"] not in {"planned", "active", "paused", "completed", "abandoned"}:
            return web.json_response({"ok": False, "error": "Unknown goal status"}, status=400)
        goal = learning_store.edit_goal(request.match_info["goal_id"], **changes)
        if goal is None:
            return web.json_response({"ok": False, "error": "Goal not found"}, status=404)
        return _goal_response(goal, status_changed="status" in changes, status=200)

    async def memory_summary(request: web.Request) -> web.Response:
        if not owner_local_only(request) or request.headers.get("Sec-Fetch-Site") != "same-origin":
            return web.json_response({"error": "Local owner access required."}, status=403)
        facts = await asyncio.to_thread(memory_store.fact_count) if memory_store is not None else None
        learning = await asyncio.to_thread(learning_store.entry_count) if learning_store is not None else None
        return web.json_response({"facts": facts, "learning": learning}, headers={"Cache-Control": "no-store"})

    async def list_facts(_request: web.Request) -> web.Response:
        if memory_store is None:
            return web.json_response({"ok": True, "facts": []})
        with memory_store._connect() as conn:  # noqa: SLF001
            rows = conn.execute(
                "SELECT subject, key, value, category, updated_at FROM facts ORDER BY updated_at DESC LIMIT 200"
            ).fetchall()
        facts = [{"subject": r[0], "key": r[1], "value": r[2], "category": r[3], "updated_at": r[4]} for r in rows]
        return web.json_response({"ok": True, "facts": facts})

    async def put_fact(request: web.Request) -> web.Response:
        if memory_store is None:
            return web.json_response({"ok": False, "error": "memory store unavailable"}, status=501)
        body = await request.json()
        key = str(body.get("key") or "").strip()
        value = str(body.get("value") or "").strip()
        if not key:
            return web.json_response({"ok": False, "error": "key is required"}, status=400)
        memory_store.remember(key, value, subject=str(body.get("subject") or "user"), category=body.get("category"))
        subject = str(body.get("subject") or "user")
        rec_id = make_fact_record_id(subject, key)
        if body.get("session_id") or body.get("turn_id") or body.get("reason") or body.get("project_id"):
            transparency_service.record_provenance(
                rec_id,
                scope="project" if body.get("project_id") else "global",
                project_id=str(body["project_id"]) if body.get("project_id") else None,
                source_session_id=str(body["session_id"]) if body.get("session_id") else None,
                source_turn_id=str(body["turn_id"]) if body.get("turn_id") else None,
                reason=str(body["reason"]) if body.get("reason") else None,
            )
        emit_memory_updated(
            global_bus,
            records=[rec_id],
            action="saved",
            session_id=str(body["session_id"]) if body.get("session_id") else None,
            turn_id=str(body["turn_id"]) if body.get("turn_id") else None,
        )
        return web.json_response({"ok": True, "key": key, "value": value}, status=201)

    async def delete_fact(request: web.Request) -> web.Response:
        if memory_store is None:
            return web.json_response({"ok": False, "error": "memory store unavailable"}, status=501)
        key = request.match_info["key"]
        subject = request.query.get("subject", "user")
        with memory_store._connect() as conn:  # noqa: SLF001
            conn.execute("DELETE FROM facts WHERE subject = ? AND key = ?", (subject, key))
        emit_memory_updated(global_bus, records=[make_fact_record_id(subject, key)], action="forgotten")
        return web.json_response({"ok": True, "deleted": key})

    app.router.add_post(r"/v1/conversation-archive/{operation:preview|import}", conversation_upload)
    app.router.add_get(r"/v1/conversation-archive/{action:search|batches}", conversation_archive_read)
    app.router.add_get(r"/v1/conversation-archive/{action:thread}/{id:\d+}", conversation_archive_read)
    app.router.add_get(r"/v1/conversation-archive/attachment/{id:\d+}", conversation_attachment)
    app.router.add_post(r"/v1/conversation-archive/memory/{id:\d+}", conversation_remember)
    app.router.add_delete(r"/v1/conversation-archive/batches/{id:\d+}", conversation_rollback)
    app.router.add_post("/v1/research/run", run_deep_research)
    app.router.add_get("/v1/research/reports", list_research_reports_route)
    app.router.add_get("/v1/memory/summary", memory_summary)
    app.router.add_get("/v1/memory/facts", list_facts)
    app.router.add_post("/v1/memory/facts", put_fact)
    app.router.add_delete("/v1/memory/facts/{key}", delete_fact)
    app.router.add_get("/v1/memory/learning", list_learning)
    app.router.add_post("/v1/memory/learning", add_learning)
    app.router.add_patch("/v1/memory/learning/{entry_id}", change_learning_sharing)
    app.router.add_delete("/v1/memory/learning/{entry_id}", forget_learning)
    app.router.add_get("/v1/memory/goals", list_goals)
    app.router.add_post("/v1/memory/goals", upsert_goal)
    app.router.add_patch("/v1/memory/goals/{goal_id}", edit_goal)
    app.router.add_get("/v1/memory/wiki", list_wiki_pages)
    app.router.add_post("/v1/memory/wiki", write_wiki_page)


__all__ = ["register_memory_research_routes"]
