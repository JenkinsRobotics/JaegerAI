"""Owner-local aiohttp routes for Workstream C assignments and Worker promotion."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from aiohttp import web

from jaeger_orchestration.assignment_states import (
    assignment_to_api_summary,
    assignment_to_work_event,
    failure_reason_for,
    map_stored_status,
)
from jaeger_orchestration.worker_promotion import WorkerPromotionService

from .routes_helpers import emit_global, optional_json_body, owner_local_only

logger = logging.getLogger(__name__)


def _resolve_promotion_service(runtime: Any, assignments: Any) -> WorkerPromotionService:
    svc = getattr(runtime, "worker_promotion", None) if runtime is not None else None
    if isinstance(svc, WorkerPromotionService):
        return svc
    return WorkerPromotionService(assignments)


def _resume_spec_dict(subagent_resume: Any, assignment_id: str) -> dict[str, Any]:
    if subagent_resume is None or not hasattr(subagent_resume, "get_resume_spec"):
        return {}
    spec = subagent_resume.get_resume_spec(assignment_id)
    return spec.to_dict() if spec is not None and hasattr(spec, "to_dict") else {}


def register_assignment_routes(
    app: web.Application,
    *,
    runtime: Any = None,
    assignments: Any = None,
    subagent_resume: Any = None,
    global_bus: Any = None,
) -> None:
    """Register /v1/assignments and /v1/workers/promotion-proposals routes."""
    active_assignments = assignments or (getattr(runtime, "assignments", None) if runtime is not None else None)
    active_resume = subagent_resume or (getattr(runtime, "subagent_resume", None) if runtime is not None else None)
    if active_assignments is None:
        return

    def _emit_work(rec: Any) -> None:
        spec = _resume_spec_dict(active_resume, rec.assignment_id)
        ev_name, payload = assignment_to_work_event(rec, resume_spec=spec)
        emit_global(global_bus, ev_name, payload)

    async def list_assignments(request: web.Request) -> web.Response:
        agent_filter = (request.query.get("agent_id") or "").strip().lower()
        session_filter = (request.query.get("session_id") or "").strip()
        state_filter = (request.query.get("state") or "").strip().lower()
        project_filter = (request.query.get("project_id") or "").strip()
        try:
            limit = max(1, min(200, int(request.query.get("limit", "100"))))
        except ValueError:
            return web.json_response({"ok": False, "error": "limit must be an integer"}, status=400)

        def _load() -> list[dict[str, Any]]:
            records = active_assignments.list_assignments(limit=500)
            rows: list[dict[str, Any]] = []
            for rec in records:
                raw_status = str(getattr(rec, "status", "") or "").strip().lower()
                if raw_status in ("cancelled", "canceled") and state_filter not in ("cancelled", "canceled"):
                    continue
                spec = _resume_spec_dict(active_resume, rec.assignment_id)
                summary = assignment_to_api_summary(rec, resume_spec=spec)
                if agent_filter and str(summary["agent_id"]).lower() != agent_filter:
                    continue
                if session_filter and str(summary["session_id"]) != session_filter:
                    continue
                if state_filter and str(summary["state"]).lower() != state_filter and str(summary["status"]).lower() != state_filter:
                    continue
                if project_filter and str(summary["project_id"]) != project_filter:
                    continue
                rows.append(summary)
                if len(rows) >= limit:
                    break
            return rows

        rows = await asyncio.to_thread(_load)
        return web.json_response({"ok": True, "assignments": rows, "count": len(rows)})

    async def cancel_assignment(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Owner-local only."}, status=403)
        aid = request.match_info["assignment_id"]
        body = await optional_json_body(request)
        reason = str(body.get("reason") or "cancelled_by_owner").strip()

        def _cancel() -> dict[str, Any] | None:
            rec = active_assignments.get(aid)
            if rec is None:
                return None
            if hasattr(active_assignments, "cancel"):
                active_assignments.cancel(aid, reason=reason)
            else:
                active_assignments.record_execution_end(aid, verdict="cancelled", content="", error=reason)
            updated = active_assignments.get(aid)
            if updated is not None:
                _emit_work(updated)
                return assignment_to_api_summary(updated, resume_spec=_resume_spec_dict(active_resume, aid))
            return None

        summary = await asyncio.to_thread(_cancel)
        if summary is None:
            return web.json_response({"ok": False, "error": f"Unknown assignment: {aid}"}, status=404)
        return web.json_response({"ok": True, "assignment": summary})

    async def resume_assignment(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Owner-local only."}, status=403)
        aid = request.match_info["assignment_id"]
        body = await optional_json_body(request)
        note = str(body.get("note") or body.get("instruction") or "Resumed via /v1/assignments/{id}/resume").strip()

        def _resume() -> dict[str, Any] | None:
            rec = active_assignments.get(aid)
            if rec is None:
                return None
            if active_resume is not None and rec.status in ("paused", "needs_input", "completed", "failed"):
                res = active_resume.continue_assignment(aid, instruction=note, actor="owner")
                if not res.get("ok"):
                    logger.debug("continue_assignment fallback for %s: %s", aid, res.get("error"))
            elif rec.status == "running":
                # Post-restart recovery: re-touch assignment as recovering/active.
                active_assignments.start_execution(aid, agent_id=rec.assignee)
            elif rec.status == "queued":
                active_assignments.start_execution(aid, agent_id=rec.assignee)
            updated = active_assignments.get(aid)
            if updated is not None:
                _emit_work(updated)
                return assignment_to_api_summary(updated, resume_spec=_resume_spec_dict(active_resume, aid))
            return None

        summary = await asyncio.to_thread(_resume)
        if summary is None:
            return web.json_response({"ok": False, "error": f"Unknown assignment: {aid}"}, status=404)
        return web.json_response({"ok": True, "assignment": summary})

    async def assignment_history(request: web.Request) -> web.Response:
        aid = request.match_info["assignment_id"]

        def _load() -> dict[str, Any] | None:
            rec = active_assignments.get(aid)
            if rec is None:
                return None
            events = active_assignments.list_events(aid, limit=200) if hasattr(active_assignments, "list_events") else []
            ev_dict = rec.evidence if isinstance(rec.evidence, dict) else {}
            steps = list(ev_dict.get("steps_log") or [])
            tool_calls = list(ev_dict.get("tool_calls") or [])
            return {
                "assignment_id": rec.assignment_id,
                "agent_id": rec.assignee,
                "state": map_stored_status(rec.status, outcome=rec.outcome),
                "steps": steps,
                "tool_calls": tool_calls,
                "events": events,
                "output": rec.result,
                "failure_reason": failure_reason_for(rec),
            }

        hist = await asyncio.to_thread(_load)
        if hist is None:
            return web.json_response({"ok": False, "error": f"Unknown assignment: {aid}"}, status=404)
        return web.json_response({"ok": True, **hist})

    async def list_promotion_proposals(request: web.Request) -> web.Response:
        status_filter = (request.query.get("status") or "").strip().lower() or None
        svc = _resolve_promotion_service(runtime, active_assignments)
        proposals = await asyncio.to_thread(svc.list_proposals, status=status_filter)
        return web.json_response({"ok": True, "proposals": proposals, "count": len(proposals)})

    async def approve_promotion_proposal(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Owner-only action."}, status=403)
        pid = request.match_info["proposal_id"]
        body = await optional_json_body(request)
        svc = _resolve_promotion_service(runtime, active_assignments)
        try:
            res = await asyncio.to_thread(
                svc.approve_proposal,
                pid,
                actor="owner",
                owner_authenticated=True,
                name=str(body.get("name") or ""),
                role=str(body.get("role") or ""),
            )
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except PermissionError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=403)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(res)

    async def dismiss_promotion_proposal(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Owner-only action."}, status=403)
        pid = request.match_info["proposal_id"]
        body = await optional_json_body(request)
        svc = _resolve_promotion_service(runtime, active_assignments)
        try:
            res = await asyncio.to_thread(
                svc.dismiss_proposal,
                pid,
                actor="owner",
                owner_authenticated=True,
                reason=str(body.get("reason") or ""),
            )
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except PermissionError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=403)
        return web.json_response(res)

    async def manual_promote_assignment(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Owner-only action."}, status=403)
        aid = request.match_info["assignment_id"]
        body = await optional_json_body(request)
        name = str(body.get("name") or "").strip()
        role = str(body.get("role") or "").strip()
        if not name:
            return web.json_response({"ok": False, "error": "name is required"}, status=400)
        svc = _resolve_promotion_service(runtime, active_assignments)
        try:
            res = await asyncio.to_thread(
                svc.manual_promote,
                aid,
                name=name,
                role=role,
                actor="owner",
                owner_authenticated=True,
            )
        except KeyError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        except PermissionError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=403)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(res)

    app.router.add_get("/v1/assignments", list_assignments)
    app.router.add_post("/v1/assignments/{assignment_id}/cancel", cancel_assignment)
    app.router.add_post("/v1/assignments/{assignment_id}/resume", resume_assignment)
    app.router.add_get("/v1/assignments/{assignment_id}/history", assignment_history)
    app.router.add_post("/v1/assignments/{assignment_id}/promote", manual_promote_assignment)
    app.router.add_get("/v1/workers/promotion-proposals", list_promotion_proposals)
    app.router.add_post("/v1/workers/promotion-proposals/{proposal_id}/approve", approve_promotion_proposal)
    app.router.add_post("/v1/workers/promotion-proposals/{proposal_id}/dismiss", dismiss_promotion_proposal)
