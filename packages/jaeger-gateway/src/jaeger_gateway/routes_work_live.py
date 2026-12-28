"""GET /v1/work/live — owner-only Live Work snapshot."""

from __future__ import annotations

import asyncio
from aiohttp import web

from .diagnostics_token import has_diagnostics_read_scope
from .routes_helpers import is_owner_actor
from .runtime_modules.live_work_wiring import current_live_work_runtime, snapshot_for_runtime

LIVE_WORK_RUNTIME_KEY = web.AppKey("live_work_runtime", object)


def register_work_live_route(app: web.Application) -> None:
    async def get_work_live(request: web.Request) -> web.Response:
        if not (is_owner_actor(request) or has_diagnostics_read_scope(request)):
            return web.json_response({"ok": False, "error": "Live work requires owner access."}, status=403)
        rt = request.app.get(LIVE_WORK_RUNTIME_KEY) or current_live_work_runtime()
        if rt is None:
            return web.json_response({"ok": False, "error": "Live work feed is not initialized."}, status=503)
        project_id = (request.query.get("project_id") or "").strip() or None
        raw_limit = (request.query.get("receipts_limit") or "20").strip()
        try:
            receipts_limit = int(raw_limit)
        except ValueError:
            return web.json_response({"ok": False, "error": "receipts_limit must be an integer"}, status=400)
        receipts_limit = max(1, min(receipts_limit, 50))
        snapshot = await asyncio.to_thread(
            snapshot_for_runtime, rt, project_id=project_id, receipts_limit=receipts_limit
        )
        return web.json_response({"ok": True, "snapshot": snapshot}, headers={"Cache-Control": "no-store"})

    app.router.add_get("/v1/work/live", get_work_live)


__all__ = ["LIVE_WORK_RUNTIME_KEY", "register_work_live_route"]
