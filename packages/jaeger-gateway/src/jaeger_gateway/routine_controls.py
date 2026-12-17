"""Owner controls for the canonical scheduled_jobs and series_controls ledger."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from jaeger_orchestration import next_cron_time, validate_cron
from jaeger_orchestration.cron_expr import host_timezone

from .store_db import StoreDatabase


class RoutineConflict(Exception):
    """The occurrence was claimed, replaced or settled before the user action."""


def clock_name() -> str:
    zone = host_timezone()
    return (
        getattr(zone, "key", None)
        or datetime.now(zone).astimezone().tzname()
        or "Host local time"
    )


def _schedule(value: Any, now: float) -> tuple[float, dict[str, Any] | None]:
    if not isinstance(value, str) or not value.strip() or len(value) > 180:
        raise ValueError("Enter a date and time or a five-field cron expression.")
    text = value.strip()
    interval = re.fullmatch(
        r"every\s+(\d+)\s*(m|min|minutes?|h|hours?|d|days?)", text, re.IGNORECASE
    )
    if interval:
        seconds = (
            int(interval[1]) * {"m": 60, "h": 3600, "d": 86400}[interval[2][0].lower()]
        )
        if not 60 <= seconds <= 31536000:
            raise ValueError("Intervals must be between one minute and one year.")
        return now + seconds, {"interval_s": seconds}
    if len(text.split()) == 5 or text.startswith("@"):
        expr = validate_cron(text)
        return next_cron_time(expr, after=now), {"cron_expr": expr}
    if not re.match(r"^\d{4}-\d\d-\d\d[T ]\d\d:\d\d", text):
        raise ValueError(
            "Enter a date and time, an interval or a five-field cron expression."
        )
    when = datetime.fromisoformat(text)
    if when.tzinfo is None:
        zone = host_timezone()
        local = when.replace(tzinfo=zone)
        if datetime.fromtimestamp(local.timestamp(), zone).replace(tzinfo=None) != when:
            raise ValueError("This time does not exist on the Gateway clock.")
        when = local
    if when.timestamp() <= now:
        raise ValueError("Choose a future run time.")
    return when.timestamp(), None


def routine_fields(payload: Mapping[str, Any]) -> dict[str, Any]:
    from .runtime_modules.scheduler_service import scan_scheduled_prompt

    unknown = payload.keys() - {"name", "prompt", "schedule", "deliver", "profile"}
    if (
        unknown
        or payload.get("deliver", "local") != "local"
        or payload.get("profile", "default") != "default"
    ):
        raise ValueError(
            "Use the default owner, local delivery and the Gateway workspace."
        )
    fields: dict[str, Any] = {}
    if "name" in payload:
        name = payload["name"]
        if not isinstance(name, str) or len(name.strip()) > 160:
            raise ValueError("The routine name must contain at most 160 characters.")
        fields["name"] = name.strip()
    if "prompt" in payload:
        prompt = payload["prompt"]
        if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 16000:
            raise ValueError("The prompt must contain 1 to 16,000 characters.")
        if reason := scan_scheduled_prompt(prompt):
            raise ValueError(reason)
        fields["prompt"] = prompt.strip()
    if "schedule" in payload:
        fields["due_at"], fields["recurrence"] = _schedule(
            payload["schedule"], time.time()
        )
    return fields


def routine_view(job: Mapping[str, Any], workspace: str) -> dict[str, Any]:
    metadata = json.loads(job["metadata_json"])
    status = job["status"]
    if status == "pending" and job.get("series_status") == "paused":
        status = "paused"
    return {
        **{
            key: job[key]
            for key in (
                "job_id",
                "session_id",
                "prompt",
                "due_at",
                "interval_s",
                "cron_expr",
                "series_id",
            )
        },
        "status": status,
        "name": metadata.get("schedule_name", ""),
        "wall_time": datetime.fromtimestamp(job["due_at"], host_timezone()).isoformat(),
        "execution_session": job.get("execution_session"),
        "claimed_at": job["claimed_at"],
        "completed_at": job["completed_at"],
        "run_id": job["run_id"],
        "timezone": clock_name(),
        "workspace": metadata.get("scheduled_workspace", workspace),
        "profile": "default",
        "deliver": "local",
    }


# Select the newest occurrence first so deleting it cannot resurface earlier runs.
_LATEST = """
WITH ranked AS (
    SELECT j.*, c.status AS series_status,
        (SELECT s.session_id FROM sessions s
         WHERE s.session_id = 'sess_job_' || COALESCE(j.series_id, j.job_id)
         AND json_extract(s.metadata_json, '$.parent_session_id') = j.session_id
         AND json_extract(s.metadata_json, '$.kind') = 'scheduled_job') AS execution_session,
        ROW_NUMBER() OVER (PARTITION BY COALESCE(j.series_id, j.job_id) ORDER BY fire_seq DESC, created_at DESC) AS rank
    FROM scheduled_jobs j LEFT JOIN series_controls c
       ON c.session_id = j.session_id AND c.series_id = j.series_id
    WHERE j.session_id = ?
)
SELECT * FROM ranked WHERE rank = 1
  AND json_extract(metadata_json, '$.schedule_deleted_at') IS NULL
  AND json_extract(metadata_json, '$.routine_id') IS NULL
  AND json_extract(metadata_json, '$.script') IS NULL
