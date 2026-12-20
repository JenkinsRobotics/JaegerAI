"""Modular aiohttp routes for 1-file TEAM.md team packs and ACP coding agents."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import asyncio
from typing import Any, Mapping

from aiohttp import web

from .routes_helpers import is_owner_actor, optional_json_body, owner_local_only, strict_json_object
from .team_pack import TeamPackError


def _err_resp(exc: Exception) -> web.Response:
    if isinstance(exc, TeamPackError):
        return web.json_response({"ok": False, "code": exc.code, "error": str(exc)}, status=exc.status)
    return web.json_response({"ok": False, "error": str(exc)}, status=400)


def register_team_packs_acp_routes(
    app: web.Application,
    *,
    grokbot_team: Mapping[str, Any] | None = None,
    global_bus: Any = None,
    store: Any = None,
) -> None:
    """Register `/v1/team-packs/*` and `/v1/acp/*`."""
    ctx = dict(grokbot_team or {})
    pack_importer = ctx.get("import_team_pack")
    pack_exporter = ctx.get("export_team_pack")
    acp_bridge = ctx.get("acp_bridge")

    # ── 1-File TEAM.md Packs ─────────────────────────────────────────────────
    async def import_team_pack_route(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Owner authentication required"}, status=403)
        if pack_importer is None:
            return web.json_response({"ok": False, "error": "Team pack importer unavailable"}, status=503)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        md = str(body.get("markdown") or body.get("content") or "")
        try:
            res = await asyncio.to_thread(pack_importer, md)
            return web.json_response(res, status=201)
        except Exception as exc:  # noqa: BLE001
            logger.debug("handled exception in routes_team_packs_acp", exc_info=True)
            return _err_resp(exc)

    async def export_team_pack_route(request: web.Request) -> web.Response:
        if pack_exporter is None:
            return web.json_response({"ok": False, "error": "Team pack exporter unavailable"}, status=503)
        name = (request.query.get("name") or "Jaeger Team").strip()
        md = pack_exporter(name=name)
        if (request.query.get("format") or "").lower() == "markdown":
            return web.Response(text=md, content_type="text/markdown")
        return web.json_response({"ok": True, "name": name, "markdown": md})

    # ── Wave 3 ACP External Coding Agents ────────────────────────────────────
    async def list_acp_agents_route(_request: web.Request) -> web.Response:
        if acp_bridge is None:
            return web.json_response({"ok": True, "agents": [], "count": 0, "available": False})
        agents = acp_bridge.list_agents()
        return web.json_response({"ok": True, "agents": agents, "count": len(agents), "available": True})

    async def discover_acp_agents_route(_request: web.Request) -> web.Response:
        if acp_bridge is None:
            return web.json_response({"ok": False, "error": "ACP bridge unavailable"}, status=503)
        agents = await asyncio.to_thread(acp_bridge.discover, True)
        return web.json_response({"ok": True, "agents": agents, "count": len(agents)})

    async def run_acp_route(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Owner authentication required"}, status=403)
        if acp_bridge is None:
            return web.json_response({"ok": False, "error": "ACP bridge unavailable"}, status=503)
        body = await optional_json_body(request)
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return web.json_response({"ok": False, "error": "prompt is required"}, status=400)
        try:
            res = await asyncio.to_thread(
                acp_bridge.run_prompt,
                agent_ids=body.get("agent_ids") or ([str(body["agent_id"])] if body.get("agent_id") else None),
                prompt=prompt,
                cwd=str(body.get("cwd") or "") or None,
                thread_id=str(body.get("thread_id") or ""),
                use_worktree=bool(body.get("use_worktree", False)),
                timeout_s=float(body.get("timeout_s") or 120.0),
            )
            return web.json_response(res, status=200 if res.get("ok") else 502)
        except Exception as exc:  # noqa: BLE001
            logger.debug("handled exception in routes_team_packs_acp", exc_info=True)
            return _err_resp(exc)

    async def acp_continuation_route(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "ACP continuation requires the local owner."}, status=403)
        if store is None:
            return web.json_response({"ok": False, "error": "ACP continuation unavailable."}, status=503)
        session_id, agent_id = request.match_info["session_id"], request.match_info["agent_id"]
        if request.method == "POST":
            body = await strict_json_object(request)
            if isinstance(body, web.Response):
                return body
            request_id = body.get("request_id")
            if not isinstance(request_id, str) or not request_id:
                return web.json_response({"ok": False, "error": "The reviewed request_id is required."}, status=400)
            reviewed = await asyncio.to_thread(store.review_acp_dispatch, session_id, agent_id, request_id)
            if not reviewed:
                return web.json_response({"ok": False, "error": "That receipt is no longer current or is still running."}, status=409)
        receipt = await asyncio.to_thread(store.acp_continuation, session_id, agent_id)
        return web.json_response({"ok": True, "receipt": receipt})

    app.router.add_post("/v1/team-packs/import", import_team_pack_route)
    app.router.add_get("/v1/team-packs/export", export_team_pack_route)
    app.router.add_get("/v1/acp/agents", list_acp_agents_route)
    app.router.add_post("/v1/acp/discover", discover_acp_agents_route)
    app.router.add_post("/v1/acp/run", run_acp_route)
    continuation_path = "/v1/sessions/{session_id}/acp-continuation/{agent_id}"
    app.router.add_get(continuation_path, acp_continuation_route)
    app.router.add_post(continuation_path, acp_continuation_route)


__all__ = ["register_team_packs_acp_routes"]
