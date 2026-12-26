"""Owner-local aiohttp routes for Gateway reliability controls (P1-2 / M4).

Exposes inspection and owner-local control over:
- IdleRestartController (drain status, graceful drain request, drain cancel)
- DeliveryLedger (obligation listing/stats, crash-restart in-flight recovery)
- RuntimeLock (active lock-owner metadata on the Gateway state directory)
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from aiohttp import web

from .delivery_ledger import DeliveryLedger
from .idle_restart import IdleRestartController
from .routes_helpers import emit_global, optional_json_body, owner_local_only
from .runtime_lock import inspect_owner

IDLE_RESTART_KEY: web.AppKey[IdleRestartController] = web.AppKey("idle_restart", IdleRestartController)
DELIVERY_LEDGER_KEY: web.AppKey[DeliveryLedger] = web.AppKey("delivery_ledger", DeliveryLedger)

_VALID_LEDGER_STATUSES = frozenset({"pending", "in_flight", "delivered", "dead_letter"})


def register_reliability_routes(
    app: web.Application,
    *,
    state_dir: Path,
    idle_restart: IdleRestartController,
    delivery_ledger: DeliveryLedger,
    global_bus: Any = None,
    store: Any = None,
    hub: Any = None,
) -> None:
    """Register owner-local /v1/system/reliability, /v1/system/restart/*, and /v1/system/delivery-ledger* routes."""
    app[IDLE_RESTART_KEY] = idle_restart
    app[DELIVERY_LEDGER_KEY] = delivery_ledger

    async def get_reliability_status(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Reliability status is owner-local only."}, status=403)
        owner = await asyncio.to_thread(inspect_owner, state_dir)
        stats = await asyncio.to_thread(delivery_ledger.stats)
        return web.json_response(
            {
                "ok": True,
                "idle_restart": idle_restart.status(),
                "delivery_ledger": stats,
                "runtime_lock": owner.to_dict() if owner is not None else None,
            }
        )

    async def post_restart_drain(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Restart drain is owner-local only."}, status=403)
        body = await optional_json_body(request)
        reason = str(body.get("reason") or "owner_http_drain").strip() or "owner_http_drain"
        raw_timeout = body.get("drain_timeout_seconds", 30.0)
        try:
            timeout_s = max(0.0, min(300.0, float(raw_timeout)))
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "error": "drain_timeout_seconds must be a number."}, status=400)
        try:
            result = await idle_restart.request_restart(reason=reason, drain_timeout_seconds=timeout_s)
        except RuntimeError as exc:
            return web.json_response(
                {"ok": False, "error": str(exc), "status": idle_restart.status()},
                status=409,
            )
        payload = {
            "ok": result.drained,
            "drained": result.drained,
            "timed_out": result.timed_out,
            "reason": result.reason,
            "elapsed_seconds": result.elapsed_seconds,
            "remaining": result.remaining_ids,
            "status": idle_restart.status(),
        }
        emit_global(global_bus, "system.restart_drain", payload)
        return web.json_response(payload, status=200 if result.drained else 409)

    async def post_restart_cancel(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Restart cancel is owner-local only."}, status=403)
        cancelled = idle_restart.cancel_restart()
        payload = {"ok": True, "cancelled": cancelled, "status": idle_restart.status()}
        if cancelled:
            emit_global(global_bus, "system.restart_drain_cancelled", payload)
        return web.json_response(payload)

    async def get_delivery_ledger(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Delivery ledger is owner-local only."}, status=403)
        status = request.query.get("status")
        if status is not None and status not in _VALID_LEDGER_STATUSES:
            return web.json_response(
                {"ok": False, "error": f"Invalid status {status!r}; expected one of {sorted(_VALID_LEDGER_STATUSES)}."},
                status=400,
            )
        channel = request.query.get("channel") or None
        raw_limit = request.query.get("limit", "50")
        try:
            limit = max(1, min(200, int(raw_limit)))
        except ValueError:
            return web.json_response({"ok": False, "error": "limit must be an integer."}, status=400)
        stats = await asyncio.to_thread(delivery_ledger.stats)
        items = await asyncio.to_thread(delivery_ledger.list_obligations, status=status, channel=channel, limit=limit)
        return web.json_response(
            {
                "ok": True,
                "stats": stats,
                "obligations": [item.to_dict() for item in items],
            }
        )

    async def post_delivery_ledger_recover(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Delivery ledger recovery is owner-local only."}, status=403)
        body = await optional_json_body(request)
        owner = str(body.get("owner") or "").strip() or None
        recovered = await asyncio.to_thread(delivery_ledger.recover_in_flight, owner=owner)
        stats = await asyncio.to_thread(delivery_ledger.stats)
        payload = {"ok": True, "recovered": recovered, "stats": stats}
        emit_global(global_bus, "system.delivery_ledger_recovered", payload)
        return web.json_response(payload)

    app.router.add_get("/v1/system/reliability", get_reliability_status)
    app.router.add_post("/v1/system/restart/drain", post_restart_drain)
    app.router.add_post("/v1/system/restart/cancel", post_restart_cancel)
    app.router.add_get("/v1/system/delivery-ledger", get_delivery_ledger)
    app.router.add_post("/v1/system/delivery-ledger/recover", post_delivery_ledger_recover)

    from .routes_self_repair import register_self_repair_routes

    register_self_repair_routes(app, state_dir=state_dir, store=store, hub=hub, global_bus=global_bus)


__all__ = ["DELIVERY_LEDGER_KEY", "IDLE_RESTART_KEY", "register_reliability_routes"]