"""


def list_routines(db: StoreDatabase, sid: str) -> list[dict[str, Any]]:
    with db._lock, db.connect() as conn:
        return [dict(row) for row in conn.execute(_LATEST + " ORDER BY due_at", (sid,))]


def _edit(
    conn: sqlite3.Connection, row: sqlite3.Row, fields: Mapping[str, Any]
) -> None:
    meta = json.loads(row["metadata_json"])
    if "name" in fields:
        meta["schedule_name"] = fields["name"]
    cron, interval, due = row["cron_expr"], row["interval_s"], row["due_at"]
    if "recurrence" in fields:
        recurrence = fields["recurrence"] or {}
        if bool(recurrence) != bool(row["series_id"]):
            raise ValueError(
                "Create a separate routine to switch between recurring and one-time schedules."
            )
        if "interval_s" in recurrence and (cron or meta.get("missed_runs")):
            raise ValueError(
                "Create a separate interval schedule to change the clock policy."
            )
        cron, interval = recurrence.get("cron_expr"), recurrence.get("interval_s")
        due = fields["due_at"]
        if recurrence and (cron, interval) == (row["cron_expr"], row["interval_s"]):
            due = row["due_at"]
        if recurrence:
            kind = "cron" if cron else "fixed_delay"
            meta.pop("catch_up", None)
            meta.update(
                cron_expr=cron,
                interval_s=interval,
                recurrence={"kind": kind, **recurrence},
                catch_up_count=0,
            )
    conn.execute(
        """UPDATE scheduled_jobs SET prompt=?, metadata_json=?, due_at=?, cron_expr=?, interval_s=?
           WHERE job_id=?""",
        (
            fields.get("prompt", row["prompt"]),
            json.dumps(meta),
            due,
            cron,
            interval,
            row["job_id"],
        ),
    )


def set_series_control_locked(
    conn: sqlite3.Connection, series_id: str, sid: str, status: str, now: float
) -> None:
    conn.execute(
        """INSERT INTO series_controls(series_id, session_id, status, updated_at)
           VALUES (?, ?, ?, ?)
           ON CONFLICT(series_id, session_id) DO UPDATE SET status = excluded.status, updated_at = excluded.updated_at""",
        (series_id, sid, status, now),
    )
    if status == "cancelled":
        conn.execute(
            """UPDATE scheduled_jobs SET status = 'cancelled', completed_at = ?
               WHERE series_id = ? AND session_id = ? AND status = 'pending'""",
            (now, series_id, sid),
        )


def manage_routine(
    db: StoreDatabase, sid: str, job_id: str, action: str, changes: dict[str, Any]
) -> dict[str, Any]:
    """Serialize control changes with claim_due_job. Preserve settled receipts on deletion."""
    if action not in {"pause", "resume", "edit", "cancel", "delete"} or (
        changes and action != "edit"
    ):
        raise ValueError("Choose a supported routine action.")
    with db._lock, db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(_LATEST + " AND job_id=?", (sid, job_id)).fetchone()
        if not row or row["status"] == "claimed":
            raise RoutineConflict(
                "The routine is running or has changed. Refresh and retry."
            )
        if action != "delete" and (
            row["status"] not in ("pending", "paused")
            or row["series_status"] == "cancelled"
        ):
            raise RoutineConflict("This routine is already settled.")
        now = time.time()
        if action == "edit":
            fields = routine_fields(changes)
            if not fields:
                raise ValueError("Provide fields to update.")
            _edit(conn, row, fields)
        elif row["series_id"]:
            new_status = {"pause": "paused", "resume": "active"}.get(
                action, "cancelled"
            )
            set_series_control_locked(conn, row["series_id"], sid, new_status, now)
        elif row["status"] in ("pending", "paused"):
            status = {"pause": "paused", "resume": "pending"}.get(action, "cancelled")
            conn.execute(
                "UPDATE scheduled_jobs SET status=?, completed_at=? WHERE job_id=?",
                (status, now if status == "cancelled" else None, job_id),
            )
        if action == "delete":
            conn.execute(
                """UPDATE scheduled_jobs SET metadata_json=json_set(metadata_json, '$.schedule_deleted_at', ?)
                            WHERE job_id=?""",
                (now, job_id),
            )
            return {"deleted": True, "job_id": job_id}
        return dict(conn.execute(_LATEST + " AND job_id=?", (sid, job_id)).fetchone())
