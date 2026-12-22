"""Hermes-compatible /api/profiles/* and /api/sessions/* extensions backed by Jaeger's store."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Callable

from aiohttp import web

_log = logging.getLogger(__name__)

from .phone_api_state import PhoneBridgeState, json_error, no_store_json, read_json_object
from .phone_profiles import session_profile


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


def _format_session_row(row: dict[str, Any]) -> dict[str, Any]:
    sid = str(row.get("session_id") or row.get("id") or "")
    prof = session_profile(row) or "default"
    return {
        "id": sid,
        "session_id": sid,
        "title": str(row.get("title") or "Untitled"),
        "profile": prof,
        "model": row.get("model") or "",
        "message_count": int(row.get("message_count") or 0),
        "started_at": row.get("created_at"),
        "last_active": row.get("updated_at") or row.get("created_at"),
        "archived": bool(row.get("archived", False)),
        "source": "jaeger",
        "input_tokens": int(row.get("input_tokens") or 0),
        "output_tokens": int(row.get("output_tokens") or 0),
        "estimated_cost_usd": float(row.get("estimated_cost_usd") or 0.0),
        "actual_cost_usd": float(row.get("actual_cost_usd") or 0.0),
    }


def register_phone_profile_session_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    store: Any = None,
) -> None:
    """Register extended profile and session endpoints backed by Jaeger's store."""

    def _is_home(sid: str) -> bool:
        return sid == "sess_jaeger_chat" or sid.startswith("sess_phone_home_")

    async def set_active_profile(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        name = str(body.get("profile") or body.get("name") or "").strip()
        if not name or name not in _known_profiles():
            return json_error(404, f"Unknown profile '{name}'.")
        state.update_section("profile_overrides", lambda sec: {**sec, "active": name})
        return no_store_json({"ok": True, "active": name, "profile": name})

    async def profiles_sessions(request: web.Request) -> web.Response:
        await require_auth(request)
        limit = min(max(int(request.query.get("limit") or 50), 1), 500)
        prof_filter = str(request.query.get("profile") or "").strip()
        rows: list[dict[str, Any]] = []
        if store is not None:
            raw = await asyncio.to_thread(
                store.list_sessions_with_counts if hasattr(store, "list_sessions_with_counts") else store.list_sessions,
                limit=limit,
            )
            for item in raw or ():
                if not isinstance(item, dict):
                    continue
                formatted = _format_session_row(item)
                if prof_filter and prof_filter != "all" and formatted["profile"] != prof_filter:
                    continue
                rows.append(formatted)
        return no_store_json({
            "sessions": rows,
            "total": len(rows),
            "recents": {"sessions": rows, "total": len(rows), "has_more": False},
            "cron": {"sessions": [], "total": 0, "has_more": False},
            "messaging": {"sessions": [], "total": 0, "has_more": False},
            "errors": [],
        })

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
        return no_store_json(_format_session_row(row))

    async def rename_session(request: web.Request) -> web.Response:
        await require_auth(request)
        sid = request.match_info["session_id"]
        body = await read_json_object(request)
        title = str(body.get("title") or "").strip()
        if not 1 <= len(title) <= 200:
            return json_error(400, "title must be 1..200 characters")
        if _is_home(sid):
            return json_error(403, "Cannot rename canonical home session")
        if store is None or not hasattr(store, "rename_session"):
            return json_error(404, "Session not found")
        updated = await asyncio.to_thread(store.rename_session, sid, title)
        if updated is None:
            return json_error(404, "Session not found")
        return no_store_json({"ok": True, "id": sid, "title": title})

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
        payload = {"session": _format_session_row(row), "messages": msgs}
        return web.Response(
            text=json.dumps(payload, indent=2),
            content_type="application/json",
            headers={
                "Content-Disposition": f'attachment; filename="{sid}.json"',
                "Cache-Control": "no-store",
            },
        )

    app.router.add_post("/api/profiles/active", set_active_profile)
    app.router.add_get("/api/profiles/sessions", profiles_sessions)
    app.router.add_get("/api/profiles/sessions/sidebar", profiles_sessions)
    app.router.add_get("/api/profiles/{name}/soul", get_profile_soul)
    app.router.add_put("/api/profiles/{name}/soul", put_profile_soul)
    app.router.add_put("/api/profiles/{name}/description", put_profile_description)
    app.router.add_put("/api/profiles/{name}/model", put_profile_model)

    app.router.add_get("/api/sessions/search", search_sessions)
    app.router.add_get("/api/sessions/stats", session_stats)
    app.router.add_get("/api/sessions/empty/count", count_empty_sessions)
    app.router.add_delete("/api/sessions/empty", delete_empty_sessions)
    app.router.add_get("/api/sessions/{session_id}", get_session_detail)
    app.router.add_patch("/api/sessions/{session_id}", rename_session)
    app.router.add_delete("/api/sessions/{session_id}", delete_session)
    app.router.add_get("/api/sessions/{session_id}/export", export_session)
