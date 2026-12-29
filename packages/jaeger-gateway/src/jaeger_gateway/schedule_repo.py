"""Scheduled job execution, claiming, settlement, recurrence & crash reconciliation repository."""

from __future__ import annotations

import json
import math
import sqlite3
import time
import uuid
from collections.abc import Callable
from typing import Any, Mapping

from jaeger_orchestration import next_cron_time, validate_cron

from .routine_history import record_settlement_locked, strip_fire_metadata
from .store_db import StoreDatabase, _is_complete_result
import logging
logger = logging.getLogger(__name__)


def insert_pending_job(
    conn: sqlite3.Connection,
    jid: str,
    session_id: str,
    prompt: str,
    due_at: float,
    meta: dict[str, Any],
    now: float,
    series_id: str | None,
    interval_s: float | None,
    cron_expr: str | None = None,
) -> None:
    conn.execute(
        """INSERT INTO scheduled_jobs(job_id, session_id, prompt, due_at, status,
                                       result_json, metadata_json, created_at,
                                       series_id, interval_s, cron_expr, predecessor_job_id, fire_seq)
           VALUES (?, ?, ?, ?, 'pending', '{}', ?, ?, ?, ?, ?, NULL, 0)""",
        (jid, session_id, prompt, float(due_at), json.dumps(meta, default=str), now,
         series_id, interval_s, cron_expr),
    )
    if series_id is not None:
        conn.execute(
            """INSERT OR IGNORE INTO series_controls(series_id, session_id, status, updated_at)
               VALUES (?, ?, 'active', ?)""",
            (series_id, session_id, now),
        )


