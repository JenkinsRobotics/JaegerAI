"""GET /v1/work/live and owner-only plan supervision & artifact routes."""

from __future__ import annotations

import asyncio

from aiohttp import web
from jaeger_orchestration import (
    approve_plan,
    get_plan_artifacts,
    steer_plan,
    upsert_plan_artifact,
)

from .diagnostics_token import has_diagnostics_read_scope
from .routes_helpers import is_owner_actor
from .runtime_modules.live_work_wiring import (
    current_live_work_runtime,
    snapshot_for_runtime,
)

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

    def _owner_board(request: web.Request):
        if not is_owner_actor(request):
            return None, web.json_response({"ok": False, "error": "Plan supervision requires owner access."}, status=403)
        rt = request.app.get(LIVE_WORK_RUNTIME_KEY) or current_live_work_runtime()
        board = getattr(rt, "task_board", None) if rt is not None else None
        if board is None:
            return None, web.json_response({"ok": False, "error": "Task board is not initialized."}, status=503)
        return (rt, board), None

    async def post_plan_approve(request: web.Request) -> web.Response:
        pair, err = _owner_board(request)
        if err is not None:
            return err
        _rt, board = pair
        plan_id = request.match_info["plan_id"].strip()
        try:
            body = await request.json() if request.can_read_body else {}
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        note = str(body.get("note") or "")
        auto_run = bool(body.get("auto_run", False))
        try:
            result = await asyncio.to_thread(approve_plan, board, plan_id, note=note, auto_run=auto_run)
        except (KeyError, ValueError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        return web.json_response({"ok": True, "supervision": result}, headers={"Cache-Control": "no-store"})

    async def post_plan_steer(request: web.Request) -> web.Response:
        pair, err = _owner_board(request)
        if err is not None:
            return err
        rt, board = pair
        plan_id = request.match_info["plan_id"].strip()
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        directive = str(body.get("directive") or body.get("prompt") or "").strip()
        if not directive:
            return web.json_response({"ok": False, "error": "directive is required."}, status=400)
        target_step_id = str(body.get("target_step_id") or "")
        target_agent = str(body.get("target_agent") or "")
        orchestrator = getattr(rt, "subagents", None)
        try:
            result = await asyncio.to_thread(
                steer_plan,
                board,
                plan_id,
                directive,
                target_step_id=target_step_id,
                target_agent=target_agent,
                orchestrator=orchestrator,
            )
        except (KeyError, ValueError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        return web.json_response({"ok": True, "supervision": result}, headers={"Cache-Control": "no-store"})

    async def get_plan_artifacts_route(request: web.Request) -> web.Response:
        pair, err = _owner_board(request)
        if err is not None:
            return err
        _rt, board = pair
        plan_id = request.match_info["plan_id"].strip()
        artifacts = await asyncio.to_thread(get_plan_artifacts, board, plan_id)
        return web.json_response({"ok": True, "plan_id": plan_id, "artifacts": artifacts}, headers={"Cache-Control": "no-store"})

    async def put_plan_artifacts_route(request: web.Request) -> web.Response:
        pair, err = _owner_board(request)
        if err is not None:
            return err
        _rt, board = pair
        plan_id = request.match_info["plan_id"].strip()
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        artifact_type = str(body.get("artifact_type") or "").strip()
        if not artifact_type:
            return web.json_response({"ok": False, "error": "artifact_type is required."}, status=400)
        try:
            artifact = await asyncio.to_thread(
                upsert_plan_artifact,
                board,
                plan_id,
                artifact_type,
                title=str(body.get("title") or ""),
                summary=str(body.get("summary") or ""),
                content=body.get("content") if isinstance(body.get("content"), dict) else None,
                evidence=body.get("evidence") if isinstance(body.get("evidence"), list) else None,
                updated_by=str(body.get("updated_by") or "owner"),
            )
        except (KeyError, ValueError) as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response({"ok": True, "artifact": artifact}, headers={"Cache-Control": "no-store"})

    async def get_work_review_diff(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Work review requires owner access."}, status=403)
        session_id = (request.query.get("session_id") or "").strip() or None
        return web.json_response(
            {"ok": True, "unified_diff": "", "session_id": session_id},
            headers={"Cache-Control": "no-store"},
        )

    async def post_work_review_feedback(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"ok": False, "error": "Work review requires owner access."}, status=403)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        summary = str(body.get("summary") or "").strip()
        comments = body.get("comments") if isinstance(body.get("comments"), list) else []
        if not summary and not comments:
            return web.json_response({"ok": False, "error": "summary or comments required."}, status=400)
        return web.json_response(
            {"ok": True, "delivered": True, "comment_count": len(comments)},
            headers={"Cache-Control": "no-store"},
        )

    app.router.add_get("/v1/work/live", get_work_live)
    app.router.add_get("/v1/work/review/diff", get_work_review_diff)
    app.router.add_post("/v1/work/review/feedback", post_work_review_feedback)
    app.router.add_post("/v1/plans/{plan_id}/approve", post_plan_approve)
    app.router.add_post("/v1/plans/{plan_id}/steer", post_plan_steer)
    app.router.add_post("/v1/projects/{project_id}/plans/{plan_id}/steer", post_plan_steer)
    app.router.add_get("/v1/plans/{plan_id}/artifacts", get_plan_artifacts_route)
    app.router.add_put("/v1/plans/{plan_id}/artifacts", put_plan_artifacts_route)


__all__ = ["LIVE_WORK_RUNTIME_KEY", "register_work_live_route"]
