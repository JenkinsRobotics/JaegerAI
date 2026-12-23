"""Hermes-compatible /api/cron/* endpoints backed by Jaeger's GatewayStore scheduled jobs."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from aiohttp import web

_log = logging.getLogger(__name__)

from .phone_api_state import PhoneBridgeState, json_error, no_store_json, read_json_object


def _iso_or_none(val: Any) -> str | None:
    if val is None or val == "":
        return None
    if isinstance(val, str):
        return val
    try:
        return datetime.fromtimestamp(float(val), tz=timezone.utc).isoformat()
    except (TypeError, ValueError, OSError) as exc:
        _log.debug("Ignoring invalid cron timestamp %r: %s", val, exc)
        return None


def _hermes_schedule(raw: Any, display: str) -> dict[str, Any]:
    if isinstance(raw, dict):
        out = dict(raw)
        out.setdefault("kind", "cron")
        out.setdefault("display", display or str(out.get("expr") or out.get("value") or "one-shot"))
        return out
    expr = str(raw or "").strip()
    if expr and len(expr.split()) == 5:
        return {"kind": "cron", "expr": expr, "display": display or expr}
    if expr:
        return {"kind": "interval", "expr": expr, "display": display or expr}
    return {"kind": "once", "expr": "", "display": display or "one-shot"}


def _format_job(row: dict[str, Any], meta_override: dict[str, Any] | None = None) -> dict[str, Any]:
    meta = dict(row.get("metadata") or {})
    if meta_override:
        meta.update(meta_override)
    status = str(row.get("status") or meta.get("status") or "pending").lower()
    paused = bool(meta.get("paused", False)) or status == "paused"
    enabled = not paused and status not in {"cancelled", "canceled", "deleted"}
    if paused:
        state = "paused"
    elif status in {"completed", "done"}:
        state = "completed"
    elif status in {"failed", "error"}:
        state = "error"
    else:
        state = "scheduled"
    raw_sched = meta.get("schedule") if meta.get("schedule") is not None else row.get("schedule")
    sched_display = str(meta.get("schedule_display") or (raw_sched.get("display") if isinstance(raw_sched, dict) else raw_sched) or "one-shot")
    prof = str(meta.get("profile") or "default")
    sid = str(row.get("session_id") or "sess_jaeger_chat")
    raw_skills = meta.get("skills") if isinstance(meta.get("skills"), list) else []
    skills = [str(s) for s in raw_skills if s]
    return {
        "id": str(row.get("job_id") or row.get("id") or ""),
        "name": str(meta.get("name") or row.get("name") or row.get("prompt", "")[:48] or "Scheduled job"),
        "prompt": str(row.get("prompt") or ""),
        "schedule": _hermes_schedule(raw_sched, sched_display),
        "schedule_display": sched_display,
        "repeat": {"times": None, "completed": int(meta.get("completed_runs") or 0)},
        "enabled": enabled,
        "paused": paused,
        "state": state,
        "status": status,
        "deliver": str(meta.get("deliver") or "local"),
        "profile": prof,
        "is_default_profile": prof == "default",
        "session_id": sid,
        "origin": {"platform": "local", "chat_id": sid},
        "skills": skills,
        "skill": skills[0] if skills else None,
        "script": meta.get("script"),
        "no_agent": bool(meta.get("no_agent", False)),
        "attach_to_session": bool(meta.get("attach_to_session", True)),
        "wrap_response": bool(meta.get("wrap_response", False)),
        "enabled_toolsets": list(meta.get("enabled_toolsets") or []),
        "failure_streak": int(meta.get("failure_streak") or 0),
        "last_error": meta.get("last_error"),
        "last_status": str(row.get("status")) if row.get("status") is not None else None,
        "next_run_at": _iso_or_none(row.get("due_at")),
        "created_at": _iso_or_none(row.get("created_at")),
        "updated_at": _iso_or_none(row.get("updated_at")),
        "last_run_at": _iso_or_none(row.get("completed_at") or row.get("started_at")),
        "latest_execution": None,
        "live_execution": None,
        "model": meta.get("model"),
        "provider": meta.get("provider"),
        "base_url": None,
        "workdir": None,
        "timezone": str(meta.get("timezone") or "America/Los_Angeles"),
    }


def register_phone_cron_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
    state: PhoneBridgeState,
    store: Any = None,
) -> None:
    """Register Hermes-compatible /api/cron/* routes backed by Jaeger's scheduled jobs."""

    def _has_store_jobs() -> bool:
        return store is not None and hasattr(store, "list_scheduled_jobs") and hasattr(store, "create_scheduled_job")

    def _default_session_id() -> str:
        if store is not None and hasattr(store, "main_chat_session"):
            row = store.main_chat_session()
            if isinstance(row, dict) and row.get("session_id"):
                return str(row["session_id"])
        return "sess_jaeger_chat"

    def _list_all(profile_filter: str) -> list[dict[str, Any]]:
        overrides = state.get_section("cron_meta")
        jobs: list[dict[str, Any]] = []
        if _has_store_jobs():
            rows = store.list_scheduled_jobs()
            for row in rows:
                jid = str(row.get("job_id") or row.get("id") or "")
                if overrides.get(jid, {}).get("deleted"):
                    continue
                if str(row.get("status") or "").lower() in {"cancelled", "canceled"} and overrides.get(jid, {}).get("deleted"):
                    continue
                formatted = _format_job(row, overrides.get(jid))
                if profile_filter and profile_filter.lower() != "all" and formatted["profile"] != profile_filter:
                    continue
                jobs.append(formatted)
        else:
            stored = state.get_section("cron_jobs")
            for jid, item in stored.items():
                if not isinstance(item, dict):
                    continue
                formatted = _format_job(item)
                if profile_filter and profile_filter.lower() != "all" and formatted["profile"] != profile_filter:
                    continue
                jobs.append(formatted)
        return jobs

    def _find_job(job_id: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        overrides = state.get_section("cron_meta")
        if overrides.get(job_id, {}).get("deleted"):
            return None, None
        if _has_store_jobs():
            row = store.get_scheduled_job(job_id)
            if not isinstance(row, dict):
                return None, None
            return row, _format_job(row, overrides.get(job_id))
        stored = state.get_section("cron_jobs")
        row = stored.get(job_id)
        if not isinstance(row, dict):
            return None, None
        return row, _format_job(row)

    async def list_cron_jobs(request: web.Request) -> web.Response:
        await require_auth(request)
        profile = str(request.query.get("profile") or "all").strip()
        jobs = await asyncio.to_thread(_list_all, profile)
        _log.warning("[phone-http] GET /api/cron/jobs profile=%s -> %d", profile, len(jobs))
        return no_store_json(jobs)

    async def get_cron_job(request: web.Request) -> web.Response:
        await require_auth(request)
        job_id = request.match_info["job_id"]
        _row, formatted = await asyncio.to_thread(_find_job, job_id)
        if formatted is None:
            return json_error(404, f"Cron job '{job_id}' not found.")
        return no_store_json(formatted)

    async def get_cron_job_runs(request: web.Request) -> web.Response:
        await require_auth(request)
        job_id = request.match_info["job_id"]
        row, formatted = await asyncio.to_thread(_find_job, job_id)
        if formatted is None or row is None:
            return json_error(404, f"Cron job '{job_id}' not found.")
        runs: list[dict[str, Any]] = []
        if store is not None and hasattr(store, "routine_runs"):
            sid = str(row.get("session_id") or _default_session_id())
            res = await asyncio.to_thread(store.routine_runs, sid, job_id, limit=50)
            if isinstance(res, dict) and isinstance(res.get("runs"), list):
                runs = res["runs"]
        return no_store_json({"job_id": job_id, "runs": runs})

    async def create_cron_job(request: web.Request) -> web.Response:
        await require_auth(request)
        body = await read_json_object(request)
        prompt = str(body.get("prompt") or "").strip()
        if not prompt:
            return json_error(400, "prompt is required")
        name = str(body.get("name") or prompt[:48]).strip()
        schedule = str(body.get("schedule") or "").strip()
        deliver = str(body.get("deliver") or "local").strip() or "local"
        profile = str(body.get("profile") or request.query.get("profile") or "default").strip() or "default"
        paused = bool(body.get("paused", False))
        due_at = body.get("due_at")
        if due_at is None:
            due_at = time.time() + 3600.0
        else:
            try:
                due_at = float(due_at)
            except (TypeError, ValueError):
                return json_error(400, "due_at must be a Unix timestamp")
        meta = {
            "name": name,
            "schedule": schedule,
            "schedule_display": schedule or "one-shot",
            "deliver": deliver,
            "profile": profile,
            "paused": paused,
            "source": "phone_bridge",
        }
        if _has_store_jobs():
            sid = str(body.get("session_id") or await asyncio.to_thread(_default_session_id))
            created = await asyncio.to_thread(
                store.create_scheduled_job,
                session_id=sid,
                prompt=prompt,
                due_at=due_at,
                metadata=meta,
            )
            jid = str(created.get("job_id") or created.get("id") or "")
            state.update_section("cron_meta", lambda sec: {**sec, jid: meta})
            return no_store_json({"ok": True, "job": _format_job(created, meta)}, status=201)
        jid = f"job_{uuid.uuid4().hex[:12]}"
        now = time.time()
        record = {
            "job_id": jid,
            "session_id": "sess_jaeger_chat",
            "prompt": prompt,
            "due_at": due_at,
            "status": "paused" if paused else "pending",
            "created_at": now,
            "updated_at": now,
            "metadata": meta,
        }
        state.update_section("cron_jobs", lambda sec: {**sec, jid: record})
        return no_store_json({"ok": True, "job": _format_job(record)}, status=201)

    async def update_cron_job(request: web.Request) -> web.Response:
        await require_auth(request)
        job_id = request.match_info["job_id"]
        body = await read_json_object(request)
        row, formatted = await asyncio.to_thread(_find_job, job_id)
        if formatted is None or row is None:
            return json_error(404, f"Cron job '{job_id}' not found.")
        changes: dict[str, Any] = {}
        for k in ("name", "schedule", "deliver", "profile"):
            if k in body and body[k] is not None:
                changes[k] = str(body[k]).strip()
        if "enabled" in body:
            changes["paused"] = not bool(body["enabled"])
        if "paused" in body:
            changes["paused"] = bool(body["paused"])
        if "schedule" in changes:
            changes["schedule_display"] = changes["schedule"] or "one-shot"
        if _has_store_jobs():
            if "prompt" in body and isinstance(body["prompt"], str) and body["prompt"].strip():
                sid = str(row.get("session_id") or _default_session_id())
                if hasattr(store, "manage_routine"):
                    await asyncio.to_thread(store.manage_routine, sid, job_id, "edit", {"prompt": body["prompt"].strip()})
            state.update_section("cron_meta", lambda sec: {**sec, job_id: {**sec.get(job_id, {}), **changes}})
            _r2, updated = await asyncio.to_thread(_find_job, job_id)
            return no_store_json({"ok": True, "job": updated})
        def _upd(sec: dict[str, Any]) -> dict[str, Any]:
            rec = dict(sec.get(job_id) or {})
            if "prompt" in body and isinstance(body["prompt"], str) and body["prompt"].strip():
                rec["prompt"] = body["prompt"].strip()
            rec["metadata"] = {**(rec.get("metadata") or {}), **changes}
            rec["updated_at"] = time.time()
            sec[job_id] = rec
            return sec
        state.update_section("cron_jobs", _upd)
        _r2, updated = await asyncio.to_thread(_find_job, job_id)
        return no_store_json({"ok": True, "job": updated})

    async def set_paused(request: web.Request, *, paused: bool) -> web.Response:
        await require_auth(request)
        job_id = request.match_info["job_id"]
        row, formatted = await asyncio.to_thread(_find_job, job_id)
        if formatted is None or row is None:
            return json_error(404, f"Cron job '{job_id}' not found.")
        if _has_store_jobs():
            state.update_section("cron_meta", lambda sec: {**sec, job_id: {**sec.get(job_id, {}), "paused": paused}})
        else:
            def _upd(sec: dict[str, Any]) -> dict[str, Any]:
                rec = dict(sec.get(job_id) or {})
                rec["metadata"] = {**(rec.get("metadata") or {}), "paused": paused}
                rec["status"] = "paused" if paused else "pending"
                rec["updated_at"] = time.time()
                sec[job_id] = rec
                return sec
            state.update_section("cron_jobs", _upd)
        _r2, updated = await asyncio.to_thread(_find_job, job_id)
        return no_store_json({"ok": True, "job": updated})

    async def delete_cron_job(request: web.Request) -> web.Response:
        await require_auth(request)
        job_id = request.match_info["job_id"]
        row, formatted = await asyncio.to_thread(_find_job, job_id)
        if formatted is None or row is None:
            return json_error(404, f"Cron job '{job_id}' not found.")
        if _has_store_jobs():
            sid = str(row.get("session_id") or _default_session_id())
            try:
                await asyncio.to_thread(store.cancel_pending_job, job_id, sid)
            except (ValueError, RuntimeError) as exc:
                _log.debug("Could not cancel pending job %s: %s", job_id, exc)
            state.update_section("cron_meta", lambda sec: {**sec, job_id: {**sec.get(job_id, {}), "deleted": True}})
        else:
            state.update_section("cron_jobs", lambda sec: {k: v for k, v in sec.items() if k != job_id})
        return no_store_json({"ok": True, "deleted": True, "id": job_id})

    async def delivery_targets(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json({
            "targets": [
                {"id": "local", "name": "Local (Jaeger)", "home_target_set": True, "home_env_var": None}
            ]
        })

    app.router.add_get("/api/cron/jobs", list_cron_jobs)
    app.router.add_post("/api/cron/jobs", create_cron_job)
    app.router.add_get("/api/cron/delivery-targets", delivery_targets)
    app.router.add_get("/api/cron/jobs/{job_id}", get_cron_job)
    app.router.add_get("/api/cron/jobs/{job_id}/runs", get_cron_job_runs)
    app.router.add_put("/api/cron/jobs/{job_id}", update_cron_job)
    app.router.add_patch("/api/cron/jobs/{job_id}", update_cron_job)
    async def pause_job(request: web.Request) -> web.Response:
        return await set_paused(request, paused=True)

    async def resume_job(request: web.Request) -> web.Response:
        return await set_paused(request, paused=False)

    app.router.add_post("/api/cron/jobs/{job_id}/pause", pause_job)
    app.router.add_post("/api/cron/jobs/{job_id}/resume", resume_job)
    app.router.add_post("/api/cron/jobs/{job_id}/cancel", delete_cron_job)
    app.router.add_delete("/api/cron/jobs/{job_id}", delete_cron_job)
