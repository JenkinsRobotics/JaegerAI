"""REST endpoints for Jaeger's Paperclip-inspired framework-agnostic agent adapter layer."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from aiohttp import web

from jaeger_orchestration.paperclip_adapters import (
    AdapterExecutionContext,
    AdapterRegistry,
    build_default_adapter_registry,
)

from .routes_helpers import has_owner_access


def register_paperclip_adapter_routes(
    app: web.Application,
    *,
    registry: AdapterRegistry | None = None,
    default_cwd: str = "",
) -> AdapterRegistry:
    reg = registry or build_default_adapter_registry()

    async def adapters_list_get(request: web.Request) -> web.Response:
        probe = request.query.get("probe", "1").strip().lower() not in ("0", "false", "no")
        rows = await asyncio.to_thread(reg.list_adapters, probe=probe)
        return web.json_response({"ok": True, "adapters": rows})

    async def adapter_probe_post(request: web.Request) -> web.Response:
        adapter_type = request.match_info.get("adapter_type", "").strip()
        ad = reg.get(adapter_type)
        if ad is None:
            return web.json_response({"ok": False, "error": f"Unknown adapter '{adapter_type}'."}, status=404)
        try:
            body = await request.json() if request.can_read_body else {}
        except ValueError:
            body = {}
        cfg = body.get("config") if isinstance(body, dict) and isinstance(body.get("config"), dict) else None
        res = await asyncio.to_thread(ad.probe, cfg)
        return web.json_response({"ok": True, "probe": res.to_dict()})

    async def adapter_run_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        adapter_type = request.match_info.get("adapter_type", "").strip()
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "error": "JSON object required."}, status=400)
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return web.json_response({"ok": False, "error": "'prompt' is required."}, status=400)
        cwd = str(body.get("cwd") or default_cwd or ".").strip()
        timeout_s = float(body.get("timeout_s") or 120.0)
        run_id = str(body.get("run_id") or f"adp_{uuid.uuid4().hex[:10]}")
        task_id = str(body.get("task_id") or "").strip()
        agent_id = str(body.get("agent_id") or "").strip() or None
        cfg = body.get("config") if isinstance(body.get("config"), dict) else None
        ctx = AdapterExecutionContext(
            run_id=run_id, prompt=prompt, cwd=cwd, task_id=task_id, timeout_s=timeout_s
        )
        res = await asyncio.to_thread(reg.execute, adapter_type, ctx, config=cfg, agent_id=agent_id)
        status = 200 if res.ok else (402 if res.error_family == "budget_exceeded" else 400)
        return web.json_response({"ok": res.ok, "result": res.to_dict()}, status=status)

    app.router.add_get("/v1/adapters", adapters_list_get)
    app.router.add_post("/v1/adapters/{adapter_type}/probe", adapter_probe_post)
    app.router.add_post("/v1/adapters/{adapter_type}/run", adapter_run_post)
    return reg
