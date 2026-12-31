"""Modular aiohttp route registrations for sessions, messages, checkpoints, OpenAI chat completions, artifacts, and media."""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from aiohttp import web

from .routes_helpers import (
    ApprovalAudience,
    external_session_guard,
    is_authenticated_owner_session,
    is_owner_actor,
    optional_json_body,
    BOT_ROSTER_KEY,
    has_owner_access,
    owner_local_only,
    strict_json_object,
)
from .store import MAIN_CHAT_SESSION_ID
import logging

logger = logging.getLogger(__name__)

_ARTIFACT_ATTACHMENT_EXTS = frozenset({".html", ".htm", ".xhtml", ".svg", ".xml", ".js", ".mjs"})
_MEDIA_MIMES: dict[str, str] = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".webp": "image/webp", ".gif": "image/gif",
    ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm", ".m4v": "video/x-m4v",
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".ogg": "audio/ogg",
}


def _active_worktree_leases(worktree_pool: Any) -> list[Any]:
    if worktree_pool is None or not hasattr(worktree_pool, "list_leases"):
        return []
    try:
        return list(worktree_pool.list_leases(state="active"))
    except Exception:
        logger.debug("Unable to read active worktree leases for session enrichment", exc_info=True)
        return []


def _lease_label(lease: Any) -> str | None:
    branch = str(getattr(lease, "branch", "") or "").strip()
    if branch:
        return branch
    raw_path = str(getattr(lease, "path", "") or "").strip()
    if raw_path:
        leaf = Path(raw_path).name.strip()
        if leaf:
            return leaf
    return None


def _resolve_session_worktree(row: dict[str, Any], leases: list[Any]) -> str | None:
    sid = str(row.get("session_id") or "").strip()
    md = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    raw_ws = str(row.get("workspace") or "").strip()
    resolved_ws = ""
    if raw_ws:
        try:
            resolved_ws = str(Path(raw_ws).expanduser().resolve())
        except OSError:
            resolved_ws = raw_ws

    for lease in leases:
        lease_md = getattr(lease, "metadata", None)
        lease_sid = str(lease_md.get("session_id") or "").strip() if isinstance(lease_md, dict) else ""
        owner_run = str(getattr(lease, "owner_run", "") or "").strip()
        lease_path = str(getattr(lease, "path", "") or "").strip()
        matched = False
        if sid and (
            lease_sid == sid
            or owner_run == sid
            or owner_run.startswith(f"{sid}:")
            or owner_run.startswith(f"{sid}/")
        ):
            matched = True
        elif raw_ws and lease_path:
            if lease_path == raw_ws or lease_path == resolved_ws:
                matched = True
            else:
                try:
                    if str(Path(lease_path).expanduser().resolve()) == resolved_ws:
                        matched = True
                except OSError:
                    logger.debug("Suppressed exception", exc_info=True)
        if matched:
            label = _lease_label(lease)
            if label:
                return label

    md_wt = str(md.get("worktree") or md.get("worktree_branch") or "").strip()
    return md_wt or None


def _resolve_session_agent_id(row: dict[str, Any]) -> str:
    md = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    for candidate in (
        row.get("agent_id"),
        md.get("agent_id"),
        md.get("agent"),
        md.get("bot_id"),
        md.get("bot"),
        md.get("owner_agent"),
    ):
        val = str(candidate or "").strip()
        if val:
            return val
    return "jaeger"


def _primary_chat_busy(coordinator: Any, session_id: str) -> bool:
    if coordinator is None:
        return False
    queue = coordinator.queue_state(session_id) if hasattr(coordinator, "queue_state") else {}
    if isinstance(queue, dict) and (queue.get("active") or queue.get("count")):
        return True
    if hasattr(coordinator, "active_generation"):
        return int(coordinator.active_generation(session_id) or 0) > 0
    return False


def _replacement_session_payload(store: Any, row: dict[str, Any]) -> dict[str, Any]:
    sid = str(row.get("session_id") or "")
    dispatch_sid = str(getattr(store, "dispatch_id", "") or "")
    payload = dict(row)
    payload["agent_id"] = _resolve_session_agent_id(row)
    payload["is_dispatcher"] = sid == dispatch_sid
    payload["is_home"] = sid == dispatch_sid or sid.startswith("sess_phone_home_")
    return payload


