"""Hermes-compatible /api/profiles/* and /api/sessions/* extensions backed by Jaeger's store."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any, Callable

from aiohttp import web

_log = logging.getLogger(__name__)

from .phone_api_state import PhoneBridgeState, json_error, no_store_json, read_json_object
from .phone_profiles import session_profile
from .phone_session_usage import with_session_usage


def _known_profiles() -> set[str]:
    names = {"default"}
    try:
        import jaeger_cognition

        for agent in getattr(jaeger_cognition, "BUILTIN_SPECIALIST_AGENTS", ()):
            d = agent.to_dict() if hasattr(agent, "to_dict") else {}
            aid = str(d.get("id") or d.get("name") or "").strip()
            if aid:
                names.add(aid)
    except ImportError as exc:
        _log.debug("jaeger_cognition unavailable for specialist profiles: %s", exc)
    return names


def _as_epoch(value: Any) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        from datetime import datetime
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError as exc:
            _log.debug("Ignoring non-ISO session timestamp %r: %s", value, exc)
            return 0.0
    return 0.0


def _format_session_row(
    row: dict[str, Any],
    *,
    now: float | None = None,
    dispatch_id: str = "sess_jaeger_chat",
) -> dict[str, Any] | None:
    prof = session_profile(row)
    if prof is None:
        return None
    ts_now = time.time() if now is None else now
    sid = str(row.get("session_id") or row.get("id") or "")
    if not sid:
        return None
    md = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    started = _as_epoch(row.get("created_at"))
    last_active = _as_epoch(row.get("updated_at") or row.get("created_at"))
    archived = bool(row.get("archived") or md.get("archived") or row.get("status") == "archived")
    pinned = bool(row.get("pinned") or md.get("pinned"))
    unread = bool(row.get("unread") or md.get("unread"))
    exec_state = str(row.get("execution_state") or row.get("status") or "idle")
    is_active = exec_state not in ("idle", "archived", "closed") or (not archived and last_active > 0 and (ts_now - last_active) < 300)
    is_home = (sid == dispatch_id) or sid.startswith("sess_phone_home_")
    is_dispatch = prof == "default" and is_home
    hidden = bool(is_home or row.get("hidden") or md.get("hidden"))
    title_str = "Bot Chat" if is_home else str(row.get("title") or "Untitled")
    is_room = md.get("source") == "bot_room" or bool(md.get("room_id")) or ("· group only" in title_str.lower())
    source = "bot_room" if is_room else str(md.get("source") or "local")
    return with_session_usage({
        "id": sid,
        "session_id": sid,
        "resolved_id": sid,
        "_lineage_root_id": sid,
        "title": title_str,
        "root_title": title_str,
        "profile": prof,
        "is_default_profile": prof == "default",
        "model": str(row.get("model") or md.get("model") or ""),
        "message_count": int(row.get("message_count") or 0),
        "started_at": started,
        "last_active": last_active,
        "last_active_at": last_active,
        "ended_at": None,
        "is_active": is_active,
        "archived": archived,
        "is_home": is_home,
        "is_dispatch": is_dispatch,
        "hidden": hidden,
        "pinned": pinned,
        "unread": unread,
        "preview": str(row.get("preview") or ""),
        "source": source,
        "input_tokens": int(row.get("input_tokens") or 0),
        "output_tokens": int(row.get("output_tokens") or 0),
        "estimated_cost_usd": float(row.get("estimated_cost_usd") or 0.0),
        "actual_cost_usd": float(row.get("actual_cost_usd") or 0.0),
    })


def _load_filtered_session_rows(
    store: Any,
    *,
    prof_filter: str,
    archived_mode: str,
    min_messages: int,
    search: str,
    exclude_sources: set[str],
    order: str,
    include_hidden: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, int], dict[str, dict[str, float]]]:
    if store is None:
        return [], {}, {}
    from ...session_listing_policy import is_automated_probe_session, is_group_room_carrier

    dispatch_id = str(getattr(store, "dispatch_id", "sess_jaeger_chat") or "sess_jaeger_chat")
    raw = (
        store.list_sessions_with_counts(limit=500, include_archived=(archived_mode != "exclude"))
        if hasattr(store, "list_sessions_with_counts")
        else store.list_sessions(limit=500)
    )
    now = time.time()
    q = search.strip().lower()
    rows: list[dict[str, Any]] = []
    profile_totals: dict[str, int] = {}
    profile_usage: dict[str, dict[str, float]] = {}
    for item in raw or ():
        if not isinstance(item, dict):
            continue
        formatted = _format_session_row(item, now=now, dispatch_id=dispatch_id)
        if formatted is None:
            continue
        if not include_hidden and (
            formatted.get("hidden")
            or is_group_room_carrier(item)
            or is_automated_probe_session(item)
        ):
            continue
        prof = formatted["profile"]
        if prof_filter and prof_filter != "all" and prof != prof_filter:
            continue
        if archived_mode == "exclude" and formatted["archived"]:
            continue
        if archived_mode == "only" and not formatted["archived"]:
            continue
        if formatted["message_count"] < min_messages:
            continue
        if exclude_sources and formatted["source"] in exclude_sources:
            continue
        if q and q not in f"{formatted['title']}\n{formatted['preview']}\n{formatted['id']}".lower():
            continue
        rows.append(formatted)
        profile_totals[prof] = profile_totals.get(prof, 0) + 1
        pu = profile_usage.setdefault(prof, {"tokens": 0.0, "cost_usd": 0.0, "sessions": 0.0})
        pu["tokens"] += float(formatted["input_tokens"] + formatted["output_tokens"])
        pu["cost_usd"] += float(formatted["actual_cost_usd"] or formatted["estimated_cost_usd"])
        pu["sessions"] += 1.0
    sort_key = "started_at" if order == "created" else "last_active"
    rows.sort(key=lambda r: float(r.get(sort_key) or r.get("started_at") or 0.0), reverse=True)
    return rows, profile_totals, profile_usage


def _register_profile_session_listing_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    store: Any,
    workspace_root: Path | None,
) -> None:
    async def profiles_sessions(request: web.Request) -> web.Response:
        await require_auth(request)
        try:
            limit = min(max(int(request.query.get("limit") or 20), 0), 500)
            offset = max(int(request.query.get("offset") or 0), 0)
            min_messages = max(int(request.query.get("min_messages") or 0), 0)
        except ValueError:
            return json_error(400, "Invalid numeric query parameter.")
        archived_mode = str(request.query.get("archived") or "exclude").strip().lower()
        if archived_mode not in ("exclude", "only", "include"):
            return json_error(400, "archived must be one of: exclude, only, include")
        order = str(request.query.get("order") or "recent").strip().lower()
        prof_filter = str(request.query.get("profile") or "all").strip() or "all"
        search = str(request.query.get("search") or "").strip()
        exclude_sources = {s.strip() for s in str(request.query.get("exclude_sources") or "").split(",") if s.strip()}
        include_hidden = str(request.query.get("include_hidden") or "").strip().lower() in ("1", "true", "yes")
        rows, profile_totals, _usage = await asyncio.to_thread(
            _load_filtered_session_rows,
            store,
            prof_filter=prof_filter,
            archived_mode=archived_mode,
            min_messages=min_messages,
            search=search,
            exclude_sources=exclude_sources,
            order=order,
            include_hidden=include_hidden,
        )
        window = rows[offset : offset + limit] if limit > 0 else []
        payload: dict[str, Any] = {
            "sessions": window,
            "total": len(rows),
            "profile_totals": profile_totals,
            "limit": limit,
            "offset": offset,
            "errors": [],
            "storage": {},
        }
        if search:
            payload["search"] = search.lower()
        _log.warning("[phone-http] GET /api/profiles/sessions profile=%s qkeys=%s -> %d/%d",
                     prof_filter, sorted(request.query.keys()), len(window), len(rows))
        return no_store_json(payload)

    async def profiles_sessions_sidebar(request: web.Request) -> web.Response:
        await require_auth(request)
        try:
            recents_limit = min(max(int(request.query.get("recents_limit") or request.query.get("limit") or 20), 1), 500)
        except ValueError:
            recents_limit = 20
        recents_profile = str(request.query.get("recents_profile") or request.query.get("profile") or "all").strip() or "all"
        exclude_sources = {s.strip() for s in str(request.query.get("recents_exclude") or "").split(",") if s.strip()}
        exclude_sources.add("bot_room")
        rows, profile_totals, profile_usage = await asyncio.to_thread(
            _load_filtered_session_rows,
            store,
            prof_filter=recents_profile,
            archived_mode="exclude",
            min_messages=1,
            search="",
            exclude_sources=exclude_sources,
            order="recent",
            include_hidden=False,
        )
        window = rows[:recents_limit]
        seen_ids = {r["id"] for r in window}
        for r in rows[recents_limit:]:
            if r.get("pinned") and r["id"] not in seen_ids:
                window.append(r)
                seen_ids.add(r["id"])
        profiles_truncated = {prof: count > recents_limit for prof, count in profile_totals.items()}
        _log.warning("[phone-http] GET /api/profiles/sessions/sidebar profile=%s -> %d/%d",
                     recents_profile, len(window), len(rows))
        return no_store_json({
            "recents": {
                "sessions": window,
                "profiles_truncated": profiles_truncated,
                "profiles_usage": profile_usage,
            },
            "cron": {"sessions": []},
            "messaging": {"sessions": [], "total": 0},
            "errors": [],
            "storage": {},
        })

    async def profiles_projects_tree(request: web.Request) -> web.Response:
        await require_auth(request)
        projs = state.get_section("projects") or {}
        items = [v for v in projs.values() if isinstance(v, dict) and not v.get("archived")]
        active_id = next((p.get("id") for p in items if p.get("active")), None)
        return no_store_json({"projects": items, "active_id": active_id, "scoped_session_ids": [], "errors": []})

    async def chat_workspaces(request: web.Request) -> web.Response:
        await require_auth(request)
        ws_root = workspace_root or Path.cwd()
        ws = str(ws_root)
        projs = [v for v in (state.get_section("projects") or {}).values() if isinstance(v, dict) and not v.get("archived")]
        return no_store_json({
            "workspaces": [{"path": ws, "label": ws_root.name}],
            "projects": projs,
            "repos": [{"path": ws, "label": ws_root.name}],
            "default_cwd": ws,
            "home": str(Path.home()),
            "scan_enabled": True,
        })

    app.router.add_get("/api/profiles/sessions", profiles_sessions)
    app.router.add_get("/api/profiles/sessions/sidebar", profiles_sessions_sidebar)
    app.router.add_get("/api/profiles/projects/tree", profiles_projects_tree)
    app.router.add_get("/api/chat/workspaces", chat_workspaces)


def _register_profile_mutation_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
) -> None:
    async def set_active_profile(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("profile") or body.get("name") or "").strip()
        if not name or name not in _known_profiles():
            return json_error(404, f"Unknown profile '{name}'.")
        state.update_section("profile_overrides", lambda sec: {**sec, "active": name})
        return no_store_json({"ok": True, "active": name, "profile": name})

    async def get_profile_soul(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        if name not in _known_profiles():
            return json_error(404, f"Unknown profile '{name}'.")
        souls = state.get_section("profile_souls")
        return no_store_json({"profile": name, "content": str(souls.get(name) or "")})

    async def put_profile_soul(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        if name not in _known_profiles():
            return json_error(404, f"Unknown profile '{name}'.")
        body = await read_json_object(request)
        content = body.get("content")
        if not isinstance(content, str):
            return json_error(400, "content must be a string")
        state.update_section("profile_souls", lambda sec: {**sec, name: content})
        return no_store_json({"ok": True, "profile": name, "content": content})

    async def put_profile_description(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        if name not in _known_profiles():
            return json_error(404, f"Unknown profile '{name}'.")
        body = await read_json_object(request)
        desc = body.get("description")
        if not isinstance(desc, str):
            return json_error(400, "description must be a string")
        state.update_section("profile_descriptions", lambda sec: {**sec, name: desc.strip()})
        return no_store_json({"ok": True, "profile": name, "description": desc.strip()})

    async def put_profile_model(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        if name not in _known_profiles():
            return json_error(404, f"Unknown profile '{name}'.")
        body = await read_json_object(request)
        model = str(body.get("model") or "").strip()
        provider = str(body.get("provider") or "").strip()
        if not model:
            return json_error(400, "model is required")

        def _upd(sec: dict[str, Any]) -> dict[str, Any]:
            prof = sec.setdefault(name, {})
            if not isinstance(prof, dict):
                prof = {}
                sec[name] = prof
            prof["main"] = {"provider": provider, "model": model, "base_url": str(body.get("base_url") or "")}
            return sec

        state.update_section("model_assignments", _upd)
        return no_store_json({"ok": True, "profile": name, "provider": provider, "model": model})

    app.router.add_post("/api/profiles/active", set_active_profile)
    app.router.add_get("/api/profiles/{name}/soul", get_profile_soul)
    app.router.add_put("/api/profiles/{name}/soul", put_profile_soul)
    app.router.add_put("/api/profiles/{name}/description", put_profile_description)
    app.router.add_put("/api/profiles/{name}/model", put_profile_model)


def register_phone_profile_session_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    store: Any = None,
    workspace_root: Path | None = None,
) -> None:
    """Register extended profile and session endpoints backed by Jaeger's store."""
    _register_profile_session_listing_routes(
        app,
        require_auth=require_auth,
        state=state,
        store=store,
        workspace_root=workspace_root,
    )
    _register_profile_mutation_routes(app, require_auth=require_auth, state=state)

    def _is_home(sid: str) -> bool:
        return sid == getattr(store, "dispatch_id", "sess_jaeger_chat") or sid.startswith("sess_phone_home_")

    async def search_sessions(request: web.Request) -> web.Response:
        await require_auth(request)
        q = str(request.query.get("q") or request.query.get("query") or "").strip()
        limit = min(max(int(request.query.get("limit") or 20), 1), 100)
        results: list[dict[str, Any]] = []
        if store is not None and q:
            if hasattr(store, "search_messages"):
                hits = await asyncio.to_thread(store.search_messages, q, limit=limit)
                for h in hits or ():
                    if isinstance(h, dict):
                        results.append(h)
            elif hasattr(store, "list_sessions"):
                for s in await asyncio.to_thread(store.list_sessions, limit=200):
                    if isinstance(s, dict) and q.lower() in str(s.get("title") or "").lower():
                        results.append(_format_session_row(s))
        return no_store_json({"query": q, "results": results, "total": len(results)})

    async def session_stats(request: web.Request) -> web.Response:
        await require_auth(request)
        total_sessions = 0
        total_messages = 0
        if store is not None and hasattr(store, "list_sessions_with_counts"):
            rows = await asyncio.to_thread(store.list_sessions_with_counts, limit=500)
            total_sessions = len(rows)
            total_messages = sum(int(r.get("message_count") or 0) for r in rows if isinstance(r, dict))
        elif store is not None and hasattr(store, "list_sessions"):
            rows = await asyncio.to_thread(store.list_sessions, limit=500)
            total_sessions = len(rows)
        return no_store_json({"total_sessions": total_sessions, "total_messages": total_messages, "source": "jaeger"})

    async def count_empty_sessions(request: web.Request) -> web.Response:
        await require_auth(request)
        count = 0
        if store is not None and hasattr(store, "list_sessions_with_counts"):
            rows = await asyncio.to_thread(store.list_sessions_with_counts, limit=500)
            count = sum(
                1 for r in rows
                if isinstance(r, dict)
                and int(r.get("message_count") or 0) == 0
                and not _is_home(str(r.get("session_id") or ""))
            )
        return no_store_json({"count": count})

    async def delete_empty_sessions(request: web.Request) -> web.Response:
        await require_auth(request)
        deleted = 0
        if store is not None and hasattr(store, "list_sessions_with_counts") and hasattr(store, "delete_session"):
            rows = await asyncio.to_thread(store.list_sessions_with_counts, limit=500)
            for r in rows:
                sid = str(r.get("session_id") or "")
                if int(r.get("message_count") or 0) == 0 and sid and not _is_home(sid):
                    if await asyncio.to_thread(store.delete_session, sid):
                        deleted += 1
        return no_store_json({"ok": True, "deleted": deleted})

    async def get_session_detail(request: web.Request) -> web.Response:
        await require_auth(request)
        sid = request.match_info["session_id"]
        if store is None or not hasattr(store, "get_session"):
            return json_error(404, "Session not found")
        row = await asyncio.to_thread(store.get_session, sid)
        if not isinstance(row, dict):
            return json_error(404, "Session not found")
        dispatch_id = str(getattr(store, "dispatch_id", "sess_jaeger_chat") or "sess_jaeger_chat")
        return no_store_json(_format_session_row(row, now=time.time(), dispatch_id=dispatch_id))

    async def rename_session(request: web.Request) -> web.Response:
        await require_auth(request)
        sid = request.match_info["session_id"]
        body = await read_json_object(request)
        has_title = "title" in body
        has_archived = "archived" in body
        has_pinned = "pinned" in body
        has_unread = "unread" in body
        if not (has_title or has_archived or has_pinned or has_unread):
            return json_error(400, "Provide at least one of: title, archived, pinned, unread")

        title: str | None = None
        if has_title:
            raw_title = body.get("title")
            if not isinstance(raw_title, str):
                return json_error(400, "title must be 1..200 characters")
            title = raw_title.strip()
            if not 1 <= len(title) <= 200:
                return json_error(400, "title must be 1..200 characters")

        archived: bool | None = None
        if has_archived:
            raw_archived = body.get("archived")
            if not isinstance(raw_archived, bool):
                return json_error(400, "archived must be a boolean")
            archived = raw_archived

        pinned: bool | None = None
        if has_pinned:
            raw_pinned = body.get("pinned")
            if not isinstance(raw_pinned, bool):
                return json_error(400, "pinned must be a boolean")
            pinned = raw_pinned

        unread: bool | None = None
        if has_unread:
            raw_unread = body.get("unread")
            if not isinstance(raw_unread, bool):
                return json_error(400, "unread must be a boolean")
            unread = raw_unread

        if _is_home(sid) and not (
            archived is True
            and title is None
            and pinned is None
            and unread is None
            and sid == str(getattr(store, "dispatch_id", "") or "")
        ):
            if title is not None or archived is not None:
                return json_error(403, "Cannot rename or archive canonical home session")
        if store is None:
            return json_error(404, "Session not found")
        if (
            archived is True
            and title is None
            and pinned is None
            and unread is None
            and sid == str(getattr(store, "dispatch_id", "") or "")
        ):
            from ...dispatch import archive_home

            try:
                created = await asyncio.to_thread(archive_home, store, sid)
            except ValueError as exc:
                return json_error(409, str(exc))
            return no_store_json(
                {
                    "ok": True,
                    "id": created["session_id"],
                    "session_id": created["session_id"],
                    "title": str(created.get("title") or ""),
                    "archived": False,
                    "archived_session_id": sid,
                    "replaced": True,
                    "pinned": False,
                    "unread": False,
                }
            )

        if hasattr(store, "update_session_preferences"):
            ok = await asyncio.to_thread(
                store.update_session_preferences,
                sid,
                model=None,
                workspace=None,
                pinned=pinned,
                unread=unread,
                title=title,
                archived=archived,
            )
            if not ok:
                return json_error(404, "Session not found")
        elif title is not None and not (has_archived or has_pinned or has_unread) and hasattr(store, "rename_session"):
            updated = await asyncio.to_thread(store.rename_session, sid, title)
            if updated is None:
                return json_error(404, "Session not found")
        else:
            return json_error(404, "Session not found")

        refreshed = await asyncio.to_thread(store.get_session, sid) if hasattr(store, "get_session") else None
        md = refreshed.get("metadata") if isinstance(refreshed, dict) and isinstance(refreshed.get("metadata"), dict) else {}
        resp: dict[str, Any] = {
            "ok": True,
            "id": sid,
            "session_id": sid,
            "title": str(refreshed.get("title") or "") if isinstance(refreshed, dict) else (title or ""),
            "archived": bool(
                (refreshed.get("status") == "archived" or md.get("archived"))
                if isinstance(refreshed, dict)
                else (archived or False)
            ),
            "pinned": bool(md.get("pinned") if isinstance(refreshed, dict) else (pinned or False)),
            "unread": bool(md.get("unread") if isinstance(refreshed, dict) else (unread or False)),
        }
        return no_store_json(resp)

    async def delete_session(request: web.Request) -> web.Response:
        await require_auth(request)
        sid = request.match_info["session_id"]
        if _is_home(sid):
            return json_error(403, "Cannot delete canonical home session")
        if store is None or not hasattr(store, "delete_session"):
            return json_error(404, "Session not found")
        ok = await asyncio.to_thread(store.delete_session, sid)
        if not ok:
            return json_error(404, "Session not found")
        return no_store_json({"ok": True, "deleted": True, "id": sid})

    async def export_session(request: web.Request) -> web.Response:
        await require_auth(request)
        sid = request.match_info["session_id"]
        if store is None or not hasattr(store, "get_session"):
            return json_error(404, "Session not found")
        row = await asyncio.to_thread(store.get_session, sid)
        if not isinstance(row, dict):
            return json_error(404, "Session not found")
        msgs = await asyncio.to_thread(store.list_messages, sid, limit=500) if hasattr(store, "list_messages") else []
        dispatch_id = str(getattr(store, "dispatch_id", "sess_jaeger_chat") or "sess_jaeger_chat")
        payload = {"session": _format_session_row(row, now=time.time(), dispatch_id=dispatch_id), "messages": msgs}
        return web.Response(
            text=json.dumps(payload, indent=2),
            content_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="{sid}.json"',
                "Cache-Control": "no-store",
            },
        )

    app.router.add_get("/api/sessions/search", search_sessions)
    app.router.add_get("/api/sessions/stats", session_stats)
    app.router.add_get("/api/sessions/empty/count", count_empty_sessions)
    app.router.add_delete("/api/sessions/empty", delete_empty_sessions)
    app.router.add_get("/api/sessions/{session_id}", get_session_detail)
    app.router.add_patch("/api/sessions/{session_id}", rename_session)
    app.router.add_delete("/api/sessions/{session_id}", delete_session)
    app.router.add_get("/api/sessions/{session_id}/export", export_session)
