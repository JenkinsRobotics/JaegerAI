"""Owner-local HTTP routes for Jaeger's rollback-safe self-repair status & receipt delivery."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from aiohttp import web

from .routes_helpers import optional_json_body, owner_local_only
from .runtime_modules.self_repair_service import record_repair_receipt, self_repair_status


def register_self_repair_routes(
    app: web.Application,
    *,
    state_dir: Path | None = None,
    store: Any = None,
    hub: Any = None,
    global_bus: Any = None,
    runtime: Any = None,
) -> None:
    """Register `/v1/system/self-repair/status` and `/v1/system/self-repair/receipt`."""

    def _rt(request: web.Request) -> Any:
        found = runtime or request.app.get("runtime")
        if found is not None:
            return found
        if state_dir is not None:
            return SimpleNamespace(state_dir=state_dir, store=store, hub=hub, global_bus=global_bus)
        return None

    async def get_status(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Self-repair status is owner-local only."}, status=403)
        rt = _rt(request)
        if rt is None:
            return web.json_response({"ok": False, "error": "Runtime unavailable."}, status=503)
        rid = (request.query.get("repair_id") or "").strip() or None
        data = await asyncio.to_thread(self_repair_status, rt, repair_id=rid)
        return web.json_response(data)

    async def post_receipt(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Self-repair receipt is owner-local only."}, status=403)
        rt = _rt(request)
        if rt is None:
            return web.json_response({"ok": False, "error": "Runtime unavailable."}, status=503)
        body = await optional_json_body(request)
        if not body or not body.get("repair_id"):
            return web.json_response({"ok": False, "error": "repair_id is required."}, status=400)
        res = await asyncio.to_thread(record_repair_receipt, rt, body)
        return web.json_response(res)

    app.router.add_get("/v1/system/self-repair/status", get_status)
    app.router.add_post("/v1/system/self-repair/receipt", post_receipt)


__all__ = ["register_self_repair_routes"]
