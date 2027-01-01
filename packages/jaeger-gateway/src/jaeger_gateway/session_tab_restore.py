"""Revalidate only explicitly open teammate tabs without creating a DM or listing internal sessions."""

from __future__ import annotations

import asyncio
from typing import Any

from aiohttp import web

from .routes_helpers import BOT_ROSTER_KEY, has_owner_access
from .runtime_modules.bot_dm_service import resolve_canonical_bot_session_id


def _direct_tab(store: Any, roster: Any, sid: str) -> dict[str, Any] | None:
    if not sid.startswith("sess_bot_") or len(sid) > 256 or roster is None:
        return None
    row = store.get_session(sid)
    if not row or row.get("archived") or row.get("status") == "archived":
        return None
    meta = row.get("metadata") or {}
    if meta.get("kind") != "bot_dm" or meta.get("internal") is not True or meta.get("hidden") or meta.get("archived"):
        return None
    agent = meta.get("bot_id")
    if not isinstance(agent, str) or not agent:
        return None
    bot = roster.get(agent)
    if not bot or bot.bot_id != agent or not bot.enabled:
        return None
    if resolve_canonical_bot_session_id(store, agent, bot_roster=roster) != sid:
        return None
    return {
        "session_id": sid, "canonical_session_id": sid, "is_home": True, "agent_id": agent,
        "updated_at": row.get("updated_at"), "title": row.get("title") or f"Direct Chat · {bot.name}",
    }


def register_tab_restore(app: web.Application, store: Any, bot_roster: Any) -> None:
    async def restore(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        ids = list(dict.fromkeys(request.query.getall("id", [])))
        if not 1 <= len(ids) <= 32:
            return web.json_response({"ok": False, "error": "Provide 1 to 32 tab identifiers."}, status=400)
        roster = bot_roster if bot_roster is not None else request.app.get(BOT_ROSTER_KEY)

        def read_tabs() -> list[dict[str, Any]]:
            return [row for sid in ids if (row := _direct_tab(store, roster, sid)) is not None]

        return web.json_response({"ok": True, "sessions": await asyncio.to_thread(read_tabs)},
                                 headers={"Cache-Control": "no-store"})

    app.router.add_get("/v1/sessions/with-agent", restore)
