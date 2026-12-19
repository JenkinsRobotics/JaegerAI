"""Slice 4 autonomy objective planner, permission-tier gate, and rollup HTTP routes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from aiohttp import web


def register_autonomy_objective_routes(
    app: web.Application,
    *,
    autonomy_subagents_handler: Callable[..., Any] | None,
    governor: Any,
    has_owner_access: Callable[[web.Request], bool],
    owner_local_only: Callable[[web.Request], bool],
    governor_estop_active: Callable[[Any], bool],
    strict_json_object: Callable[[web.Request], Any],
    optional_json_body: Callable[[web.Request], Any],
) -> None:
    """Register /v1/autonomy/objectives* endpoints on the gateway aiohttp app."""

    async def autonomy_plans(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Work plan review requires the local owner."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "task board unavailable"}, status=501)
        if request.method == "GET":
            result = await asyncio.to_thread(autonomy_subagents_handler, "plan_list", {})
        else:
            body = await strict_json_object(request)
            if isinstance(body, web.Response):
                return body
            result = await asyncio.to_thread(autonomy_subagents_handler, "plan_move", {"plan_id": request.match_info["plan_id"], "move": body.get("move")})
        return web.json_response(result, status=200 if result.get("ok") else int(result.get("status") or 400))

    async def autonomy_objective_plan_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Objective planning requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "objectives unavailable"}, status=501)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        mode = str(body.get("mode") or "agent").strip().lower()
        estop_active = governor_estop_active(governor)
        if mode in ("agent", "build") and estop_active:
            return web.json_response({"ok": False, "code": "estop_active", "error": "estop_active"}, status=409)
        res = await asyncio.to_thread(
            autonomy_subagents_handler,
            "objective_plan",
            {**body, "estop_active": estop_active},
        )
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    async def autonomy_objectives_list_get(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Objectives require owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "objectives unavailable"}, status=501)
        raw_limit = request.query.get("limit")
        try:
            limit = int(raw_limit) if raw_limit is not None else 50
        except ValueError:
            return web.json_response({"ok": False, "error": "invalid limit"}, status=400)
        res = await asyncio.to_thread(autonomy_subagents_handler, "objective_list", {"limit": limit})
        return web.json_response(res, headers={"Cache-Control": "no-store"})

    async def autonomy_objective_rollup_get(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Objective rollup requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "objectives unavailable"}, status=501)
        objective_id = request.match_info["objective_id"]
        res = await asyncio.to_thread(autonomy_subagents_handler, "objective_rollup", {"objective_id": objective_id})
        return web.json_response(
            res,
            status=200 if res.get("ok") else int(res.get("status") or 404),
            headers={"Cache-Control": "no-store"},
        )

    async def autonomy_objective_advance_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Objective gate advance requires owner access."}, status=403)
        if autonomy_subagents_handler is None:
            return web.json_response({"ok": False, "error": "objectives unavailable"}, status=501)
        if governor_estop_active(governor):
            return web.json_response({"ok": False, "code": "estop_active", "error": "estop_active"}, status=409)
        body = await optional_json_body(request)
        if isinstance(body, web.Response):
            return body
        objective_id = request.match_info["objective_id"]
        res = await asyncio.to_thread(
            autonomy_subagents_handler,
            "objective_gate_advance",
            {**(body or {}), "objective_id": objective_id},
        )
        return web.json_response(res, status=200 if res.get("ok") else int(res.get("status") or 400))

    app.router.add_get("/v1/autonomy/board/plans", autonomy_plans)
    app.router.add_post("/v1/autonomy/board/plans/{plan_id}", autonomy_plans)
    app.router.add_post("/v1/autonomy/objectives/plan", autonomy_objective_plan_post)
    app.router.add_get("/v1/autonomy/objectives", autonomy_objectives_list_get)
    app.router.add_get("/v1/autonomy/objectives/{objective_id}/rollup", autonomy_objective_rollup_get)
    app.router.add_post("/v1/autonomy/objectives/{objective_id}/advance", autonomy_objective_advance_post)