class ScheduleExecutionRepository:
    """SQLite WAL repository for claiming, settling, spawning & reconciling scheduled jobs."""

    def __init__(self, db: StoreDatabase, owner: Any = None) -> None:
        self._db = db
        self._owner = owner

    def claim_due_job(
        self,
        *,
        now: float | None = None,
        on_delivery: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any] | None:
        """Atomically claim the oldest due pending ready job."""
        now = time.time() if now is None else float(now)
        run_id = f"run_{uuid.uuid4().hex[:12]}"
        delivery = None
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    """SELECT job_id FROM scheduled_jobs j
                       WHERE j.status = 'pending' AND j.due_at <= ?
                         AND COALESCE(json_extract(j.metadata_json, '$.catch_up.not_before'), 0) <= ?
                         AND NOT EXISTS (
                             SELECT 1 FROM series_controls c
                             WHERE c.series_id = j.series_id
                               AND c.session_id = j.session_id
                               AND c.status IN ('paused', 'cancelled')
                         )
                         AND NOT EXISTS (
                             SELECT 1 FROM job_dependencies d
                             JOIN scheduled_jobs p ON p.job_id = d.parent_job_id
                             WHERE d.child_job_id = j.job_id
                               AND (p.status != 'done'
                                    OR NOT result_json_is_complete(p.result_json))
                         )
                       ORDER BY j.due_at, j.created_at LIMIT 1""",
                    (now, now),
                ).fetchone()
                if row is None:
                    conn.rollback()
                    return None
                cur = conn.execute(
                    """UPDATE scheduled_jobs
                       SET status = 'claimed', claimed_at = ?, run_id = ?
                       WHERE job_id = ? AND status = 'pending'""",
                    (now, run_id, row["job_id"]),
                )
                if cur.rowcount != 1:
                    conn.rollback()
                    return None
                claimed = conn.execute("SELECT * FROM scheduled_jobs WHERE job_id = ?", (row["job_id"],)).fetchone()
                policy = json.loads(claimed["metadata_json"] or "{}").get("missed_runs") or {}
                if policy.get("mode") == "skip" and now - claimed["due_at"] > policy["grace_seconds"]:
                    settle_fn = self._owner._settle_job_locked if self._owner is not None else self.settle_job_locked
                    delivery = settle_fn(conn, claimed, "skipped", {
                        "ok": False, "verdict": "skipped",
                        "error": "Scheduled occurrence exceeded the configured lateness window.",
                        "due_at": claimed["due_at"], "lateness_seconds": now - claimed["due_at"],
                    }, now)
                    claimed = None
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        if delivery is not None and on_delivery is not None:
            on_delivery(delivery)
        return dict(claimed) if claimed is not None else None

    def get_job_dependencies(self, job_id: str, session_id: str) -> dict[str, Any] | None:
        """Return parent links of a job plus its dependency readiness."""
        with self._db._lock, self._db.connect() as conn:
            job = conn.execute(
                "SELECT job_id, session_id FROM scheduled_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if job is None or job["session_id"] != session_id:
                return None
            rows = conn.execute(
                """SELECT p.job_id, p.session_id, p.status, p.result_json
                   FROM job_dependencies d
                   JOIN scheduled_jobs p ON p.job_id = d.parent_job_id
                   WHERE d.child_job_id = ?
                   ORDER BY p.created_at, p.job_id""",
                (job_id,),
            ).fetchall()
        parents: list[dict[str, Any]] = []
        saw_blocking_terminal = False
        saw_unfinished = False
        for row in rows:
            try:
                result = json.loads(row["result_json"] or "{}")
            except (TypeError, ValueError):
                result = {}
            if not isinstance(result, Mapping):
                result = {}
            verdict = result.get("verdict")
            complete = row["status"] == "done" and _is_complete_result(result)
            if complete:
                pass
            elif row["status"] in ("failed", "cancelled", "interrupted", "skipped", "done"):
                saw_blocking_terminal = True
            else:
                saw_unfinished = True
            parents.append({
                "job_id": row["job_id"],
                "session_id": row["session_id"],
                "status": row["status"],
                "verdict": verdict,
            })
        if not parents:
            readiness = "ready"
        elif saw_blocking_terminal:
            readiness = "blocked"
        elif saw_unfinished:
            readiness = "waiting"
        else:
            readiness = "ready"
        return {
            "job_id": job_id,
            "session_id": session_id,
            "parents": parents,
            "readiness": readiness,
        }

    def spawn_successor_locked(
        self,
        conn: sqlite3.Connection,
        job_row: sqlite3.Row | Mapping[str, Any],
        *,
        completed_at: float,
    ) -> dict[str, Any] | None:
        """Insert exactly one pending successor fire for a completed recurring (interval or cron) fire."""
        series_id = job_row["series_id"]
        interval_raw = job_row["interval_s"]
        cron_expr = job_row["cron_expr"] if "cron_expr" in job_row.keys() else None
        if not series_id or (interval_raw is None and not cron_expr):
            return None
        metadata = json.loads(job_row["metadata_json"] or "{}")
        policy = metadata.get("missed_runs") or {}
        catch_up_count = 0
        interval_s: float | None = None
        next_due: float
        # A clock correction between claim and completion must not mint a
        # second occurrence at (or before) a time the series already consumed.
        anchor = max(float(completed_at), float(job_row["due_at"]))
        if cron_expr:
            try:
                cron_expr = validate_cron(str(cron_expr))
                next_due = next_cron_time(cron_expr, after=anchor)
                if policy.get("mode") == "catch_up":
                    previous = int(metadata.get("catch_up_count") or 0)
                    missed_due = next_cron_time(cron_expr, after=float(job_row["due_at"]))
                    if missed_due <= completed_at and previous + 1 < policy["max_runs"]:
                        next_due, catch_up_count = missed_due, previous + 1
            except ValueError:
                logger.debug("Suppressed exception", exc_info=True)
                return None
        else:
            try:
                interval_s = float(interval_raw)
            except (TypeError, ValueError, OverflowError):
                logger.debug("Suppressed exception", exc_info=True)
                return None
            if not math.isfinite(interval_s) or interval_s <= 0:
                return None
            next_due = anchor + interval_s
        control = conn.execute(
            """SELECT status FROM series_controls
               WHERE series_id = ? AND session_id = ?""",
            (series_id, job_row["session_id"]),
        ).fetchone()
        if control is not None and control["status"] == "cancelled":
            return None
        predecessor_job_id = job_row["job_id"]
        existing = conn.execute(
            """SELECT * FROM scheduled_jobs
               WHERE series_id = ? AND predecessor_job_id = ?""",
            (series_id, predecessor_job_id),
        ).fetchone()
        if existing is not None:
            return dict(existing)
        fire_seq = int(job_row["fire_seq"] or 0) + 1
        successor_id = f"job_{uuid.uuid4().hex[:12]}"
        recurrence_meta = (
            {"kind": "cron", "cron_expr": cron_expr}
            if cron_expr
            else {"kind": "fixed_delay", "interval_s": interval_s}
        )
        metadata = {
            **strip_fire_metadata(metadata),
            "series_id": series_id,
            "interval_s": interval_s,
            "cron_expr": cron_expr,
            "predecessor_job_id": predecessor_job_id,
            "fire_seq": fire_seq,
            "catch_up_count": catch_up_count,
            "recurrence": recurrence_meta,
        }
        conn.execute(
            """INSERT INTO scheduled_jobs(job_id, session_id, prompt, due_at, status,
                                           result_json, metadata_json, created_at,
                                           series_id, interval_s, cron_expr, predecessor_job_id, fire_seq)
               VALUES (?, ?, ?, ?, 'pending', '{}', ?, ?, ?, ?, ?, ?, ?)""",
            (
                successor_id,
                job_row["session_id"],
                job_row["prompt"],
                next_due,
                json.dumps(metadata, default=str),
                float(completed_at),
                series_id,
                interval_s,
                cron_expr,
                predecessor_job_id,
                fire_seq,
            ),
        )
        row = conn.execute(
            "SELECT * FROM scheduled_jobs WHERE job_id = ?", (successor_id,)
        ).fetchone()
        return dict(row) if row is not None else None

    @staticmethod
    def job_delivery_locked(
        conn: sqlite3.Connection,
        row: sqlite3.Row,
        status: str,
        result: Mapping[str, Any],
        now: float,
    ) -> dict[str, Any] | None:
        """Write the owner-chat handoff in the same transaction as job settlement."""
        verdict = str(result.get("verdict") or "")
        summary = str(result.get("error") or result.get("content") or "").strip()
        if result.get("silent"):
            return None
        if verdict in ("loop_halted", "cancelled") or status == "cancelled" or "repeated tool-call loop detected" in summary.lower():
            return None
        session_id = row["session_id"]
        exec_sid = f"sess_job_{row['series_id'] or row['job_id']}"
        if not session_id or session_id == exec_sid:
            return None
        if conn.execute("SELECT 1 FROM sessions WHERE session_id = ?", (session_id,)).fetchone() is None:
            return None
        check = result.get("verification") or {}
        tag = ("verified" if check.get("status") == "verified" else "completed · unverified") if status == "done" else status
        summary = summary or "No result text was recorded. See the run details."
        if len(summary) > 1600:
            summary = summary[:1600].rstrip() + "…"
        content = f"**Background job `{row['job_id']}` ({tag})**\n\n{summary}"
        metadata = {"job_id": row["job_id"], "background_session_id": exec_sid, "verification": check.get("status")}
        cur = conn.execute(
            "INSERT INTO messages(session_id, role, content, metadata_json, created_at) VALUES (?, 'assistant', ?, ?, ?)",
            (session_id, content, json.dumps(metadata), now),
        )
        conn.execute("UPDATE sessions SET updated_at = ? WHERE session_id = ?", (now, session_id))
        return {"message_id": cur.lastrowid, "session_id": session_id, "content": content,
                "job_id": row["job_id"], "created_at": now}

    def settle_job_locked(
        self,
        conn: sqlite3.Connection,
        row: sqlite3.Row,
        status: str,
        result: dict[str, Any],
        now: float,
        *,
        completion_checker: Callable | None = None,
        completed_at: float | None = None,
    ) -> dict[str, Any] | None:
        result.pop("delivery", None)
        if status == "done" and _is_complete_result(result):
            spec = json.loads(row["metadata_json"] or "{}").get("completion")
            if spec:
                check = completion_checker(spec) if completion_checker is not None else {
                    "status": "failed", "error": "Result verifier is unavailable.",
                }
                result["verification"] = check
                if check.get("status") != "verified":
                    status = "failed"
                    result.update(ok=False, error=check.get("error") or "Result verification failed.")
            else:
                result["verification"] = {"status": "not_requested"}
        else:
            result["verification"] = {"status": "not_performed"}
        cur = conn.execute(
            """UPDATE scheduled_jobs SET status = ?, result_json = ?, completed_at = ?
               WHERE job_id = ? AND status = 'claimed'""",
            (status, json.dumps(result, default=str), now, row["job_id"]),
        )
        if cur.rowcount != 1:
            return None
        record_settlement_locked(
            conn, row, status, result, now, complete=status == "done" and _is_complete_result(result),
        )
        row_meta = json.loads(row["metadata_json"] or "{}")
        continue_on_failure = (
            status == "failed"
            and str(row_meta.get("on_failure") or "").strip().lower() == "continue"
            and not result.get("estop")
        )
        if status == "skipped" or (status == "done" and _is_complete_result(result)) or continue_on_failure:
            spawn_fn = self._owner._spawn_successor_locked if self._owner is not None else self.spawn_successor_locked
            next_row = spawn_fn(
                conn, row, completed_at=completed_at if completed_at is not None else now
            )
            if next_row is not None and result.get("script_hash"):
                next_meta = json.loads(next_row.get("metadata_json") or "{}")
                next_meta["last_script_hash"] = str(result["script_hash"])
                conn.execute(
                    "UPDATE scheduled_jobs SET metadata_json = ? WHERE job_id = ?",
                    (json.dumps(next_meta, default=str), next_row["job_id"]),
                )
        deliver_fn = self._owner._job_delivery_locked if self._owner is not None else self.job_delivery_locked
        delivery = deliver_fn(conn, row, status, result, now)
        if delivery is not None:
            result["delivery"] = {"kind": "owner_chat", "message_id": delivery["message_id"]}
            conn.execute("UPDATE scheduled_jobs SET result_json = ? WHERE job_id = ?",
                         (json.dumps(result, default=str), row["job_id"]))
        return delivery

    def settle_scheduled_job(
        self,
        job_id: str,
        *,
        status: str,
        result: Mapping[str, Any] | None = None,
        completion_checker: Callable | None = None,
        on_delivery: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any] | None:
        """Record the final result of a claimed job (done/failed/cancelled)."""
        if status not in ("done", "failed", "cancelled"):
            raise ValueError(f"invalid scheduled job status: {status!r}")
        now = time.time()
        result_payload = dict(result or {})
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM scheduled_jobs WHERE job_id = ? AND status = 'claimed'",
                                   (job_id,)).fetchone()
                settle_fn = self._owner._settle_job_locked if self._owner is not None else self.settle_job_locked
                delivery = settle_fn(conn, row, status, result_payload, now,
                                     completion_checker=completion_checker) if row is not None else None
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        if delivery is not None and on_delivery is not None:
            on_delivery(delivery)
        with self._db._lock, self._db.connect() as conn:
            final_row = conn.execute("SELECT * FROM scheduled_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return dict(final_row) if final_row is not None else None

    def reconcile_claimed_jobs(
        self,
        *,
        completion_checker: Callable | None = None,
        boot: bool = True,
        on_delivery: Callable[[dict[str, Any]], None] | None = None,
    ) -> list[str]:
        """Boot-time reconciliation of jobs stuck in 'claimed' after a crash."""
        now = time.time()
        reconciled: list[str] = []
        deliveries = []
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                rows = conn.execute(
                    "SELECT * FROM scheduled_jobs WHERE status = 'claimed'"
                ).fetchall()
                for row in rows:
                    job_id, run_id = row["job_id"], row["run_id"]
                    req = None
                    if run_id:
                        req_row = conn.execute(
                            "SELECT status, result_json, updated_at FROM requests WHERE request_id = ?", (run_id,)
                        ).fetchone()
                        if req_row is not None:
                            req = {
                                "status": req_row["status"],
                                "result": json.loads(req_row["result_json"] or "{}"),
                                "updated_at": req_row["updated_at"],
                            }
                    if req is not None and req["status"] in ("completed", "failed"):
                        done = req["status"] == "completed" and _is_complete_result(req["result"])
                        status = "done" if done else "failed"
                        settle_fn = self._owner._settle_job_locked if self._owner is not None else self.settle_job_locked
                        delivery = settle_fn(
                            conn, row, status, dict(req["result"]), now, completion_checker=completion_checker,
                            completed_at=req.get("updated_at"),
                        )
                    elif boot or (req is None and float(row["claimed_at"] or 0) < now - 60):
                        settle_fn = self._owner._settle_job_locked if self._owner is not None else self.settle_job_locked
                        delivery = settle_fn(
                            conn, row, "interrupted", {
                                "ok": False,
                                "error": (("Gateway restarted while this scheduled job was claimed; " if boot else
                                           "Scheduled job claim went stale before request admission; ")
                                          + "no tool was replayed. Review before re-running."),
                                "run_id": run_id,
                            }, now,
                        )
                    else:
                        continue
                    if delivery is not None:
                        deliveries.append(delivery)
                    reconciled.append(job_id)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        if on_delivery is not None:
            for delivery in deliveries:
                on_delivery(delivery)
        return reconciled
