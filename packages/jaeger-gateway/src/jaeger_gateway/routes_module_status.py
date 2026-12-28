"""Read-only HTTP route for evidence-backed JaegerAI 40-module health & maturity status.

Gated behind JAEGER_MODULE_STATUS_ENABLED. Strictly read-only.
"""

from __future__ import annotations

import asyncio
from typing import Any

from aiohttp import web

from .diagnostics_token import has_diagnostics_read_scope
from .routes_helpers import is_owner_actor
from .runtime_modules.module_status_adapter import is_module_status_enabled

_EMPTY_SUMMARY: dict[str, int] = {
    "healthy": 0,
    "degraded": 0,
    "failing": 0,
    "stale": 0,
    "disabled": 0,
    "not_installed": 0,
    "unknown": 0,
}


def register_module_status_route(app: web.Application, *, status_port: Any = None) -> None:
    """Register GET /v1/system/module-status on app."""

    async def get_system_module_status(request: web.Request) -> web.Response:
        if not (is_owner_actor(request) or has_diagnostics_read_scope(request)):
            return web.json_response({"ok": False, "error": "Module status requires owner access."}, status=403)
        if not is_module_status_enabled():
            return web.json_response(
                {
                    "ok": True,
                    "enabled": False,
                    "flag": "JAEGER_MODULE_STATUS_ENABLED",
                    "total_modules": 0,
                    "summary": dict(_EMPTY_SUMMARY),
                    "modules": [],
                    "reason": "Module status is disabled (set JAEGER_MODULE_STATUS_ENABLED=1 to enable).",
                },
                headers={"Cache-Control": "no-store"},
            )
        port = getattr(status_port, "service", status_port)
        if port is None or not hasattr(port, "status_answer"):
            return web.json_response(
                {
                    "ok": True,
                    "enabled": True,
                    "flag": "JAEGER_MODULE_STATUS_ENABLED",
                    "total_modules": 0,
                    "summary": dict(_EMPTY_SUMMARY),
                    "modules": [],
                    "reason": "Module status service is not initialized.",
                },
                headers={"Cache-Control": "no-store"},
            )
        module_filter = (request.query.get("module") or "").strip() or None
        try:
            statuses = await asyncio.to_thread(port.status_answer, module_filter)
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        node_categories: dict[str, str] = {}
        if hasattr(port, "list_nodes"):
            try:
                for node in await asyncio.to_thread(port.list_nodes):
                    node_categories[str(getattr(node, "module", ""))] = str(getattr(node, "category", "") or "")
            except (AttributeError, RuntimeError, TypeError, ValueError):
                node_categories = {}
        modules_out: list[dict[str, Any]] = []
        summary = dict(_EMPTY_SUMMARY)
        for item in statuses:
            row = item.to_dict() if hasattr(item, "to_dict") else dict(item)
            mod_name = str(row.get("module") or "")
            if node_categories.get(mod_name):
                row["category"] = node_categories[mod_name]
            health = str(row.get("health") or "unknown").lower()
            if health in summary:
                summary[health] += 1
            else:
                summary["unknown"] += 1
            modules_out.append(row)
        return web.json_response(
            {
                "ok": True,
                "enabled": True,
                "flag": "JAEGER_MODULE_STATUS_ENABLED",
                "total_modules": len(modules_out),
                "summary": summary,
                "modules": modules_out,
            },
            headers={"Cache-Control": "no-store"},
        )

    app.router.add_get("/v1/system/module-status", get_system_module_status)


__all__ = ["register_module_status_route"]
