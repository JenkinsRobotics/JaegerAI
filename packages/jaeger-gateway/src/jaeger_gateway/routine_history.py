"""Routine run history, failure incidents and bounded missed-run catch-up (H10).

Every fire of a routine is already a durable scheduled_jobs row; this module reads those rows as
run history and adds two small ledgers next to them in the Gateway database:

* routine_incidents groups failed or interrupted fires by (routine, error signature). The same
  routine failing with the same normalized error updates ONE incident instead of minting a new one.
  Lifecycle: open -> resolved (a later fire of the routine succeeded) or closed (the owner
  acknowledged it). A closed incident stays closed for repeats of the same signature; a resolved
  one reopens when the error comes back.
* routine_missed_runs books occurrences that never ran because the Gateway was off or asleep, so
  run history shows the gap instead of nothing.

The catch-up planner runs on the scheduler scan. Overdue recurring fires keep their configured
missed_runs policy (run_once, skip, or cron catch_up with at most 5 runs); the planner only books
the collapsed slots and staggers the fires so a long outage cannot start every overdue routine at
once.

Signature dedup, failure-type classification and the missed-slot booking idea are adapted from
jaeger-0.0.9 modules/cron/incidents.py and modules/cron/missed_runs.py (MIT, derived from Hermes
Agent); no Hermes module is imported at runtime.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import sqlite3
import time
from collections.abc import Mapping
from typing import Any

from jaeger_orchestration import next_cron_time

logger = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS routine_incidents (
    incident_id TEXT PRIMARY KEY,
    routine_key TEXT NOT NULL,
    session_id TEXT NOT NULL,
    error_sig TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'open',
    failure_type TEXT NOT NULL DEFAULT 'unknown',
    error TEXT NOT NULL DEFAULT '',
    first_seen_at REAL NOT NULL,
    last_seen_at REAL NOT NULL,
    occurrences INTEGER NOT NULL DEFAULT 1,
    last_job_id TEXT,
    resolved_at REAL,
    closed_at REAL,
    resolution TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_routine_incidents_key ON routine_incidents(routine_key, state);
CREATE INDEX IF NOT EXISTS idx_routine_incidents_session ON routine_incidents(session_id, state);
CREATE TABLE IF NOT EXISTS routine_missed_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    routine_key TEXT NOT NULL,
    session_id TEXT NOT NULL,
    job_id TEXT NOT NULL UNIQUE,
    missed_count INTEGER NOT NULL,
    first_due_at REAL NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    capped INTEGER NOT NULL DEFAULT 0,
    recorded_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_routine_missed_runs_key ON routine_missed_runs(routine_key, recorded_at DESC);
"""

INCIDENT_STATES = ("open", "resolved", "closed")
FAILED_STATUSES = ("failed", "interrupted")
SETTLED_STATUSES = ("done", "failed", "cancelled", "interrupted", "skipped")
MAX_ERROR_CHARS = 500
MAX_SUMMARY_CHARS = 300
MAX_COUNTED_SLOTS = 1000
CATCH_UP_GRACE_S = 120.0
CATCH_UP_IMMEDIATE = 2
CATCH_UP_STAGGER_S = 60.0
FAILING_AFTER = 3

_FAILURE_TYPES = (
    ("rate_limit", (re.compile(r"\b429\b"), "rate limit", "usage limit", "quota")),
    ("timeout", ("timeout", "timed out")),
    ("auth", (re.compile(r"\b40[13]\b"), "unauthorized", "authentication")),
    ("restart", ("gateway restarted", "claim went stale", "interrupted")),
    ("verification", ("verification", "verifier", "output file")),
    ("workspace", ("project is unavailable", "workspace")),
    ("script", ("script",)),
    ("agent", ("agent", "model", "provider", "inference")),
)
# Durations and run identifiers differ from run to run for the same failure.
_DURATION_RE = re.compile(r"\b\d+(?:\.\d+)?\s*(?:ms|s|secs?|seconds?|m|mins?|minutes?|h|hrs?|hours?)\b")
_IDENT_RE = re.compile(r"\b(?:run|job|req|sess|series)_[0-9a-z]{6,}\b")


def routine_key(row: Mapping[str, Any]) -> str:
    return str(row["series_id"] or row["job_id"])


def _redact(text: str) -> str:
    try:
        from jaeger_authority import redact_text

        text = redact_text(text)
    except Exception:  # history must never break settlement
        logger.debug("Routine history redaction unavailable", exc_info=True)
    return text


