"""Modular aiohttp route registrations for scheduled jobs, recurring job series, and event routines."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import asyncio
import math
import uuid
from typing import Any

from aiohttp import web

from .routine_controls import RoutineConflict, clock_name, routine_fields, routine_view
from .routes_helpers import optional_json_body, owner_local_only, strict_json_object
from .store import MAIN_CHAT_SESSION_ID


# health: allow JH007 -- pre-existing structure on master; split tracked separately
def register_jobs_routines_routes(app: web.Application, *, store: Any, workspace: str = "") -> None:
    """Register `/v1/sessions/{id}/jobs*`, `/job-series/*`, `/routine-incidents*`, `/routine-catch-up` and `/v1/autonomy/event-routines/*`."""

    async def list_scheduled_jobs_route(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Scheduled jobs are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if sid != getattr(store, "dispatch_id", MAIN_CHAT_SESSION_ID):
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        store.main_chat_session()
        if request.query.get("view") == "routines":
            rows = await asyncio.to_thread(store.list_routines, sid)
            keys = [str(row["series_id"] or row["job_id"]) for row in rows]
            health = await asyncio.to_thread(store.routine_health, sid, keys)
            return web.json_response({"ok": True, "workspace": workspace, "timezone": clock_name(),
                                      "jobs": [{**routine_view(row, workspace), "health": health.get(key)}
                                               for row, key in zip(rows, keys)]},
                                     headers={"Cache-Control": "no-store"})
        status_filter = (request.query.get("status") or "").strip() or None
        jobs = store.list_scheduled_jobs(sid, status=status_filter)
        return web.json_response({"ok": True, "jobs": jobs, "count": len(jobs)})

    def local_control(request: web.Request) -> bool:
        origin = request.headers.get("Origin")
        return (owner_local_only(request) and request.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"
                and (not origin or origin == f"{request.scheme}://{request.host}"))

    async def manage_routine(request: web.Request) -> web.Response:
        if not local_control(request):
            return web.json_response({"error": "Scheduled jobs are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if sid != getattr(store, "dispatch_id", MAIN_CHAT_SESSION_ID):
            return web.json_response({"error": "session not found"}, status=404)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        action = body.pop("action", None)
        if not isinstance(action, str):
            return web.json_response({"error": "A routine action is required."}, status=400)
        try:
            job = await asyncio.to_thread(store.manage_routine, sid, request.match_info["job_id"], action, body)
        except RoutineConflict as error:
            return web.json_response({"error": str(error)}, status=409)
        except (ValueError, OverflowError) as error:
            return web.json_response({"error": str(error)}, status=400)
        if action == "delete":
            return web.json_response({"ok": True, **job})
        return web.json_response({"ok": True, "job": routine_view(job, workspace)})

    async def create_routine(sid: str, body: dict[str, Any]) -> web.Response:
        if not workspace:
            return web.json_response({"error": "Choose the Gateway workspace before scheduling."}, status=409)
        try:
            fields = await asyncio.to_thread(routine_fields, body)
            if "prompt" not in fields or "due_at" not in fields:
                raise ValueError("A prompt and schedule are required.")
            store.main_chat_session()
            job = await asyncio.to_thread(
                store.create_scheduled_job, session_id=sid, prompt=fields["prompt"],
                due_at=fields["due_at"], recurrence=fields["recurrence"],
                metadata={"schedule_name": fields.get("name", ""), "scheduled_workspace": workspace,
                          "scheduled_timezone": clock_name()},
            )
        except (ValueError, OverflowError) as error:
            return web.json_response({"error": str(error)}, status=400)
        return web.json_response({"ok": True, "job": routine_view(job, workspace)}, status=201)

    async def create_scheduled_job(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Scheduled jobs are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if sid != getattr(store, "dispatch_id", MAIN_CHAT_SESSION_ID):
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        if request.query.get("view") == "routines":
            if not local_control(request):
                return web.json_response({"error": "Scheduled jobs are owner-local only."}, status=403)
            return await create_routine(sid, body)
        prompt = body.get("prompt")
        if not isinstance(prompt, str):
            return web.json_response({"ok": False, "error": "prompt must be a string"}, status=400)
        prompt = prompt.strip()
        if not prompt or len(prompt) > 16000:
            return web.json_response({"ok": False, "error": "prompt must be 1-16000 characters"}, status=400)
        recurrence = None
        if "interval_s" in body and "cron_expr" in body:
            return web.json_response({"ok": False, "error": "cannot specify both interval_s and cron_expr"}, status=400)
        if "cron_expr" in body:
            cron_raw = body["cron_expr"]
            if not isinstance(cron_raw, str) or not cron_raw.strip():
                return web.json_response({"ok": False, "error": "cron_expr must be a nonempty 5-field cron string"}, status=400)
            recurrence = {"cron_expr": cron_raw.strip(), "series_id": f"series_{uuid.uuid4().hex}"}
        elif "interval_s" in body:
            interval_raw = body["interval_s"]
            if not isinstance(interval_raw, (int, float)) or isinstance(interval_raw, bool):
                return web.json_response({"ok": False, "error": "interval_s must be a finite number of seconds"}, status=400)
            try:
                interval_s = float(interval_raw)
            except (ValueError, OverflowError):
                return web.json_response({"ok": False, "error": "interval_s must be a finite number of seconds"}, status=400)
            if not math.isfinite(interval_s) or not 1.0 <= interval_s <= 31536000.0:
                return web.json_response({"ok": False, "error": "interval_s must be within 1 to 31536000 seconds"}, status=400)
            recurrence = {"interval_s": interval_s, "series_id": f"series_{uuid.uuid4().hex}"}
        due_at: float | None = None
        if "due_at" in body and body["due_at"] is not None:
            due_at_raw = body["due_at"]
            if not isinstance(due_at_raw, (int, float)) or isinstance(due_at_raw, bool):
                return web.json_response({"ok": False, "error": "finite numeric due_at is required"}, status=400)
            try:
                due_at = float(due_at_raw)
            except (ValueError, OverflowError):
                return web.json_response({"ok": False, "error": "finite numeric due_at is required"}, status=400)
            if not math.isfinite(due_at):
                return web.json_response({"ok": False, "error": "finite numeric due_at is required"}, status=400)
        elif recurrence is None or "cron_expr" not in recurrence:
            return web.json_response({"ok": False, "error": "finite numeric due_at is required"}, status=400)
        depends_on = None
        if "depends_on" in body:
            depends_raw = body["depends_on"]
            if (
                not isinstance(depends_raw, list)
                or not 1 <= len(depends_raw) <= 16
                or any(not isinstance(pid, str) or not pid.strip() or len(pid) > 128 for pid in depends_raw)
            ):
                return web.json_response(
                    {"ok": False, "error": "depends_on must be a list of 1-16 nonempty strings of at most 128 characters"},
                    status=400,
                )
            if recurrence is not None:
                return web.json_response({"ok": False, "error": "depends_on cannot be combined with recurrence"}, status=400)
            depends_on = [pid.strip() for pid in depends_raw]
        try:
            store.main_chat_session()
            job = store.create_scheduled_job(
                session_id=sid, prompt=prompt, due_at=due_at, recurrence=recurrence, depends_on=depends_on,
                metadata={field: body[field] for field in ("completion", "missed_runs") if field in body},
            )
        except ValueError:
            return web.json_response({"ok": False, "error": "invalid scheduled job"}, status=400)
        return web.json_response({"ok": True, "job": job}, status=201)

    async def get_scheduled_job(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Scheduled jobs are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if sid != getattr(store, "dispatch_id", MAIN_CHAT_SESSION_ID) or store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        job = store.get_scheduled_job(request.match_info["job_id"])
        if job is None or job.get("session_id") != sid:
            return web.json_response({"ok": False, "error": "job not found"}, status=404)
        return web.json_response({"ok": True, "job": job, "dependencies": store.get_job_dependencies(job["job_id"], sid)})

    async def write_event_routine(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Event routines are owner-local only."}, status=403)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        routine_id = request.match_info["routine_id"]
        try:
            if request.method == "PUT":
                if body.keys() - {"prompt", "enabled", "completion"}:
                    raise ValueError("Unknown routine field")
                await asyncio.to_thread(
                    store.save_event_routine, routine_id, prompt=body.get("prompt", ""),
                    enabled=body.get("enabled"), completion=body.get("completion"),
                )
                return web.json_response({"ok": True, "routine_id": routine_id, "enabled": body["enabled"]})
            if body.keys() != {"event_id"}:
                raise ValueError("Only an event ID may be supplied")
            job, replay = await asyncio.to_thread(store.admit_routine_event, routine_id, body["event_id"])
            return web.json_response({"ok": True, "job_id": job["job_id"], "duplicate": replay}, status=200 if replay else 201)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def cancel_scheduled_job(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Scheduled jobs are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if sid != getattr(store, "dispatch_id", MAIN_CHAT_SESSION_ID) or store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        outcome = store.cancel_pending_job(request.match_info["job_id"], sid)
        if outcome.get("error") == "not_found":
            return web.json_response({"ok": False, "error": "job not found"}, status=404)
        if outcome.get("error") == "cannot_cancel":
            return web.json_response({"ok": False, "error": "job cannot be cancelled"}, status=409)
        return web.json_response({"ok": True, "job": outcome})

    async def get_job_series(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Scheduled jobs are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if sid != getattr(store, "dispatch_id", MAIN_CHAT_SESSION_ID) or store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        series_id = request.match_info["series_id"]
        fires = store.list_series_jobs(series_id)
        if not fires or any(f.get("session_id") != sid for f in fires):
            return web.json_response({"ok": False, "error": "series not found"}, status=404)
        return web.json_response({"ok": True, "series_id": series_id, "control": store.get_series_status(series_id, sid), "jobs": fires})

    async def update_job_series(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"ok": False, "error": "Scheduled jobs are owner-local only."}, status=403)
        sid = request.match_info["session_id"]
        if sid != getattr(store, "dispatch_id", MAIN_CHAT_SESSION_ID) or store.get_session(sid) is None:
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        series_id = request.match_info["series_id"]
        body = await strict_json_object(request)
        if isinstance(body, web.Response):
            return body
        status = body.get("status")
        if status not in ("active", "paused", "cancelled"):
            return web.json_response({"ok": False, "error": "status must be active, paused, or cancelled"}, status=400)
        fires = store.list_series_jobs(series_id)
        if not fires or any(f.get("session_id") != sid for f in fires):
            return web.json_response({"ok": False, "error": "series not found"}, status=404)
        current = store.get_series_status(series_id, sid)
        if current is not None and current.get("status") == "cancelled":
            return web.json_response({"ok": False, "error": "cancelled series cannot be reactivated"}, status=409)
        try:
            control = store.set_series_status(series_id, sid, status)
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=404)
        return web.json_response({"ok": True, "series_id": series_id, "control": control})

    def owner_main_session(request: web.Request, *, control: bool = False) -> web.Response | None:
        allowed = local_control(request) if control else owner_local_only(request)
        if not allowed:
            return web.json_response({"ok": False, "error": "Routine history is owner-local only."}, status=403)
        if request.match_info["session_id"] != getattr(store, "dispatch_id", MAIN_CHAT_SESSION_ID):
            return web.json_response({"ok": False, "error": "session not found"}, status=404)
        return None

    def bounded_limit(request: web.Request, default: int) -> int | None:
        try:
            value = int(request.query.get("limit", str(default)))
        except ValueError:
            logger.debug("handled exception in routes_jobs_routines", exc_info=True)
            return None
        return value if 1 <= value <= 500 else None

    async def routine_runs_route(request: web.Request) -> web.Response:
        """H10: run history, missed-run gaps, incidents and health for one routine."""
        if (denied := owner_main_session(request)) is not None:
            return denied
        limit = bounded_limit(request, 50)
        if limit is None:
            return web.json_response({"ok": False, "error": "limit must be 1 to 500"}, status=400)
        history = await asyncio.to_thread(
            store.routine_runs, request.match_info["session_id"], request.match_info["job_id"], limit=limit,
        )
        if history is None:
            return web.json_response({"ok": False, "error": "job not found"}, status=404)
        return web.json_response({"ok": True, **history}, headers={"Cache-Control": "no-store"})

    async def list_routine_incidents_route(request: web.Request) -> web.Response:
        if (denied := owner_main_session(request)) is not None:
            return denied
        limit = bounded_limit(request, 100)
        if limit is None:
            return web.json_response({"ok": False, "error": "limit must be 1 to 500"}, status=400)
        try:
            incidents = await asyncio.to_thread(
                store.list_routine_incidents, request.match_info["session_id"],
                state=request.query.get("state", "open"), limit=limit,
            )
        except ValueError as error:
            return web.json_response({"ok": False, "error": str(error)}, status=400)
        return web.json_response({"ok": True, "incidents": incidents, "count": len(incidents)},
                                 headers={"Cache-Control": "no-store"})

    async def close_routine_incident_route(request: web.Request) -> web.Response:
        if (denied := owner_main_session(request, control=True)) is not None:
            return denied
        body = await optional_json_body(request)
        note = body.get("note", "") if isinstance(body, dict) else ""
        if not isinstance(note, str):
            return web.json_response({"ok": False, "error": "note must be text"}, status=400)
        incident = await asyncio.to_thread(
            store.close_routine_incident, request.match_info["session_id"], request.match_info["incident_id"], note=note,
        )
        if incident is None:
            return web.json_response({"ok": False, "error": "incident not found"}, status=404)
        return web.json_response({"ok": True, "incident": incident})

    async def routine_catch_up_status_route(request: web.Request) -> web.Response:
        if (denied := owner_main_session(request)) is not None:
            return denied
        status = await asyncio.to_thread(store.routine_catch_up_status, request.match_info["session_id"])
        return web.json_response({"ok": True, **status}, headers={"Cache-Control": "no-store"})

    async def routine_catch_up_run_route(request: web.Request) -> web.Response:
        """Plan catch-up now instead of waiting for the next scheduler scan. Never fires a run itself."""
        if (denied := owner_main_session(request, control=True)) is not None:
            return denied
        planned = await asyncio.to_thread(store.plan_routine_catch_up, session_id=request.match_info["session_id"])
        return web.json_response({"ok": True, "planned": planned, "count": len(planned)})

    app.router.add_get("/v1/sessions/{session_id}/jobs", list_scheduled_jobs_route)
    app.router.add_post("/v1/sessions/{session_id}/jobs", create_scheduled_job)
    app.router.add_put("/v1/autonomy/event-routines/{routine_id}", write_event_routine)
    app.router.add_post("/v1/autonomy/event-routines/{routine_id}/events", write_event_routine)
    app.router.add_get("/v1/sessions/{session_id}/jobs/{job_id}", get_scheduled_job)
    app.router.add_post("/v1/sessions/{session_id}/jobs/{job_id}/manage", manage_routine)
    app.router.add_post("/v1/sessions/{session_id}/jobs/{job_id}/cancel", cancel_scheduled_job)
    app.router.add_get("/v1/sessions/{session_id}/job-series/{series_id}", get_job_series)
    app.router.add_patch("/v1/sessions/{session_id}/job-series/{series_id}", update_job_series)
    app.router.add_get("/v1/sessions/{session_id}/jobs/{job_id}/runs", routine_runs_route)
    app.router.add_get("/v1/sessions/{session_id}/routine-incidents", list_routine_incidents_route)
    app.router.add_post("/v1/sessions/{session_id}/routine-incidents/{incident_id}/close", close_routine_incident_route)
    app.router.add_get("/v1/sessions/{session_id}/routine-catch-up", routine_catch_up_status_route)
    app.router.add_post("/v1/sessions/{session_id}/routine-catch-up", routine_catch_up_run_route)


__all__ = ["register_jobs_routines_routes"]