def register_session_routes(
    app: web.Application,
    *,
    store: Any,
    coordinator: Any,
    hub: Any,
    roundtable_runner: Callable[..., dict[str, Any]] | None = None,
    routing_provider: Callable[[], dict[str, Any]] | None = None,
    session_resetter: Callable[..., dict[str, Any]] | None = None,
    artifacts_getter: Callable[..., dict[str, Any]] | None = None,
    artifact_file_resolver: Callable[[str], Path | None] | None = None,
    media_archive: Any = None,
) -> None:
    """Register `/v1/sessions*`, `/v1/chat/*`, `/v1/artifacts*`, and `/v1/media*` routes."""

    async def dispatch_home(request: web.Request) -> web.Response:
        from .dispatch import promote

        if not is_authenticated_owner_session(request):
            return web.json_response({"ok": False, "error": "Local owner required"}, status=403)
        if request.method == "POST":
            body = await strict_json_object(request)
            if isinstance(body, web.Response):
                return body
            if set(body) != {"session_id", "expected"} or not all(isinstance(v, str) and v for v in body.values()):
                return web.json_response({"ok": False, "error": "Provide session_id and expected"}, status=400)
            try:
                await asyncio.to_thread(promote, store, body["session_id"], expected=body["expected"])
            except ValueError as exc:
                return web.json_response({"ok": False, "error": str(exc)}, status=409)
        sid = await asyncio.to_thread(lambda: store.dispatch_id)
        return web.json_response({"ok": True, "session_id": sid})

    app.router.add_get("/v1/chat/session/dispatch", dispatch_home)
    app.router.add_post("/v1/chat/session/dispatch", dispatch_home)

    async def archive_primary_home(request: web.Request) -> web.Response:
        from .dispatch import archive_home

        if not is_authenticated_owner_session(request):
            return web.json_response({"ok": False, "error": "Local owner required"}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        if body:
            return web.json_response({"ok": False, "error": "JSON object must be empty"}, status=400)
        sid = request.match_info["session_id"]
        try:
            if coordinator is not None and hasattr(coordinator, "archive_home"):
                created = await asyncio.to_thread(coordinator.archive_home, sid)
            else:
                created = await asyncio.to_thread(
                    archive_home, store, sid, busy=_primary_chat_busy(coordinator, sid)
                )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=409)
        return web.json_response({"ok": True, "session": _replacement_session_payload(store, created)})

    app.router.add_post("/v1/sessions/{session_id}/archive-home", archive_primary_home)

    async def list_sessions(request: web.Request) -> web.Response:
        from .routes_worktree_pool import WORKTREE_POOL_KEY
        from .session_listing_policy import list_aligned_web_sessions

        raw_limit = request.query.get("limit", "50")
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "error": "Invalid 'limit' query parameter."}, status=400)
        if limit < 1:
            return web.json_response({"ok": False, "error": "'limit' must be >= 1."}, status=400)
        limit = min(limit, 5000)
        archived_mode = (request.query.get("archived") or "exclude").strip().lower()
        if archived_mode not in ("exclude", "only", "include"):
            return web.json_response({"ok": False, "error": "archived must be exclude, only, or include."}, status=400)
        include_internal = request.query.get("include_internal", "").strip().lower() in ("1", "true", "yes")
        include_groups = request.query.get("include_groups", "1").strip().lower() not in ("0", "false", "no")
        worktree_pool = request.app.get(WORKTREE_POOL_KEY)
        visibility = ApprovalAudience.from_request(request).sessions
        include_external = owner_local_only(request)
        is_owner = include_external or has_owner_access(request)
        bot_roster = request.app.get(BOT_ROSTER_KEY)

        def _fetch_and_enrich() -> list[dict[str, Any]]:
            rows = list_aligned_web_sessions(
                store,
                limit=limit,
                visibility=visibility,
                archived_mode=archived_mode,
                include_internal=include_internal,
                include_external=include_external,
                include_groups=include_groups,
            )
            leases = _active_worktree_leases(worktree_pool)
            dispatch_sid = store.dispatch_id
            for row in rows:
                row["worktree"] = _resolve_session_worktree(row, leases)
                row["agent_id"] = _resolve_session_agent_id(row)
                sid = str(row.get("session_id") or "")
                row["is_dispatcher"] = sid == dispatch_sid
                row["is_home"] = sid == dispatch_sid or sid.startswith("sess_phone_home_")
                if is_owner and sid.startswith("sess_phone_home_"):
                    from .runtime_modules.bot_dm_service import resolve_canonical_bot_session_id

                    agent_slug = str(row.get("agent_id") or sid.removeprefix("sess_phone_home_"))
                    if agent_slug and agent_slug not in ("jaeger", "default"):
                        row["canonical_session_id"] = resolve_canonical_bot_session_id(
                            store, agent_slug, bot_roster=bot_roster
                        )
            return rows

        sessions = await asyncio.to_thread(_fetch_and_enrich)
        return web.json_response({"ok": True, "sessions": sessions})

    async def create_session(request: web.Request) -> web.Response:
        if request.can_read_body:
            raw = await request.text()
            if raw.strip():
                try:
                    parsed = json.loads(raw)
                except ValueError:
                    return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
                if not isinstance(parsed, dict):
                    return web.json_response({"ok": False, "error": "Expected a JSON object body."}, status=400)
                body = parsed
            else:
                body = {}
        else:
            body = {}
        sess = store.create_session(
            title=str(body.get("title") or "New Session"),
            workspace=str(body.get("workspace") or ""),
            metadata=body.get("metadata") if isinstance(body.get("metadata"), dict) else None,
        )
        return web.json_response({"ok": True, "session": sess}, status=201)

    async def rename_session(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        title = body.get("title")
        if set(body) != {"title"} or not isinstance(title, str) or not title.strip() or len(title) > 200:
            return web.json_response({"error": "Provide a title between 1 and 200 characters"}, status=400)
        session = store.rename_session(sid, title.strip())
        if session is None:
            return web.json_response({"error": "session not found"}, status=404)
        return web.json_response({"ok": True, "session": session})

    async def delete_session(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        if sid in {store.dispatch_id, "sess_jaeger_chat", "sess_jaeger_agents", "sess_jaeger_test"} or sid.startswith("sess_phone_home_"):
            return web.json_response({"ok": False, "error": "Protected core session cannot be deleted."}, status=400)
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        if not store.delete_session(sid):
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        return web.json_response({"ok": True, "deleted": sid})

    async def reset_session(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Session reset requires owner access."}, status=403)
        sid = request.match_info["session_id"]
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        body = await optional_json_body(request)
        reason = str(body.get("reason") or "owner_http_reset")
        try:
            if session_resetter is not None:
                res = await asyncio.to_thread(session_resetter, sid, reason)
            else:
                res = store.reset_session_context(sid, reason=reason)
        except KeyError:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        return web.json_response(res)

    async def chat_topics(request: web.Request) -> web.Response:
        query = request.query.get("q", "").strip()
        if len(query) > 200:
            return web.json_response({"ok": False, "error": "Search must be 200 characters or fewer."}, status=400)
        topics = store.list_chat_topics(
            query, include_external=owner_local_only(request), visibility=ApprovalAudience.from_request(request).sessions,
        )
        return web.json_response({"ok": True, "topics": topics})

    async def chat_search(request: web.Request) -> web.Response:
        query = request.query.get("q", "").strip()
        if not query or len(query) > 200:
            return web.json_response({"ok": False, "error": "Query must be 1-200 characters."}, status=400)
        sid = request.query.get("session_id") or None
        limit = int(request.query.get("limit") or "15")
        hits = store.search_messages(
            query, session_id=sid, limit=limit, include_external=owner_local_only(request),
            visibility=ApprovalAudience.from_request(request).sessions,
        )
        return web.json_response({"ok": True, "results": hits, "count": len(hits)})

    async def main_chat_session(_request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "session": store.main_chat_session()})

    async def list_messages(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        visibility = ApprovalAudience.from_request(request).sessions
        if request.query.get("page") != "latest":
            return web.json_response({"ok": True, "messages": store.list_messages(sid, visibility=visibility)})
        try:
            before = int(request.query["before_id"]) if "before_id" in request.query else None
            after = int(request.query["after_id"]) if "after_id" in request.query else None
            if before is not None and after is not None:
                raise ValueError("Choose one message cursor")
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid message cursor."}, status=400)
        dispatch_sid = getattr(store, "dispatch_id", MAIN_CHAT_SESSION_ID)
        is_dispatch_chat = sid in {MAIN_CHAT_SESSION_ID, dispatch_sid}
        scope = None if is_dispatch_chat else sid
        exclude_internal = is_dispatch_chat
        if after is not None:
            rows = store.list_messages(
                scope, limit=60, after_id=after, include_presentation=True, exclude_internal=exclude_internal,
                visibility=visibility,
            )
            return web.json_response({"ok": True, "messages": rows, "has_older": False, "after_seq": 0})
        cursor = hub.history_cursor(sid)
        rows = store.list_messages(
            scope, limit=61, latest=True, before_id=before, include_presentation=True, exclude_internal=exclude_internal,
            visibility=visibility,
        )
        return web.json_response({"ok": True, "messages": rows[-60:], "has_older": len(rows) > 60, "after_seq": cursor})

    async def record_session_message(request: web.Request) -> web.Response:
        sid = str(request.match_info["session_id"]).strip()
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        body = await optional_json_body(request)
        role = str(body.get("role") or "assistant").strip().lower()
        if role not in ("assistant", "system", "user"):
            return web.json_response({"ok": False, "error": "invalid role"}, status=400)
        content = str(body.get("content") or "").strip()
        if not content:
            return web.json_response({"ok": False, "error": "content required"}, status=400)
        from .runtime_modules.session_write_fence import check_session_write_fence

        meta = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
        raw_gen = body.get("generation") if "generation" in body else body.get("execution_generation")
        verdict = check_session_write_fence(store, sid, role=role, metadata=meta, generation=raw_gen, hub=hub)
        if not verdict.allowed:
            return web.json_response({"ok": False, "error": verdict.error, "detail": verdict.detail}, status=verdict.status_code)
        if store.get_session(sid) is None:
            store.create_session(session_id=sid)
        msg_id = store.append_message(sid, role, content, metadata=meta)
        return web.json_response({"ok": True, "id": msg_id, "session_id": sid, "role": role})

    async def get_checkpoints(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        data = store.get_session_checkpoints(sid)
        return web.json_response({"ok": True, **data})

    async def sync_checkpoints(request: web.Request) -> web.Response:
        from .checkpoints import build_heuristic_checkpoints, merge_ai_checkpoints

        sid = request.match_info["session_id"]
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        body = await optional_json_body(request)
        use_ai = bool(body.get("ai", True))
        existing_data = store.get_session_checkpoints(sid)
        existing_cps = list(existing_data.get("checkpoints") or [])
        prev_project = str(existing_data.get("active_project") or "")
        all_msgs = store.list_messages(sid, visibility=ApprovalAudience.from_request(request).sessions)
        heuristic = build_heuristic_checkpoints(all_msgs, existing=existing_cps)
        result = heuristic
        mode = "heuristic"

        if use_ai and roundtable_runner is not None and len(all_msgs) >= 4:
            user_turns = [
                m for m in all_msgs
                if m.get("role") == "user"
                and not str(m.get("content") or "").startswith("[SCHEDULED JOB FIRED NOW")
            ][-80:]
            valid_ids = {int(m["id"]) for m in user_turns if m.get("id")}
            lines = []
            for m in user_turns:
                txt = re.sub(r"\s+", " ", str(m.get("content") or "")).strip()[:140]
                if txt:
                    lines.append(f"[{m['id']}] {txt}")
            bg_model = ""
            if routing_provider is not None:
                try:
                    routing = (routing_provider() or {}).get("routing") or {}
                    bg_model = str(routing.get("background") or "").strip()
                except Exception:
                    logger.debug("Handled exception", exc_info=True)
                    bg_model = ""
            if lines and bg_model:
                prompt = (
                    "Analyze these chronological user messages from a continuous assistant chat and group them "
                    "into 3 to 10 high-level PROJECT / MILESTONE CHECKPOINTS (do NOT create a checkpoint for every message; "
                    "ignore quick follow-ups, clock checks, and noise). Return ONLY valid JSON with this exact shape:\n"
                    '{"active_project":"<current active project name, 2-4 words>","checkpoints":[{"message_id":<int id from list>,"project":"<2-4 word project>","title":"<concise 3-7 word milestone title>","summary":"<1 short sentence>","turns":<int>}]}\n\n'
                    + "\n".join(lines[-60:])
                )
                try:
                    rt = await asyncio.wait_for(
                        asyncio.to_thread(roundtable_runner, prompt=prompt, models=[bg_model], consensus=False),
                        timeout=12.0,
                    )
                    first = ((rt or {}).get("responses") or [{}])[0]
                    raw_content = str(first.get("content") or "") if first.get("ok") else ""
                    if raw_content:
                        result = merge_ai_checkpoints(
                            raw_content, valid_message_ids=valid_ids, fallback=heuristic,
                            existing_pinned=[c for c in existing_cps if c.get("pinned")],
                        )
                        mode = "ai"
                except Exception:
                    logger.debug("Handled exception", exc_info=True)
                    result = heuristic

        saved = store.save_session_checkpoints(sid, checkpoints=result["checkpoints"], active_project=result["active_project"])
        new_proj = saved.get("active_project") or ""
        if new_proj and prev_project and new_proj != prev_project:
            try:
                hub.publish(sid, "avatar.hud", {
                    "kind": "checkpoint", "title": "ACTIVE PROJECT", "value": new_proj[:24],
                    "detail": "Smart checkpoints updated", "duration_ms": 4200, "ts": time.time(),
                })
            except Exception:
                logger.debug("Suppressed exception", exc_info=True)
        return web.json_response({"ok": True, "mode": mode, "total_messages": len(all_msgs), **saved})

    async def pin_checkpoint(request: web.Request) -> web.Response:
        sid = request.match_info["session_id"]
        guard = external_session_guard(store, request, sid)
        if guard is not None:
            return guard
        if store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        body = await request.json()
        try:
            mid = int(body.get("message_id") or 0)
        except (TypeError, ValueError):
            mid = 0
        if mid <= 0:
            return web.json_response({"ok": False, "error": "message_id is required"}, status=400)
        saved = store.toggle_checkpoint_pin(
            sid, message_id=mid, title=str(body.get("title") or ""),
            project=str(body.get("project") or ""), summary=str(body.get("summary") or ""),
            pinned=body.get("pinned") if isinstance(body.get("pinned"), bool) else None,
        )
        return web.json_response({"ok": True, **saved})

    async def list_artifacts_route(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Artifacts require owner access."}, status=403)
        if artifacts_getter is None:
            return web.json_response({"ok": True, "artifacts": [], "count": 0, "counts": {}})
        category = str(request.query.get("category") or "").strip()
        try:
            limit = int(request.query.get("limit") or "120")
        except ValueError:
            limit = 120
        return web.json_response(await asyncio.to_thread(artifacts_getter, category=category, limit=limit))

    async def get_artifact_file_route(request: web.Request) -> web.StreamResponse:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Artifacts require owner access."}, status=403)
        if artifact_file_resolver is None:
            return web.json_response({"ok": False, "error": "artifacts unavailable"}, status=501)
        raw_path = str(request.query.get("path") or "").strip()
        resolved = await asyncio.to_thread(artifact_file_resolver, raw_path)
        if resolved is None:
            return web.json_response({"ok": False, "error": "artifact not found or forbidden"}, status=404)
        headers: dict[str, str] = {"X-Content-Type-Options": "nosniff"}
        if resolved.suffix.lower() in _ARTIFACT_ATTACHMENT_EXTS:
            safe_name = re.sub(r"[^A-Za-z0-9._ -]+", "_", resolved.name).strip() or "artifact"
            headers["Content-Disposition"] = f'attachment; filename="{safe_name}"'
            headers["Content-Security-Policy"] = "sandbox"
        return web.FileResponse(resolved, headers=headers)

    async def list_media_archive(request: web.Request) -> web.Response:
        if media_archive is None:
            return web.json_response({"ok": True, "items": []})
        items = media_archive.search(
            query=request.query.get("q") or "",
            project_id=request.query.get("project_id") or None,
            kind=request.query.get("kind") or None,
            limit=int(request.query.get("limit") or "50"),
        )
        return web.json_response({"ok": True, "items": [i.to_dict() for i in items], "count": len(items)})

    async def add_media_archive(request: web.Request) -> web.Response:
        if media_archive is None:
            return web.json_response({"ok": False, "error": "media archive unavailable"}, status=501)
        body = await request.json()
        item = media_archive.add(
            kind=str(body.get("kind") or "camera"),
            source_path=str(body.get("source_path") or ""),
            project_id=str(body.get("project_id") or "general"),
            channel_tag=str(body.get("channel_tag") or ""),
            scene_description=str(body.get("scene_description") or ""),
            transcript=str(body.get("transcript") or ""),
            is_reconstructed=bool(body.get("is_reconstructed", False)),
            tags=list(body.get("tags") or []),
        )
        return web.json_response({"ok": True, "item": item.to_dict()}, status=201)

    async def serve_chat_media(request: web.Request) -> web.StreamResponse:
        sid = request.match_info["session_id"]
        fname = request.match_info["filename"]
        if any(p in ("", ".", "..") or "/" in p or "\\" in p for p in (sid, fname)):
            return web.json_response({"ok": False, "error": "invalid media path"}, status=400)
        raw_db = getattr(store, "db_path", None) or getattr(store, "_db_path", None)
        media_root = (
            (Path(str(raw_db)).expanduser().resolve().parent / "media").resolve()
            if raw_db and str(raw_db) != ":memory:"
            else (Path(tempfile.gettempdir()) / "jaeger_media").resolve()
        )
        target = (media_root / sid / fname).resolve()
        if media_root not in target.parents or not target.is_file():
            return web.json_response({"ok": False, "error": "media not found"}, status=404)
        mime = _MEDIA_MIMES.get(target.suffix.lower())
        if not mime:
            return web.json_response({"ok": False, "error": "unsupported media type"}, status=403)
        file_size = target.stat().st_size
        range_hdr = (request.headers.get("Range") or "").strip()
        start, end, status = 0, max(0, file_size - 1), 200
        if range_hdr.startswith("bytes=") and file_size > 0:
            spec = range_hdr[6:].split(",", 1)[0].strip()
            if "-" in spec:
                s_raw, e_raw = spec.split("-", 1)
                try:
                    if s_raw == "" and e_raw != "":
                        start = max(0, file_size - int(e_raw))
                        end = file_size - 1
                    else:
                        start = int(s_raw) if s_raw else 0
                        end = int(e_raw) if e_raw else file_size - 1
                except ValueError:
                    start, end = 0, file_size - 1
                if start < 0 or start >= file_size or end < start:
                    return web.Response(status=416, headers={"Content-Range": f"bytes */{file_size}"})
                end = min(end, file_size - 1)
                status = 206
        length = max(0, end - start + 1) if file_size > 0 else 0
        headers = {"Content-Type": mime, "Accept-Ranges": "bytes", "Content-Length": str(length), "Cache-Control": "private, max-age=3600"}
        if status == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"
        if request.query.get("download") in ("1", "true", "yes"):
            safe_dl = target.name.replace('"', "")
            headers["Content-Disposition"] = f'attachment; filename="{safe_dl}"'
        resp = web.StreamResponse(status=status, headers=headers)
        await resp.prepare(request)
        if request.method != "HEAD" and length > 0:
            with target.open("rb") as fh:
                fh.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = fh.read(min(65536, remaining))
                    if not chunk:
                        break
                    await resp.write(chunk)
                    remaining -= len(chunk)
        await resp.write_eof()
        return resp

    app.router.add_get("/v1/chat/session", main_chat_session)
    app.router.add_post("/v1/chat/session", main_chat_session)
    app.router.add_get("/v1/chat/topics", chat_topics)
    app.router.add_get("/v1/chat/search", chat_search)
    app.router.add_get("/v1/sessions", list_sessions)
    app.router.add_post("/v1/sessions", create_session)
    app.router.add_delete("/v1/sessions/{session_id}", delete_session)
    app.router.add_post("/v1/sessions/{session_id}/reset", reset_session)
    from .routes_session_lifecycle import register_session_lifecycle_routes
    register_session_lifecycle_routes(app, store=store, hub=hub, coordinator=coordinator)
    app.router.add_patch("/v1/sessions/{session_id}", rename_session)
    app.router.add_get("/v1/sessions/{session_id}/messages", list_messages)
    app.router.add_post("/v1/sessions/{session_id}/messages", record_session_message)
    app.router.add_get("/v1/sessions/{session_id}/checkpoints", get_checkpoints)
    app.router.add_post("/v1/sessions/{session_id}/checkpoints/sync", sync_checkpoints)
    app.router.add_post("/v1/sessions/{session_id}/checkpoints/pin", pin_checkpoint)
    app.router.add_get("/v1/artifacts", list_artifacts_route)
    app.router.add_get("/v1/artifacts/file", get_artifact_file_route)
    app.router.add_get("/v1/media/archive", list_media_archive)
    app.router.add_post("/v1/media/archive", add_media_archive)
    app.router.add_get("/v1/media/{session_id}/{filename}", serve_chat_media)


__all__ = ["register_session_routes"]
