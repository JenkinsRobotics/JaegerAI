"""Owner-local aiohttp routes for SubagentResumeController (P1-1 / M1).

Exposes inspection and owner-local lifecycle controls over durable subagent resume:
- Listing assignments with ResumeSpec metadata, filters, and summary counts
- Single assignment inspection with optional effective brief and event log
- Recording output-schema contract, worktree retention, and auto-resume spec
- Persisting incremental progress checkpoints
- Recording resumable stops/pauses while preserving worktree retention
- Durable continuation (action='continue') with optional worker dispatch
- Output-contract validation and settlement (auto-retrying on mismatch)
- Post-restart reconciliation and bounded auto-resume trigger
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from typing import Any

from aiohttp import web

from jaeger_orchestration.subagent_resume import SubagentResumeController

from .routes_helpers import emit_global, optional_json_body, owner_local_only

SUBAGENT_RESUME_KEY: web.AppKey[SubagentResumeController] = web.AppKey(
    "subagent_resume", SubagentResumeController
)

_CONTINUABLE_STATES = frozenset({"paused", "needs_input", "completed", "failed"})


logger = logging.getLogger(__name__)


def _parse_bool_query(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes"}


def _register_subagent_read_routes(
    app: web.Application,
    *,
    controller: SubagentResumeController,
    owner_local_only: Callable[[web.Request], bool],
) -> None:
    async def list_subagent_resumes(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Subagent resume is owner-local only."}, status=403)
        status_filter = (request.query.get("status") or "").strip() or None
        resumable_only = _parse_bool_query(request.query.get("resumable_only"))
        with_schema = _parse_bool_query(request.query.get("with_schema"))
        with_worktree = _parse_bool_query(request.query.get("with_worktree"))
        raw_limit = request.query.get("limit", "50")
        try:
            limit = max(1, min(200, int(raw_limit)))
        except ValueError:
            return web.json_response({"ok": False, "error": "limit must be an integer."}, status=400)

        def _load() -> tuple[dict[str, Any], list[dict[str, Any]], int]:
            records = controller.runtime.list_assignments(limit=200)
            by_status: dict[str, int] = {}
            resumable_count = 0
            schema_count = 0
            worktree_count = 0
            auto_resume_count = 0
            items: list[dict[str, Any]] = []
            for rec in records:
                spec = controller.get_resume_spec(rec.assignment_id)
                spec_dict = spec.to_dict() if spec is not None else {}
                continuable = rec.status in _CONTINUABLE_STATES
                has_schema = spec is not None and spec.output_schema is not None
                has_worktree = spec is not None and bool(
                    spec.keeps_worktree or spec.worktree_path or spec.worktree_lease_id
                )
                by_status[rec.status] = by_status.get(rec.status, 0) + 1
                if continuable:
                    resumable_count += 1
                if has_schema:
                    schema_count += 1
                if has_worktree:
                    worktree_count += 1
                if spec is not None and spec.auto_resume_enabled:
                    auto_resume_count += 1
                if status_filter is not None and rec.status != status_filter:
                    continue
                if resumable_only and not continuable:
                    continue
                if with_schema and not has_schema:
                    continue
                if with_worktree and not has_worktree:
                    continue
                items.append(
                    {
                        "assignment": rec.to_dict(),
                        "resume_spec": spec_dict,
                        "continuable": continuable,
                    }
                )
            counts = {
                "by_status": by_status,
                "resumable": resumable_count,
                "with_schema": schema_count,
                "with_worktree": worktree_count,
                "auto_resume_enabled": auto_resume_count,
            }
            return counts, items[:limit], len(records)

        counts, items, total = await asyncio.to_thread(_load)
        return web.json_response({"ok": True, "total": total, "counts": counts, "items": items})

    async def get_subagent_resume(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Subagent resume is owner-local only."}, status=403)
        assignment_id = request.match_info["assignment_id"]
        include_brief = _parse_bool_query(request.query.get("include_brief"))
        include_events = _parse_bool_query(request.query.get("include_events"))

        def _load() -> dict[str, Any] | None:
            rec = controller.runtime.get(assignment_id)
            if rec is None:
                return None
            spec = controller.get_resume_spec(assignment_id)
            payload: dict[str, Any] = {
                "ok": True,
                "assignment": rec.to_dict(),
                "resume_spec": spec.to_dict() if spec is not None else {},
                "continuable": rec.status in _CONTINUABLE_STATES,
            }
            if include_brief:
                payload["brief"] = controller.build_effective_brief(assignment_id)
            if include_events:
                payload["events"] = controller.runtime.list_events(assignment_id, limit=25)
            return payload

        payload = await asyncio.to_thread(_load)
        if payload is None:
            return web.json_response(
                {"ok": False, "code": "assignment_not_found", "error": f"Unknown assignment: {assignment_id}"},
                status=404,
            )
        return web.json_response(payload)

    app.router.add_get("/v1/system/subagents/resume", list_subagent_resumes)
    app.router.add_get("/v1/system/subagents/resume/{assignment_id}", get_subagent_resume)


def register_subagent_resume_routes(
    app: web.Application,
    *,
    controller: SubagentResumeController,
    global_bus: Any = None,
    on_continue: Callable[[str], Any] | None = None,
) -> None:
    """Register owner-local /v1/system/subagents/resume* routes."""
    app[SUBAGENT_RESUME_KEY] = controller

    _register_subagent_read_routes(app, controller=controller, owner_local_only=owner_local_only)

    async def post_subagent_resume_spec(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Subagent resume spec is owner-local only."}, status=403)
        assignment_id = request.match_info["assignment_id"]
        body = await optional_json_body(request)
        output_schema = body.get("output_schema")
        if output_schema is not None and not isinstance(output_schema, Mapping):
            return web.json_response(
                {"ok": False, "code": "invalid_schema", "error": "output_schema must be a JSON object or null."},
                status=400,
            )
        try:
            max_schema_retries = max(0, int(body.get("max_schema_retries", 2)))
            max_auto_resumes = max(0, int(body.get("max_auto_resumes", 1)))
        except (TypeError, ValueError):
            return web.json_response(
                {"ok": False, "error": "max_schema_retries and max_auto_resumes must be integers."},
                status=400,
            )
        try:
            spec = await asyncio.to_thread(
                controller.record_start,
                assignment_id,
                output_schema=output_schema,
                max_schema_retries=max_schema_retries,
                keeps_worktree=bool(body.get("keeps_worktree", False)),
                worktree_path=str(body.get("worktree_path") or ""),
                worktree_lease_id=str(body.get("worktree_lease_id") or ""),
                auto_resume_enabled=bool(body.get("auto_resume_enabled", True)),
                max_auto_resumes=max_auto_resumes,
            )
        except KeyError as exc:
            return web.json_response({"ok": False, "code": "assignment_not_found", "error": str(exc)}, status=404)
        except (TypeError, ValueError) as exc:
            return web.json_response({"ok": False, "code": "invalid_spec", "error": str(exc)}, status=400)
        payload = {"ok": True, "assignment_id": assignment_id, "resume_spec": spec.to_dict()}
        emit_global(global_bus, "system.subagent_resume_spec", payload)
        return web.json_response(payload)

    async def post_subagent_checkpoint(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Subagent checkpoint is owner-local only."}, status=403)
        assignment_id = request.match_info["assignment_id"]
        body = await optional_json_body(request)
        if "step" not in body:
            return web.json_response({"ok": False, "error": "step is required."}, status=400)
        try:
            step = int(body["step"])
            if step < 0:
                raise ValueError("step must be non-negative")
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "error": "step must be a non-negative integer."}, status=400)
        raw_artifacts = body.get("artifacts")
        if raw_artifacts is None:
            artifacts: list[str] = []
        elif isinstance(raw_artifacts, list):
            artifacts = [str(x) for x in raw_artifacts]
        else:
            return web.json_response({"ok": False, "error": "artifacts must be a list of strings."}, status=400)
        evidence = body.get("evidence")
        if evidence is not None and not isinstance(evidence, Mapping):
            return web.json_response({"ok": False, "error": "evidence must be an object."}, status=400)
        try:
            spec = await asyncio.to_thread(
                controller.checkpoint,
                assignment_id,
                step=step,
                summary=str(body.get("summary") or ""),
                artifacts=artifacts,
                evidence=evidence,
            )
        except KeyError as exc:
            return web.json_response({"ok": False, "code": "assignment_not_found", "error": str(exc)}, status=404)
        payload = {"ok": True, "assignment_id": assignment_id, "resume_spec": spec.to_dict()}
        emit_global(global_bus, "system.subagent_checkpoint", payload)
        return web.json_response(payload)

    async def post_subagent_stop(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Subagent stop is owner-local only."}, status=403)
        assignment_id = request.match_info["assignment_id"]
        body = await optional_json_body(request)
        reason = str(body.get("reason") or "paused").strip() or "paused"
        keeps_worktree = body.get("keeps_worktree")
        if keeps_worktree is not None:
            keeps_worktree = bool(keeps_worktree)
        pause = bool(body.get("pause", True))
        result = await asyncio.to_thread(
            controller.record_stop,
            assignment_id,
            reason=reason,
            keeps_worktree=keeps_worktree,
            pause=pause,
        )
        if not result.get("ok"):
            return web.json_response(
                {"ok": False, "code": "assignment_not_found", "error": str(result.get("error") or "Not found")},
                status=404,
            )
        emit_global(global_bus, "system.subagent_stopped", result)
        return web.json_response(result)

    async def post_subagent_continue(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Subagent continue is owner-local only."}, status=403)
        assignment_id = request.match_info["assignment_id"]
        body = await optional_json_body(request)
        instruction = str(body.get("instruction") or "")
        reset_schema_retries = bool(body.get("reset_schema_retries", False))
        requester = str(body.get("requester") or "owner").strip() or "owner"
        should_dispatch = bool(body.get("dispatch", True))
        result = await asyncio.to_thread(
            controller.continue_subagent,
            assignment_id,
            instruction=instruction,
            reset_schema_retries=reset_schema_retries,
            requester=requester,
        )
        if not result.get("ok"):
            err = str(result.get("error") or "Cannot continue assignment.")
            status = 404 if "not found" in err.lower() else 409
            return web.json_response(result, status=status)
        if should_dispatch and on_continue is not None:
            try:
                await asyncio.to_thread(on_continue, assignment_id)
                result["dispatched"] = True
            except Exception as exc:
                logger.exception("Failed to dispatch continued subagent %s", assignment_id)
                result["dispatched"] = False
                result["dispatch_error"] = str(exc)[:240]
        emit_global(global_bus, "system.subagent_continued", result)
        return web.json_response(result)

    async def post_subagent_validate(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Subagent validation is owner-local only."}, status=403)
        assignment_id = request.match_info["assignment_id"]
        body = await optional_json_body(request)
        result_text = str(body.get("result_text") or "")
        verdict = str(body.get("verdict") or "complete").strip() or "complete"
        evidence = body.get("evidence")
        if evidence is not None and not isinstance(evidence, Mapping):
            return web.json_response({"ok": False, "error": "evidence must be an object."}, status=400)
        result = await asyncio.to_thread(
            controller.validate_and_settle,
            assignment_id,
            result_text=result_text,
            evidence=evidence,
            verdict=verdict,
        )
        if not result.get("ok") and "not found" in str(result.get("error") or "").lower():
            return web.json_response(
                {"ok": False, "code": "assignment_not_found", "error": str(result.get("error"))},
                status=404,
            )
        emit_global(global_bus, "system.subagent_validated", {"assignment_id": assignment_id, **result})
        status = 200 if (result.get("ok") or result.get("retrying")) else 422
        return web.json_response(result, status=status)

    async def post_subagent_auto_resume(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Subagent auto-resume is owner-local only."}, status=403)
        body = await optional_json_body(request)
        should_dispatch = bool(body.get("dispatch", False))
        dispatch_fn = (
            (lambda rec, _spec, _brief: on_continue(rec.assignment_id))
            if (should_dispatch and on_continue is not None)
            else None
        )
        report = await asyncio.to_thread(controller.run_post_restart_auto_resume, dispatch=dispatch_fn)
        payload = {"ok": True, **report}
        emit_global(global_bus, "system.subagent_auto_resume", payload)
        return web.json_response(payload)

    app.router.add_post("/v1/system/subagents/resume/auto-resume", post_subagent_auto_resume)
    app.router.add_post("/v1/system/subagents/resume/{assignment_id}/spec", post_subagent_resume_spec)
    app.router.add_post("/v1/system/subagents/resume/{assignment_id}/checkpoint", post_subagent_checkpoint)
    app.router.add_post("/v1/system/subagents/resume/{assignment_id}/stop", post_subagent_stop)
    app.router.add_post("/v1/system/subagents/resume/{assignment_id}/continue", post_subagent_continue)
    app.router.add_post("/v1/system/subagents/resume/{assignment_id}/validate", post_subagent_validate)


__all__ = ["SUBAGENT_RESUME_KEY", "register_subagent_resume_routes"]
