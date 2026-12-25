"""Scheduled job management, event routines & Office presentation presets repository."""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
import uuid
from collections.abc import Sequence
from typing import Any, Mapping

from jaeger_contracts.completion import normalize_completion
from jaeger_orchestration import next_cron_time, validate_cron

from . import routine_controls
from .routine_history import strip_fire_metadata
from .schedule_repo import insert_pending_job
from .dispatch import current
from .store_db import StoreDatabase, _normalize_missed_runs


class ScheduleOfficeRepository:
    """SQLite WAL repository for schedule management, event routines & Office presets."""

    _SERIES_STATUSES = ("active", "paused", "cancelled")

    def __init__(self, db: StoreDatabase, approval_creator: Any) -> None:
        self._db = db
        self._create_approval = approval_creator

    @staticmethod
    def event_key(value: Any) -> str:
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}", value):
            raise ValueError("Use a nonempty event or routine ID of at most 96 letters, digits, dots, dashes or underscores")
        return value

    @staticmethod
    def normalize_script_spec(script: Mapping[str, Any]) -> dict[str, Any]:
        """Validate a zero-token script-only cron specification (no shell=True, bounded timeout)."""
        if not isinstance(script, Mapping):
            raise ValueError("script must be an object with argv")
        raw_argv = script.get("argv")
        if not isinstance(raw_argv, list) or not 1 <= len(raw_argv) <= 24:
            raise ValueError("script.argv must be a list of 1-24 string arguments")
        argv = [str(arg) for arg in raw_argv]
        if any(not a.strip() or len(a) > 512 for a in argv):
            raise ValueError("each script.argv token must be non-empty and <= 512 characters")
        joined = " ".join(argv).lower()
        for banned in ("rm -rf", "mkfs", "dd if=", "shutdown", "reboot", ":(){"):
            if banned in joined:
                raise ValueError(f"destructive command pattern rejected in script cron: {banned}")
        wake_on = str(script.get("wake_on") or "nonzero").strip().lower()
        if wake_on not in {"always", "nonzero", "changed", "nonempty"}:
            raise ValueError("script.wake_on must be one of: always, nonzero, changed, nonempty")
        timeout_s = float(script.get("timeout_s") if script.get("timeout_s") is not None else 15.0)
        if not math.isfinite(timeout_s) or not 1.0 <= timeout_s <= 30.0:
            raise ValueError("script.timeout_s must be between 1 and 30 seconds")
        spec: dict[str, Any] = {"argv": argv, "wake_on": wake_on, "timeout_s": timeout_s}
        escalate = script.get("escalate_prompt")
        if escalate is not None and str(escalate).strip():
            spec["escalate_prompt"] = str(escalate).strip()[:2000]
        return spec

    def create_scheduled_job(
        self,
        *,
        session_id: str,
        prompt: str,
        due_at: float | None = None,
        job_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        recurrence: Mapping[str, Any] | None = None,
        depends_on: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Durably register an owner-created scheduled agent job (one-shot, fixed-delay, cron, or dependent)."""
        jid = job_id or f"job_{uuid.uuid4().hex[:12]}"
        now = time.time()
        series_id: str | None = None
        interval_s: float | None = None
        cron_expr: str | None = None
        meta = dict(metadata or {})
        if "completion" in meta:
            meta["completion"] = normalize_completion(meta["completion"])
        if recurrence is not None:
            try:
                rec = dict(recurrence)
            except (TypeError, ValueError):
                raise ValueError("recurrence must be a mapping with interval_s or cron_expr") from None
            raw_interval = rec.get("interval_s")
            raw_cron = rec.get("cron_expr")
            if raw_interval is not None and raw_cron is not None:
                raise ValueError("recurrence cannot specify both interval_s and cron_expr")
            if raw_cron is not None:
                cron_expr = validate_cron(str(raw_cron))
                series_id = str(rec.get("series_id") or f"series_{uuid.uuid4().hex[:12]}")
                meta = {
                    **meta,
                    "series_id": series_id,
                    "cron_expr": cron_expr,
                    "fire_seq": 0,
                    "recurrence": {"kind": "cron", "cron_expr": cron_expr},
                }
            else:
                if isinstance(raw_interval, bool) or not isinstance(raw_interval, (int, float)):
                    raise ValueError("recurrence.interval_s must be a positive finite number of seconds")
                interval = float(raw_interval)
                if not math.isfinite(interval) or interval <= 0:
                    raise ValueError("recurrence.interval_s must be a positive finite number of seconds")
                series_id = str(rec.get("series_id") or f"series_{uuid.uuid4().hex[:12]}")
                interval_s = interval
                meta = {
                    **meta,
                    "series_id": series_id,
                    "interval_s": interval_s,
                    "fire_seq": 0,
                    "recurrence": {"kind": "fixed_delay", "interval_s": interval_s},
                }
        if "missed_runs" in meta:
            meta["missed_runs"] = _normalize_missed_runs(meta["missed_runs"], cron_expr=cron_expr)
        if due_at is None:
            if cron_expr is None:
                raise ValueError("due_at is required unless cron_expr is provided")
            due_val = next_cron_time(cron_expr, after=now)
        else:
            due_val = float(due_at)
        parent_ids: list[str] = []
        if depends_on is not None:
            if series_id is not None:
                raise ValueError("depends_on is only supported for one-shot jobs (no recurrence)")
            seen: set[str] = set()
            for raw in depends_on:
                pid = str(raw)
                if pid == jid:
                    raise ValueError("a job cannot depend on itself")
                if pid in seen:
                    continue
                seen.add(pid)
                parent_ids.append(pid)
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                insert_pending_job(
                    conn, jid, session_id, prompt, due_val, meta, now, series_id, interval_s, cron_expr,
                )
                for pid in parent_ids:
                    parent = conn.execute(
                        """SELECT job_id, session_id, series_id FROM scheduled_jobs
                           WHERE job_id = ?""",
                        (pid,),
                    ).fetchone()
                    if parent is None:
                        raise ValueError(f"unknown parent job: {pid!r}")
                    if parent["session_id"] != session_id:
                        raise ValueError(f"parent job {pid!r} belongs to another session")
                    if parent["series_id"] is not None:
                        raise ValueError(f"parent job {pid!r} is a recurrence fire, not a one-shot job")
                    conn.execute(
                        """INSERT INTO job_dependencies(child_job_id, parent_job_id, session_id, created_at)
                           VALUES (?, ?, ?, ?)""",
                        (jid, pid, session_id, now),
                    )
                if parent_ids:
                    meta["depends_on"] = list(parent_ids)
                    conn.execute(
                        "UPDATE scheduled_jobs SET metadata_json = ? WHERE job_id = ?",
                        (json.dumps(meta, default=str), jid),
                    )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return self.get_scheduled_job(jid) or {}

    def get_scheduled_job(self, job_id: str) -> dict[str, Any] | None:
        """Read back a scheduled job (and its run result) by stable job ID."""
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute("SELECT * FROM scheduled_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return dict(row) if row is not None else None

    def propose_scheduled_job(
        self,
        session_id: str,
        *,
        prompt: str,
        due_at: Any = None,
        interval_s: float | None = None,
        cron_expr: str | None = None,
        completion: Mapping[str, Any] | None = None,
        missed_runs: Mapping[str, Any] | None = None,
        script: Mapping[str, Any] | None = None,
        scheduled_workspace: str = "",
    ) -> dict[str, Any]:
        """Persist an immutable scheduled job proposal for explicit owner approval."""
        if not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 16000:
            raise ValueError("prompt must be 1-16000 characters")
        if interval_s is not None and cron_expr is not None:
            raise ValueError("specify either interval_s or cron_expr, not both")
        clean_cron: str | None = None
        if cron_expr is not None:
            clean_cron = validate_cron(str(cron_expr))
        if due_at is None:
            if clean_cron is None:
                raise ValueError("finite numeric due_at is required unless cron_expr is given")
            due = next_cron_time(clean_cron, after=time.time())
        else:
            if isinstance(due_at, bool) or not isinstance(due_at, (int, float)):
                raise ValueError("finite numeric due_at is required")
            try:
                due = float(due_at)
            except OverflowError:
                raise ValueError("finite numeric due_at is required") from None
            if not math.isfinite(due):
                raise ValueError("finite numeric due_at is required")
        if interval_s is not None and (
            isinstance(interval_s, bool) or not isinstance(interval_s, (int, float))
            or not 1 <= interval_s <= 31536000
        ):
            raise ValueError("interval_s must be within 1 to 31536000 seconds")
        payload: dict[str, Any] = {"prompt": prompt.strip(), "due_at": due, "interval_s": interval_s}
        if scheduled_workspace:
            payload.update(scheduled_workspace=scheduled_workspace, scheduled_timezone=routine_controls.clock_name())
        if clean_cron is not None:
            payload["cron_expr"] = clean_cron
        if completion is not None:
            payload["completion"] = normalize_completion(completion)
        if missed_runs is not None:
            payload["missed_runs"] = _normalize_missed_runs(missed_runs, cron_expr=clean_cron)
        if script is not None:
            payload["script"] = self.normalize_script_spec(script)
        return self._create_approval(session_id, "schedule-proposal", json.dumps(payload))

    def list_routines(self, session_id: str) -> list[dict[str, Any]]:
        return routine_controls.list_routines(self._db, session_id)

    def manage_routine(self, session_id: str, job_id: str, action: str, changes: dict[str, Any]) -> dict[str, Any]:
        return routine_controls.manage_routine(self._db, session_id, job_id, action, changes)

    def cancel_pending_job(self, job_id: str, session_id: str) -> dict[str, Any]:
        """Atomically cancel a PENDING one-shot job owned by ``session_id``."""
        now = time.time()
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT * FROM scheduled_jobs WHERE job_id = ?", (job_id,)
                ).fetchone()
                if row is None or row["session_id"] != session_id:
                    conn.rollback()
                    return {"error": "not_found"}
                if row["series_id"] is not None or row["status"] != "pending":
                    conn.rollback()
                    return {"error": "cannot_cancel"}
                conn.execute(
                    """UPDATE scheduled_jobs
                       SET status = 'cancelled', completed_at = ?
                       WHERE job_id = ? AND session_id = ? AND series_id IS NULL
                         AND status = 'pending'""",
                    (now, job_id, session_id),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            cancelled = conn.execute(
                "SELECT * FROM scheduled_jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
        return dict(cancelled) if cancelled is not None else {"error": "not_found"}

    def list_scheduled_jobs(
        self, session_id: str | None = None, *, status: str | None = None,
    ) -> list[dict[str, Any]]:
        """List scheduled jobs (optionally filtered by session and/or status), oldest first."""
        with self._db._lock, self._db.connect() as conn:
            clauses: list[str] = []
            params: list[str] = []
            if session_id is not None:
                clauses.append("session_id = ?")
                params.append(session_id)
            if status is not None:
                clauses.append("status = ?")
                params.append(status)
            where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                f"SELECT * FROM scheduled_jobs{where} ORDER BY due_at, created_at, job_id",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def list_series_jobs(self, series_id: str) -> list[dict[str, Any]]:
        """List every fire of a recurrence series by stable series ID, oldest first."""
        with self._db._lock, self._db.connect() as conn:
            rows = conn.execute(
                """SELECT * FROM scheduled_jobs WHERE series_id = ?
                   ORDER BY fire_seq, created_at, job_id""",
                (series_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def set_series_status(self, series_id: str, session_id: str, status: str) -> dict[str, Any]:
        """Persist a series control state (active/paused/cancelled) atomically."""
        if status not in self._SERIES_STATUSES:
            raise ValueError(f"invalid series status: {status!r}")
        now = time.time()
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                exists = conn.execute(
                    "SELECT 1 FROM scheduled_jobs WHERE series_id = ? AND session_id = ? LIMIT 1",
                    (series_id, session_id),
                ).fetchone()
                if exists is None:
                    conn.rollback()
                    raise ValueError(f"unknown series: {series_id!r} for session {session_id!r}")
                current = conn.execute(
                    "SELECT status FROM series_controls WHERE series_id = ? AND session_id = ?",
                    (series_id, session_id),
                ).fetchone()
                if current is not None and current["status"] == "cancelled":
                    conn.rollback()
                    raise ValueError(f"series {series_id!r} is cancelled and cannot be changed")
                routine_controls.set_series_control_locked(conn, series_id, session_id, status, now)
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return self.get_series_status(series_id, session_id) or {}

    def get_series_status(self, series_id: str, session_id: str) -> dict[str, Any] | None:
        """Read the effective control state of a series for a session."""
        with self._db._lock, self._db.connect() as conn:
            exists = conn.execute(
                "SELECT 1 FROM scheduled_jobs WHERE series_id = ? AND session_id = ? LIMIT 1",
                (series_id, session_id),
            ).fetchone()
            if exists is None:
                return None
            row = conn.execute(
                "SELECT status, updated_at FROM series_controls WHERE series_id = ? AND session_id = ?",
                (series_id, session_id),
            ).fetchone()
        if row is None:
            return {"series_id": series_id, "session_id": session_id, "status": "active", "updated_at": None}
        return {
            "series_id": series_id,
            "session_id": session_id,
            "status": row["status"],
            "updated_at": row["updated_at"],
        }

    def list_orphaned_series(self, session_id: str) -> list[dict[str, Any]]:
        """Return active recurring series that have zero pending/claimed future fires."""
        with self._db._lock, self._db.connect() as conn:
            rows = conn.execute(
                """SELECT c.series_id, j.job_id AS last_job_id, j.status AS last_status,
                          j.cron_expr, j.interval_s, j.prompt, j.due_at AS last_due_at
                   FROM series_controls c
                   JOIN scheduled_jobs j ON j.job_id = (
                       SELECT j2.job_id FROM scheduled_jobs j2
                       WHERE j2.series_id = c.series_id AND j2.session_id = c.session_id
                       ORDER BY j2.fire_seq DESC, j2.created_at DESC LIMIT 1
                   )
                   WHERE c.session_id = ? AND c.status = 'active'
                     AND NOT EXISTS (
                         SELECT 1 FROM scheduled_jobs p
                         WHERE p.series_id = c.series_id AND p.session_id = c.session_id
                           AND p.status IN ('pending', 'claimed')
                     )
                   ORDER BY j.created_at DESC""",
                (session_id,),
            ).fetchall()
        return [dict(r) for r in rows]

    def revive_series(self, series_id: str, session_id: str) -> dict[str, Any] | None:
        """If an active/paused series has no pending fire, spawn its next future occurrence."""
        now = time.time()
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                ctrl = conn.execute(
                    "SELECT status FROM series_controls WHERE series_id = ? AND session_id = ?",
                    (series_id, session_id),
                ).fetchone()
                if ctrl is not None and ctrl["status"] == "cancelled":
                    conn.rollback()
                    return None
                has_open = conn.execute(
                    """SELECT job_id FROM scheduled_jobs
                       WHERE series_id = ? AND session_id = ? AND status IN ('pending', 'claimed')
                       LIMIT 1""",
                    (series_id, session_id),
                ).fetchone()
                if has_open is not None:
                    conn.rollback()
                    return None
                latest = conn.execute(
                    """SELECT * FROM scheduled_jobs
                       WHERE series_id = ? AND session_id = ?
                       ORDER BY fire_seq DESC, created_at DESC LIMIT 1""",
                    (series_id, session_id),
                ).fetchone()
                if latest is None:
                    conn.rollback()
                    return None
                cron_expr = latest["cron_expr"]
                interval_s = latest["interval_s"]
                if cron_expr:
                    cron_expr = validate_cron(str(cron_expr))
                    next_due = next_cron_time(cron_expr, after=now)
                elif interval_s is not None and float(interval_s) > 0:
                    next_due = now + float(interval_s)
                else:
                    conn.rollback()
                    return None
                meta = strip_fire_metadata(json.loads(latest["metadata_json"] or "{}"))
                fire_seq = int(latest["fire_seq"] or 0) + 1
                new_id = f"job_{uuid.uuid4().hex[:12]}"
                meta["fire_seq"] = fire_seq
                meta["revived_from"] = latest["job_id"]
                conn.execute(
                    """INSERT INTO scheduled_jobs(
                           job_id, session_id, prompt, due_at, status, result_json, metadata_json,
                           created_at, series_id, interval_s, cron_expr, predecessor_job_id, fire_seq
                       ) VALUES (?, ?, ?, ?, 'pending', '{}', ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        new_id, session_id, latest["prompt"], next_due, json.dumps(meta, default=str),
                        now, series_id, interval_s, cron_expr, latest["job_id"], fire_seq,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM scheduled_jobs WHERE job_id = ?", (new_id,)).fetchone()
                return dict(row) if row is not None else None
            except Exception:
                conn.rollback()
                raise

    def save_event_routine(self, routine_id: str, *, prompt: str = "", enabled: bool, completion: Any = None) -> None:
        """Bind a trusted owner-local event identity to a fixed scheduled prompt."""
        self.event_key(routine_id)
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        if enabled and (not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 16000):
            raise ValueError("An enabled routine requires a prompt of 1–16000 characters")
        meta = {"routine_revision": uuid.uuid4().hex}
        if completion is not None:
            meta["completion"] = normalize_completion(completion)
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """INSERT INTO event_routines(routine_id, prompt, metadata_json, enabled) VALUES (?, ?, ?, ?)
                   ON CONFLICT(routine_id) DO UPDATE SET prompt = excluded.prompt,
                   metadata_json = excluded.metadata_json, enabled = excluded.enabled""",
                (routine_id, prompt.strip() if enabled else "", json.dumps(meta), int(enabled)),
            )
            conn.execute(
                """UPDATE scheduled_jobs SET status = 'cancelled', completed_at = ?
                   WHERE status = 'pending' AND json_extract(metadata_json, '$.routine_id') = ?""",
                (time.time(), routine_id),
            )

    def admit_routine_event(self, routine_id: str, event_id: str, ensure_main_chat: Any) -> tuple[dict[str, Any], bool]:
        """Deduplicate before entering the normal scheduler. Event content never becomes prompt text."""
        self.event_key(routine_id)
        self.event_key(event_id)
        job_id = "job_evt_" + hashlib.sha256(f"{routine_id}/{event_id}".encode()).hexdigest()[:32]
        now = time.time()
        ensure_main_chat()
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            duplicate = conn.execute("SELECT * FROM scheduled_jobs WHERE job_id = ?", (job_id,)).fetchone()
            if duplicate is not None:
                return dict(duplicate), True
            routine = conn.execute("SELECT * FROM event_routines WHERE routine_id = ? AND enabled = 1", (routine_id,)).fetchone()
            if routine is None:
                raise ValueError("Routine is disabled or unknown")
            if conn.execute(
                """SELECT 1 FROM scheduled_jobs WHERE status IN ('pending', 'claimed')
                   AND json_extract(metadata_json, '$.routine_id') = ? LIMIT 1""", (routine_id,),
            ).fetchone() is not None:
                raise ValueError("Routine already has an outstanding run; retry after it settles")
            meta = {**json.loads(routine["metadata_json"]), "routine_id": routine_id, "event_id": event_id}
            insert_pending_job(conn, job_id, current(conn), routine["prompt"], now, meta, now, None, None)
            return dict(conn.execute("SELECT * FROM scheduled_jobs WHERE job_id = ?", (job_id,)).fetchone()), False

    def is_scheduled_start_allowed(self, job_id: str, run_id: str | None) -> bool:
        with self._db._lock, self._db.connect() as conn:
            return conn.execute(
                """SELECT 1 FROM scheduled_jobs j WHERE j.job_id = ? AND j.run_id = ? AND j.status = 'claimed'
                   AND (json_extract(j.metadata_json, '$.routine_id') IS NULL OR EXISTS (
                       SELECT 1 FROM event_routines r WHERE r.enabled = 1
                         AND r.routine_id = json_extract(j.metadata_json, '$.routine_id')
                         AND json_extract(r.metadata_json, '$.routine_revision') =
                             json_extract(j.metadata_json, '$.routine_revision')))""",
                (job_id, run_id),
            ).fetchone() is not None

    def office_presets(self) -> dict[str, Any]:
        with self._db._lock, self._db.connect() as conn:
            rows = conn.execute("SELECT id, document_json, active FROM office_presets ORDER BY id").fetchall()
            can_undo = conn.execute("SELECT 1 FROM office_preset_undo WHERE slot = 1").fetchone() is not None
        return {
            "active_id": next((row["id"] for row in rows if row["active"]), None),
            "can_undo_activation": can_undo,
            "presets": [{"id": row["id"], **json.loads(row["document_json"])} for row in rows],
        }

    def active_office_preset_id(self) -> str | None:
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute("SELECT id FROM office_presets WHERE active = 1").fetchone()
        return row["id"] if row is not None else None

    def office_preset(self, preset_id: str) -> dict[str, Any] | None:
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute("SELECT document_json FROM office_presets WHERE id = ?", (preset_id,)).fetchone()
        return json.loads(row["document_json"]) if row is not None else None

    def save_office_preset(self, preset_id: str, document: dict[str, Any], *, draft_only: bool = False) -> dict[str, Any]:
        from .office_presets import key, parse_preset

        key(preset_id)
        preset = parse_preset(document)
        encoded = json.dumps(preset, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 131072:
            raise ValueError("Office preset exceeds 128 KiB")
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            exists = conn.execute("SELECT active FROM office_presets WHERE id = ?", (preset_id,)).fetchone()
            if draft_only and exists is not None and exists["active"]:
                raise ValueError("Save under a new ID to draft changes to the active Office")
            if exists is None and conn.execute("SELECT COUNT(*) FROM office_presets").fetchone()[0] >= 32:
                raise ValueError("The Office supports up to 32 saved presets")
            conn.execute(
                "INSERT INTO office_presets(id, document_json) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET document_json = excluded.document_json",
                (preset_id, encoded),
            )
        return {"id": preset_id, **preset}

    def select_office_preset(self, preset_id: str | None) -> bool:
        from .office_presets import key

        if preset_id is not None:
            key(preset_id)
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if preset_id is not None and conn.execute(
                "SELECT 1 FROM office_presets WHERE id = ?", (preset_id,)
            ).fetchone() is None:
                return False
            current = conn.execute("SELECT id FROM office_presets WHERE active = 1").fetchone()
            current_id = current["id"] if current is not None else None
            if current_id == preset_id:
                return True
            conn.execute("INSERT OR REPLACE INTO office_preset_undo(slot, previous_id) VALUES (1, ?)", (current_id,))
            conn.execute("UPDATE office_presets SET active = 0 WHERE active = 1")
            if preset_id is not None:
                conn.execute("UPDATE office_presets SET active = 1 WHERE id = ?", (preset_id,))
        return True

    def undo_office_activation(self) -> dict[str, Any] | None:
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            previous = conn.execute("SELECT previous_id FROM office_preset_undo WHERE slot = 1").fetchone()
            if previous is None:
                return None
            conn.execute("UPDATE office_presets SET active = 0 WHERE active = 1")
            if previous["previous_id"] is not None:
                conn.execute("UPDATE office_presets SET active = 1 WHERE id = ?", (previous["previous_id"],))
            conn.execute("DELETE FROM office_preset_undo WHERE slot = 1")
            return {"active_id": previous["previous_id"]}