def _clip(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "\u2026"


def error_signature(key: str, error: str) -> str:
    normalized = re.sub(r"\s+", " ", str(error or "")).strip().lower()
    normalized = _IDENT_RE.sub("#id", _DURATION_RE.sub("#s", normalized))[:200]
    return hashlib.sha256(f"{key}\x00{normalized}".encode()).hexdigest()[:12]


def failure_type(error: str) -> str:
    text = str(error or "").lower()
    for name, needles in _FAILURE_TYPES:
        for needle in needles:
            if (needle.search(text) if isinstance(needle, re.Pattern) else needle in text):
                return name
    return "unknown"


def _json(value: Any) -> dict[str, Any]:
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        logger.debug("handled exception in routine_history", exc_info=True)
        return {}
    return parsed if isinstance(parsed, dict) else {}


# -- settlement hook -----------------------------------------------------------


def record_settlement_locked(
    conn: sqlite3.Connection, row: Mapping[str, Any], status: str, result: Mapping[str, Any],
    now: float, *, complete: bool,
) -> None:
    """Update incidents inside the settlement transaction. Never raises."""
    try:
        key, sid = routine_key(row), str(row["session_id"])
        if status in FAILED_STATUSES:
            raw = str(result.get("error") or result.get("content") or f"Run {status}.")
            error = _clip(_redact(raw), MAX_ERROR_CHARS)
            sig = error_signature(key, raw)
            incident_id = f"inc_{sig}"
            existing = conn.execute(
                "SELECT state FROM routine_incidents WHERE incident_id = ?", (incident_id,)
            ).fetchone()
            if existing is None:
                conn.execute(
                    """INSERT INTO routine_incidents(incident_id, routine_key, session_id, error_sig, state,
                           failure_type, error, first_seen_at, last_seen_at, occurrences, last_job_id)
                       VALUES (?, ?, ?, ?, 'open', ?, ?, ?, ?, 1, ?)""",
                    (incident_id, key, sid, sig, failure_type(raw), error, now, now, row["job_id"]),
                )
            else:
                reopen = 1 if existing["state"] == "resolved" else 0
                conn.execute(
                    """UPDATE routine_incidents
                       SET occurrences = occurrences + 1, last_seen_at = ?, error = ?, last_job_id = ?,
                           state = CASE WHEN ? THEN 'open' ELSE state END,
                           resolved_at = CASE WHEN ? THEN NULL ELSE resolved_at END,
                           resolution = CASE WHEN ? THEN '' ELSE resolution END
                       WHERE incident_id = ?""",
                    (now, error, row["job_id"], reopen, reopen, reopen, incident_id),
                )
        elif status == "done" and complete:
            conn.execute(
                """UPDATE routine_incidents SET state = 'resolved', resolved_at = ?, resolution = ?
                   WHERE routine_key = ? AND session_id = ? AND state = 'open'""",
                (now, f"A later run ({row['job_id']}) succeeded.", key, sid),
            )
    except Exception:
        logger.warning("Routine incident bookkeeping failed; settlement kept", exc_info=True)


def strip_fire_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    """Successors inherit metadata; per-fire catch-up planning must not carry over."""
    metadata.pop("catch_up", None)
    return metadata


# -- run history -----------------------------------------------------------------


def _trigger(meta: Mapping[str, Any]) -> str:
    if meta.get("catch_up") or int(meta.get("catch_up_count") or 0) > 0:
        return "catch_up"
    if meta.get("routine_id"):
        return "event"
    return "schedule"


def run_view(row: Mapping[str, Any]) -> dict[str, Any]:
    meta, result = _json(row["metadata_json"]), _json(row["result_json"])
    claimed, completed, status = row["claimed_at"], row["completed_at"], row["status"]
    settled = status in SETTLED_STATUSES
    summary = ""
    if settled:
        summary = _clip(_redact(str(result.get("error") or result.get("content") or "")), MAX_SUMMARY_CHARS)
    catch_up = meta.get("catch_up") if isinstance(meta.get("catch_up"), dict) else None
    verification = result.get("verification")
    return {
        "kind": "run",
        "job_id": row["job_id"],
        "run_id": row["run_id"],
        "fire_seq": int(row["fire_seq"] or 0),
        "status": status,
        "trigger": _trigger(meta),
        "run_kind": "script" if isinstance(meta.get("script"), dict) else "agent",
        "due_at": row["due_at"],
        "started_at": claimed,
        "completed_at": completed if settled else None,
        "duration_s": round(completed - claimed, 3) if claimed and completed and settled else None,
        "lateness_s": round(max(0.0, claimed - row["due_at"]), 3) if claimed else None,
        "verdict": result.get("verdict"),
        "verification": verification.get("status") if isinstance(verification, dict) else None,
        "summary": summary,
        "caught_up": bool(catch_up) or int(meta.get("catch_up_count") or 0) > 0,
        "missed_slots": int(catch_up.get("missed_slots") or 0) if catch_up else 0,
    }


def _missed_view(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "kind": "missed",
        "job_id": row["job_id"],
        "missed_count": int(row["missed_count"]),
        "first_due_at": row["first_due_at"],
        "recorded_at": row["recorded_at"],
        "detail": row["detail"],
        "capped": bool(row["capped"]),
    }


def incident_view(row: Mapping[str, Any]) -> dict[str, Any]:
    return {key: row[key] for key in (
        "incident_id", "routine_key", "session_id", "state", "failure_type", "error", "first_seen_at",
        "last_seen_at", "occurrences", "last_job_id", "resolved_at", "closed_at", "resolution",
    )}


def _routine_rows(conn: sqlite3.Connection, sid: str, key: str, limit: int) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT * FROM scheduled_jobs
           WHERE session_id = ? AND (series_id = ? OR (series_id IS NULL AND job_id = ?))
           ORDER BY fire_seq DESC, created_at DESC, job_id DESC LIMIT ?""",
        (sid, key, key, limit),
    ).fetchall()


def health_locked(conn: sqlite3.Connection, sid: str, key: str) -> dict[str, Any]:
    """ok, degraded (recent failures, next fire armed), failing (3+ in a row) or stopped."""
    rows = _routine_rows(conn, sid, key, 200)
    consecutive = 0
    last_success = last_failure = None
    for row in rows:
        if row["status"] in FAILED_STATUSES:
            last_failure = last_failure if last_failure is not None else row["completed_at"]
            if last_success is None:
                consecutive += 1
        elif row["status"] == "done":
            last_success = last_success if last_success is not None else row["completed_at"]
        if last_success is not None and last_failure is not None:
            break
    armed = bool(rows) and rows[0]["status"] in ("pending", "claimed")
    open_incidents = conn.execute(
        "SELECT COUNT(*) FROM routine_incidents WHERE routine_key = ? AND session_id = ? AND state = 'open'",
        (key, sid),
    ).fetchone()[0]
    if consecutive == 0:
        state = "ok"
    elif not armed:
        state = "stopped"
    elif consecutive >= FAILING_AFTER:
        state = "failing"
    else:
        state = "degraded"
    return {
        "state": state,
        "consecutive_failures": consecutive,
        "last_success_at": last_success,
        "last_failure_at": last_failure,
        "open_incidents": int(open_incidents),
    }


def routine_runs(db: Any, sid: str, job_id: str, *, limit: int = 50) -> dict[str, Any] | None:
    limit = max(1, min(int(limit), 200))
    with db._lock, db.connect() as conn:
        anchor = conn.execute(
            "SELECT * FROM scheduled_jobs WHERE job_id = ? AND session_id = ?", (job_id, sid)
        ).fetchone()
        if anchor is None:
            return None
        key = routine_key(anchor)
        runs = [run_view(row) for row in _routine_rows(conn, sid, key, limit)]
        missed = [_missed_view(row) for row in conn.execute(
            """SELECT * FROM routine_missed_runs WHERE routine_key = ? AND session_id = ?
               ORDER BY recorded_at DESC, id DESC LIMIT ?""",
            (key, sid, limit),
        )]
        incidents = [incident_view(row) for row in conn.execute(
            """SELECT * FROM routine_incidents WHERE routine_key = ? AND session_id = ?
               ORDER BY last_seen_at DESC LIMIT 50""",
            (key, sid),
        )]
        health = health_locked(conn, sid, key)
        counts = {row["status"]: int(row["n"]) for row in conn.execute(
            """SELECT status, COUNT(*) AS n FROM scheduled_jobs
               WHERE session_id = ? AND (series_id = ? OR (series_id IS NULL AND job_id = ?))
               GROUP BY status""",
            (sid, key, key),
        )}
    return {
        "routine_key": key,
        "series_id": anchor["series_id"],
        "runs": runs,
        "missed": missed,
        "incidents": incidents,
        "health": health,
        "counts": counts,
    }


def health_map(db: Any, sid: str, keys: list[str]) -> dict[str, dict[str, Any]]:
    with db._lock, db.connect() as conn:
        return {key: health_locked(conn, sid, key) for key in keys}


def list_incidents(db: Any, sid: str, *, state: str = "open", limit: int = 100) -> list[dict[str, Any]]:
    if state not in (*INCIDENT_STATES, "all"):
        raise ValueError("state must be open, resolved, closed or all")
    limit = max(1, min(int(limit), 500))
    query = "SELECT * FROM routine_incidents WHERE session_id = ?"
    params: list[Any] = [sid]
    if state != "all":
        query += " AND state = ?"
        params.append(state)
    query += " ORDER BY last_seen_at DESC LIMIT ?"
    params.append(limit)
    with db._lock, db.connect() as conn:
        return [incident_view(row) for row in conn.execute(query, params)]


def close_incident(db: Any, sid: str, incident_id: str, *, note: str = "") -> dict[str, Any] | None:
    """Owner acknowledgement: closed incidents stay quiet for repeats of the same error."""
    now = time.time()
    note = _clip(note, 300) or "Acknowledged by the owner."
    with db._lock, db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT * FROM routine_incidents WHERE incident_id = ? AND session_id = ?", (incident_id, sid)
        ).fetchone()
        if row is None:
            conn.rollback()
            return None
        if row["state"] != "closed":
            conn.execute(
                "UPDATE routine_incidents SET state = 'closed', closed_at = ?, resolution = ? WHERE incident_id = ?",
                (now, note, incident_id),
            )
        updated = conn.execute("SELECT * FROM routine_incidents WHERE incident_id = ?", (incident_id,)).fetchone()
        conn.commit()
        return incident_view(updated)


# -- missed-run catch-up -----------------------------------------------------------


def count_missed_slots(row: Mapping[str, Any], now: float) -> tuple[int, bool]:
    """Occurrences from the fire's due time up to now inclusive, capped at MAX_COUNTED_SLOTS."""
    due = float(row["due_at"])
    if due > now:
        return 0, False
    if row["cron_expr"]:
        count, cursor = 0, due
        while cursor <= now and count < MAX_COUNTED_SLOTS:
            count += 1
            try:
                following = next_cron_time(str(row["cron_expr"]), after=cursor)
            except ValueError:
                break
            if following <= cursor:
                break
            cursor = following
        return count, count >= MAX_COUNTED_SLOTS
    try:
        interval = float(row["interval_s"])
    except (TypeError, ValueError):
        return 1, False
    if not math.isfinite(interval) or interval <= 0:
        return 1, False
    count = 1 + int((now - due) // interval)
    return min(count, MAX_COUNTED_SLOTS), count >= MAX_COUNTED_SLOTS


_OVERDUE = """
SELECT j.* FROM scheduled_jobs j LEFT JOIN series_controls c
  ON c.series_id = j.series_id AND c.session_id = j.session_id
WHERE j.status = 'pending' AND j.series_id IS NOT NULL AND j.due_at < ?
  AND (c.status IS NULL OR c.status = 'active')
  AND json_extract(j.metadata_json, '$.schedule_deleted_at') IS NULL
  AND COALESCE(json_extract(j.metadata_json, '$.catch_up_count'), 0) = 0
"""


def _plan_rows(conn: sqlite3.Connection, cutoff: float, *, sid: str | None, planned: bool) -> list[sqlite3.Row]:
    query = _OVERDUE + " AND json_extract(j.metadata_json, '$.catch_up') IS " + ("NOT NULL" if planned else "NULL")
    params: list[Any] = [cutoff]
    if sid is not None:
        query += " AND j.session_id = ?"
        params.append(sid)
    return conn.execute(query + " ORDER BY j.due_at, j.created_at, j.job_id", params).fetchall()


def _plan(rows: list[sqlite3.Row], now: float, *, immediate: int, stagger_s: float,
          already_waiting: int = 0) -> list[dict[str, Any]]:
    plans, queued = [], already_waiting
    for row in rows:
        meta = _json(row["metadata_json"])
        policy = meta.get("missed_runs") if isinstance(meta.get("missed_runs"), dict) else {}
        mode = str(policy.get("mode") or "run_once")
        slots, capped = count_missed_slots(row, now)
        not_before = None
        if mode == "skip":
            runs, detail = 0, "skipped: past the lateness window"
        elif mode == "catch_up":
            runs = max(1, min(slots, int(policy.get("max_runs") or 1)))
            detail = f"beyond the catch-up limit of {runs} run(s)"
        else:
            runs, detail = 1, "collapsed into one catch-up run"
        if runs:
            if queued >= immediate:
                not_before = now + (queued - immediate + 1) * stagger_s
            queued += 1
        plans.append({
            "job_id": row["job_id"],
            "routine_key": routine_key(row),
            "session_id": row["session_id"],
            "due_at": row["due_at"],
            "lateness_s": round(now - float(row["due_at"]), 3),
            "policy": mode,
            "missed_slots": slots,
            "capped": capped,
            "will_run": runs,
            "booked_missed": max(0, slots - max(runs, 1)),
            "detail": detail,
            "not_before": not_before,
        })
    return plans


def plan_catch_up_locked(
    conn: sqlite3.Connection, now: float, *, grace_s: float = CATCH_UP_GRACE_S,
    immediate: int = CATCH_UP_IMMEDIATE, stagger_s: float = CATCH_UP_STAGGER_S, apply: bool = True,
    sid: str | None = None,
) -> list[dict[str, Any]]:
    """Book collapsed slots and stagger overdue recurring fires. Idempotent per fire."""
    waiting = conn.execute(
        """SELECT COUNT(*) FROM scheduled_jobs WHERE status = 'pending'
           AND json_extract(metadata_json, '$.catch_up.not_before') > ?""",
        (now,),
    ).fetchone()[0]
    plans = _plan(_plan_rows(conn, now - grace_s, sid=sid, planned=False), now,
                  immediate=immediate, stagger_s=stagger_s, already_waiting=int(waiting))
    if not apply:
        return plans
    for plan in plans:
        row = conn.execute("SELECT metadata_json FROM scheduled_jobs WHERE job_id = ? AND status = 'pending'",
                           (plan["job_id"],)).fetchone()
        if row is None:
            continue
        meta = _json(row["metadata_json"])
        meta["catch_up"] = {
            "planned_at": now, "missed_slots": plan["missed_slots"], "capped": plan["capped"],
            "policy": plan["policy"], "first_due_at": plan["due_at"], "not_before": plan["not_before"],
        }
        conn.execute("UPDATE scheduled_jobs SET metadata_json = ? WHERE job_id = ? AND status = 'pending'",
                     (json.dumps(meta, default=str), plan["job_id"]))
        if plan["booked_missed"] > 0:
            detail = plan["detail"] + (f"; counting stopped at {MAX_COUNTED_SLOTS}" if plan["capped"] else "")
            conn.execute(
                """INSERT OR IGNORE INTO routine_missed_runs(routine_key, session_id, job_id, missed_count,
                       first_due_at, detail, capped, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (plan["routine_key"], plan["session_id"], plan["job_id"], plan["booked_missed"],
                 plan["due_at"], detail, int(plan["capped"]), now),
            )
    return plans


def plan_catch_up(db: Any, *, now: float | None = None, apply: bool = True, sid: str | None = None,
                  **kwargs: Any) -> list[dict[str, Any]]:
    now = time.time() if now is None else float(now)
    with db._lock, db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            plans = plan_catch_up_locked(conn, now, apply=apply, sid=sid, **kwargs)
            if apply:
                conn.commit()
            else:
                conn.rollback()
        except Exception:
            conn.rollback()
            raise
    return plans


def catch_up_status(db: Any, sid: str, *, now: float | None = None) -> dict[str, Any]:
    """Preview unplanned overdue fires and list planned fires that have not run yet."""
    now = time.time() if now is None else float(now)
    preview = plan_catch_up(db, now=now, apply=False, sid=sid)
    with db._lock, db.connect() as conn:
        planned = []
        for row in _plan_rows(conn, now, sid=sid, planned=True):
            plan = _json(row["metadata_json"]).get("catch_up") or {}
            planned.append({"job_id": row["job_id"], "routine_key": routine_key(row), "due_at": row["due_at"],
                            "policy": plan.get("policy"), "missed_slots": plan.get("missed_slots"),
                            "not_before": plan.get("not_before")})
    return {
        "now": now,
        "grace_s": CATCH_UP_GRACE_S,
        "immediate": CATCH_UP_IMMEDIATE,
        "stagger_s": CATCH_UP_STAGGER_S,
        "overdue": preview,
        "planned": planned,
    }


__all__ = [
    "SCHEMA", "catch_up_status", "close_incident", "count_missed_slots", "error_signature", "failure_type",
    "health_map", "list_incidents", "plan_catch_up", "plan_catch_up_locked", "record_settlement_locked",
    "routine_key", "routine_runs", "run_view", "strip_fire_metadata",
]
