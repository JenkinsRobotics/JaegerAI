"""Jaeger-backed /api/agents, /api/profiles/{name}, and extended /api/sessions/* history routes."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable

from aiohttp import web

from .phone_api_state import PhoneBridgeState, json_error, no_store_json, read_json_object

_log = logging.getLogger(__name__)


def _jaeger_agent_roster(state: PhoneBridgeState, store: Any = None) -> list[dict[str, Any]]:
    descs = state.get_section("profile_descriptions")
    models = state.get_section("model_assignments")
    active = str(state.get_section("profile_overrides").get("active") or "default")

    def _model_for(key: str) -> tuple[str, str]:
        m = (models.get(key) or {}).get("main") if isinstance(models.get(key), dict) else {}
        if isinstance(m, dict):
            return str(m.get("provider") or ""), str(m.get("model") or "")
        return "", ""

    p0, m0 = _model_for("default")
    roster: list[dict[str, Any]] = [
        {
            "id": "default",
            "name": "default",
            "display_name": "Jaeger",
            "description": str(descs.get("default") or "Jaeger primary assistant"),
            "active": active == "default",
            "provider": p0,
            "model": m0,
            "source": "jaeger",
            "backend": "jaeger",
        }
    ]
    try:
        import jaeger_cognition

        for agent in getattr(jaeger_cognition, "BUILTIN_SPECIALIST_AGENTS", ()):
            d = agent.to_dict() if hasattr(agent, "to_dict") else {}
            aid = str(d.get("agent_id") or d.get("id") or d.get("name") or "").strip()
            if not aid or aid == "default":
                continue
            ap, am = _model_for(aid)
            roster.append({
                "id": aid,
                "name": aid,
                "display_name": str(d.get("display_name") or d.get("name") or d.get("title") or aid.replace("_", " ").title()),
                "description": str(descs.get(aid) or d.get("description") or ""),
                "active": active == aid,
                "provider": ap,
                "model": am,
                "source": "jaeger",
                "backend": "jaeger",
            })
    except ImportError as exc:
        _log.debug("jaeger_cognition unavailable while building agent roster: %s", exc)
    if store is not None:
        try:
            from ...agent_registry import list_canonical_agents

            seen_so_far = {r["id"] for r in roster}
            for canon in list_canonical_agents(store=store):
                cid = str(canon.get("agent_id") or "").strip()
                if not cid or cid in seen_so_far:
                    continue
                seen_so_far.add(cid)
                cp, cm = _model_for(cid)
                roster.append({
                    "id": cid,
                    "name": cid,
                    "display_name": str(canon.get("name") or cid),
                    "description": str(descs.get(cid) or canon.get("description") or ""),
                    "active": active == cid,
                    "provider": cp,
                    "model": cm,
                    "source": "jaeger",
                    "backend": "jaeger",
                })
        except Exception:  # noqa: BLE001
            _log.debug("Could not merge store canonical agents into phone roster", exc_info=True)
    seen = {r["id"] for r in roster}
    for cid, citem in state.get_section("custom_profiles").items():
        if not isinstance(citem, dict) or cid in seen:
            continue
        cp, cm = _model_for(cid)
        roster.append({
            "id": cid,
            "name": cid,
            "display_name": str(citem.get("display_name") or cid),
            "description": str(descs.get(cid) or citem.get("description") or ""),
            "active": active == cid,
            "provider": cp,
            "model": cm,
            "source": "jaeger",
            "backend": "jaeger",
        })
    return roster


def register_phone_agent_history_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    store: Any = None,
) -> None:
    """Register /api/agents, /api/profiles/{name}, and extended session history/management routes."""

    def _is_home(sid: str) -> bool:
        return sid == getattr(store, "dispatch_id", "sess_jaeger_chat") or sid.startswith("sess_phone_home_")

    async def list_agents(request: web.Request) -> web.Response:
        await require_auth(request)
        agents = _jaeger_agent_roster(state, store=store)
        return no_store_json({"agents": agents, "total": len(agents), "backend": "jaeger"})

    async def get_agent_detail(request: web.Request) -> web.Response:
        await require_auth(request)
        aid = request.match_info["agent_id"]
        for row in _jaeger_agent_roster(state, store=store):
            if row["id"] == aid:
                return no_store_json(row)
        return json_error(404, f"Agent '{aid}' not found.")

    async def get_profile_detail(request: web.Request) -> web.Response:
        await require_auth(request)
        name = request.match_info["name"]
        souls = state.get_section("profile_souls")
        for row in _jaeger_agent_roster(state, store=store):
            if row["name"] == name:
                return no_store_json({**row, "soul": str(souls.get(name) or "")})
        return json_error(404, f"Profile '{name}' not found.")

    async def _load_messages(sid: str, limit: int = 500) -> list[dict[str, Any]] | None:
        if store is None or not hasattr(store, "get_session"):
            return None
        row = await asyncio.to_thread(store.get_session, sid)
        if not isinstance(row, dict):
            return None
        if not hasattr(store, "list_messages"):
            return []
        msgs = await asyncio.to_thread(store.list_messages, sid, limit=limit)
        return [m for m in (msgs or ()) if isinstance(m, dict)]

    async def get_session_message(request: web.Request) -> web.Response:
        await require_auth(request)
        sid = request.match_info["session_id"]
        mid = str(request.match_info["message_id"])
        msgs = await _load_messages(sid)
        if msgs is None:
            return json_error(404, "Session not found")
        for m in msgs:
            if str(m.get("id") or m.get("message_id") or "") == mid:
                return no_store_json({"session_id": sid, "message": m})
        return json_error(404, "Message not found")

    async def get_session_messages_around(request: web.Request) -> web.Response:
        from .phone_protocol import transcript

        await require_auth(request)
        sid = request.match_info["session_id"]
        target = str(
            request.query.get("row_id")
            or request.query.get("message_id")
            or request.query.get("id")
            or ""
        ).strip()
        try:
            limit = min(max(int(request.query.get("limit") or request.query.get("radius") or 60), 1), 120)
            raw_preview = request.query.get("tool_preview_chars")
            tool_preview_chars = max(0, min(100_000, int(raw_preview))) if raw_preview not in (None, "") else None
        except ValueError:
            return json_error(400, "Invalid numeric query parameter.")
        if store is None or not hasattr(store, "get_session"):
            return json_error(404, "Session not found")
        row = await asyncio.to_thread(store.get_session, sid)
        if not isinstance(row, dict):
            return json_error(404, "Session not found")
        if target and hasattr(store, "history_page"):
            try:
                anchor = int(target)
                page = await asyncio.to_thread(
                    store.history_page,
                    sid,
                    limit=limit,
                    offset=0,
                    order="oldest",
                    before_id=None,
                    around_id=anchor,
                )
            except ValueError:
                return json_error(400, "Invalid row_id")
            except KeyError:
                return json_error(404, "Message not found")
            rows = [dict(r, session_id=sid, observed=0, active=1, compacted=0) for r in transcript(page["messages"])]
            if tool_preview_chars and tool_preview_chars > 0:
                for r in rows:
                    if r.get("role") == "tool" and isinstance(r.get("content"), str) and len(r["content"]) > tool_preview_chars:
                        r["content"] = r["content"][:tool_preview_chars] + "…"
                        r["text"] = r["content"]
            anchor_idx = next((i for i, r in enumerate(rows) if r.get("id") == anchor), 0)
            return no_store_json({
                "session_id": sid,
                "messages": rows,
                "anchor_index": anchor_idx,
                "total": page["total"],
                "pagination": {
                    "limit": limit,
                    "offset": page["offset"],
                    "returned": len(rows),
                    "has_older": bool(page["has_older"]),
                    "has_newer": bool(page["has_newer"]),
                    "total": page["total"],
                },
            })
        msgs = await _load_messages(sid, limit=limit)
        if msgs is None:
            return json_error(404, "Session not found")
        rows = [dict(r, session_id=sid, observed=0, active=1, compacted=0) for r in transcript(msgs[-limit:])]
        return no_store_json({
            "session_id": sid,
            "messages": rows,
            "total": len(msgs),
            "pagination": {
                "limit": limit,
                "offset": max(0, len(msgs) - len(rows)),
                "returned": len(rows),
                "has_older": len(msgs) > len(rows),
                "has_newer": False,
                "total": len(msgs),
            },
        })

    async def get_session_timeline(request: web.Request) -> web.Response:
        await require_auth(request)
        sid = request.match_info["session_id"]
        msgs = await _load_messages(sid)
        if msgs is None:
            return json_error(404, "Session not found")
        items = [
            {
                "id": m.get("id") or m.get("message_id"),
                "role": m.get("role") or "assistant",
                "timestamp": m.get("created_at") or m.get("timestamp"),
                "preview": str(m.get("content") or "")[:120],
            }
            for m in msgs
        ]
        return no_store_json({"session_id": sid, "timeline": items, "total": len(items)})

    async def get_latest_descendant(request: web.Request) -> web.Response:
        await require_auth(request)
        sid = request.match_info["session_id"]
        if store is None or not hasattr(store, "get_session"):
            return json_error(404, "Session not found")
        row = await asyncio.to_thread(store.get_session, sid)
        if not isinstance(row, dict):
            return json_error(404, "Session not found")
        return no_store_json({"session_id": sid, "latest_descendant_id": sid})

    async def bulk_delete_sessions(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        ids = body.get("session_ids") or body.get("ids") or []
        if not isinstance(ids, list):
            return json_error(400, "session_ids must be a list")
        deleted: list[str] = []
        skipped: list[str] = []
        if store is not None and hasattr(store, "delete_session"):
            for raw in ids:
                sid = str(raw or "").strip()
                if not sid or _is_home(sid):
                    skipped.append(sid)
                    continue
                if await asyncio.to_thread(store.delete_session, sid):
                    deleted.append(sid)
                else:
                    skipped.append(sid)
        return no_store_json({"ok": True, "deleted": deleted, "skipped": skipped, "deleted_count": len(deleted)})

    async def prune_sessions(request: web.Request) -> web.Response:
        await require_auth(request)
        pruned = 0
        if store is not None and hasattr(store, "list_sessions_with_counts") and hasattr(store, "delete_session"):
            rows = await asyncio.to_thread(store.list_sessions_with_counts, limit=500)
            for r in rows:
                sid = str(r.get("session_id") or "")
                if int(r.get("message_count") or 0) == 0 and sid and not _is_home(sid):
                    if await asyncio.to_thread(store.delete_session, sid):
                        pruned += 1
        return no_store_json({"ok": True, "pruned": pruned})

    app.router.add_get("/api/agents", list_agents)
    app.router.add_get("/api/agents/{agent_id}", get_agent_detail)
    app.router.add_get("/api/profiles/{name}", get_profile_detail)
    app.router.add_post("/api/sessions/bulk-delete", bulk_delete_sessions)
    app.router.add_post("/api/sessions/prune", prune_sessions)
    app.router.add_get("/api/sessions/{session_id}/latest-descendant", get_latest_descendant)
    app.router.add_get("/api/sessions/{session_id}/timeline", get_session_timeline)
    app.router.add_get("/api/sessions/{session_id}/messages/around", get_session_messages_around)
    app.router.add_get("/api/sessions/{session_id}/messages/{message_id}", get_session_message)
