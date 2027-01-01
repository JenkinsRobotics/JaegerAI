"""Standalone WAL SQLite Gateway store facade delegating to cohesive domain repositories."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any

from . import routine_history
from .awake import AwakeRepository
from .channel_agent_repo import ChannelAgentRepository
from .checkpoint_repo import CheckpointRepository
from .clarifications import Clarifications
from .dispatch import resolve_dispatch_session_id
from .event_journal_repo import EventJournalRepository
from .schedule_office_repo import ScheduleOfficeRepository
from .schedule_repo import ScheduleExecutionRepository, insert_pending_job
from .session_repo import SessionRepository
from .session_visibility import FULL_JOURNAL, SessionVisibility
from .store_db import (
    AGENT_SESSION_ID,
    MAIN_CHAT_SESSION_ID,
    TEST_LOG_SESSION_ID,
    RequestConflictError,
    StoreDatabase,
    _is_complete_result,
    _normalize_missed_runs,
    _result_json_is_complete,
)
from .workspace_index_repo import WorkspaceIndexRepository


class GatewayStore:
    """Durable WAL SQLite catalog for standalone Jaeger Gateway instances."""

    _SERIES_STATUSES = ScheduleOfficeRepository._SERIES_STATUSES

    def __init__(self, db_path: Path | str) -> None:
        self.bot_roster: Any = None
        self._db = StoreDatabase(db_path)
        self.db_path, self._lock = self._db.db_path, self._db._lock
        self._sessions = SessionRepository(self._db)
        self._workspace_index = WorkspaceIndexRepository(self._db)
        self._checkpoints = CheckpointRepository(self._db)
        self._events = EventJournalRepository(self._db)
        self.awake = AwakeRepository(self._db)
        self.clarifications = Clarifications(self._db)
        self._channels = ChannelAgentRepository(self._db)
        self._schedules = ScheduleExecutionRepository(self._db, owner=self)
        self._schedule_office = ScheduleOfficeRepository(self._db, self._events.create_approval)

    @property
    def _fts_ready(self) -> bool:
        return self._db._fts_ready

    @_fts_ready.setter
    def _fts_ready(self, value: bool) -> None:
        self._db._fts_ready = value

    @property
    def _files_fts_ready(self) -> bool:
        return self._db._files_fts_ready

    @_files_fts_ready.setter
    def _files_fts_ready(self, value: bool) -> None:
        self._db._files_fts_ready = value

    def _connect(self) -> AbstractContextManager[sqlite3.Connection]:
        return self._db.connect()

    def _init_db(self) -> None:
        self._db.init_db()

    def migrate_legacy_objectives(self, legacy_path: Path | str | None = None) -> int:
        return self._db.migrate_legacy_objectives(legacy_path)

    def index_directory(self, root: str, *, max_files: int = 2000, max_file_bytes: int = 262144) -> dict[str, Any]:
        return self._workspace_index.index_directory(root, max_files=max_files, max_file_bytes=max_file_bytes)

    def search_indexed_files(self, query: str, *, root: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
        return self._workspace_index.search_indexed_files(query, root=root, limit=limit)

    def create_scheduled_job(
        self, *, session_id: str, prompt: str, due_at: float | None = None,
        job_id: str | None = None, metadata: Mapping[str, Any] | None = None,
        recurrence: Mapping[str, Any] | None = None, depends_on: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        return self._schedule_office.create_scheduled_job(
            session_id=session_id, prompt=prompt, due_at=due_at, job_id=job_id,
            metadata=metadata, recurrence=recurrence, depends_on=depends_on,
        )

    def get_scheduled_job(self, job_id: str) -> dict[str, Any] | None:
        return self._schedule_office.get_scheduled_job(job_id)

    @staticmethod
    def _event_key(value: Any) -> str:
        return ScheduleOfficeRepository.event_key(value)

    def save_event_routine(self, routine_id: str, *, prompt: str = "", enabled: bool, completion: Any = None) -> None:
        self._schedule_office.save_event_routine(routine_id, prompt=prompt, enabled=enabled, completion=completion)

    def admit_routine_event(self, routine_id: str, event_id: str) -> tuple[dict[str, Any], bool]:
        return self._schedule_office.admit_routine_event(routine_id, event_id, self.main_chat_session)

    def is_scheduled_start_allowed(self, job_id: str, run_id: str | None) -> bool:
        return self._schedule_office.is_scheduled_start_allowed(job_id, run_id)

    def list_routines(self, session_id: str) -> list[dict[str, Any]]:
        return self._schedule_office.list_routines(session_id)

    def manage_routine(self, session_id: str, job_id: str, action: str, changes: dict[str, Any]) -> dict[str, Any]:
        return self._schedule_office.manage_routine(session_id, job_id, action, changes)

    def cancel_pending_job(self, job_id: str, session_id: str) -> dict[str, Any]:
        return self._schedule_office.cancel_pending_job(job_id, session_id)

    def list_scheduled_jobs(self, session_id: str | None = None, *, status: str | None = None) -> list[dict[str, Any]]:
        return self._schedule_office.list_scheduled_jobs(session_id, status=status)

    def list_series_jobs(self, series_id: str) -> list[dict[str, Any]]:
        return self._schedule_office.list_series_jobs(series_id)

    def set_series_status(self, series_id: str, session_id: str, status: str) -> dict[str, Any]:
        return self._schedule_office.set_series_status(series_id, session_id, status)

    def get_series_status(self, series_id: str, session_id: str) -> dict[str, Any] | None:
        return self._schedule_office.get_series_status(series_id, session_id)

    def list_orphaned_series(self, session_id: str) -> list[dict[str, Any]]:
        return self._schedule_office.list_orphaned_series(session_id)

    def revive_series(self, series_id: str, session_id: str) -> dict[str, Any] | None:
        return self._schedule_office.revive_series(series_id, session_id)

    def routine_runs(self, session_id: str, job_id: str, *, limit: int = 50) -> dict[str, Any] | None:
        return routine_history.routine_runs(self._db, session_id, job_id, limit=limit)

    def routine_health(self, session_id: str, keys: list[str]) -> dict[str, dict[str, Any]]:
        return routine_history.health_map(self._db, session_id, keys)

    def list_routine_incidents(self, session_id: str, *, state: str = "open", limit: int = 100) -> list[dict[str, Any]]:
        return routine_history.list_incidents(self._db, session_id, state=state, limit=limit)

    def close_routine_incident(self, session_id: str, incident_id: str, *, note: str = "") -> dict[str, Any] | None:
        return routine_history.close_incident(self._db, session_id, incident_id, note=note)

    def plan_routine_catch_up(
        self, *, now: float | None = None, session_id: str | None = None,
    ) -> list[dict[str, Any]]:
        return routine_history.plan_catch_up(self._db, now=now, sid=session_id)

    def routine_catch_up_status(self, session_id: str, *, now: float | None = None) -> dict[str, Any]:
        return routine_history.catch_up_status(self._db, session_id, now=now)

    def claim_due_job(
        self, *, now: float | None = None, on_delivery: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any] | None:
        return self._schedules.claim_due_job(now=now, on_delivery=on_delivery)

    def get_job_dependencies(self, job_id: str, session_id: str) -> dict[str, Any] | None:
        return self._schedules.get_job_dependencies(job_id, session_id)

    def _spawn_successor_locked(
        self, conn: sqlite3.Connection, job_row: sqlite3.Row | Mapping[str, Any], *, completed_at: float,
    ) -> dict[str, Any] | None:
        return self._schedules.spawn_successor_locked(conn, job_row, completed_at=completed_at)

    @staticmethod
    def _job_delivery_locked(
        conn: sqlite3.Connection, row: sqlite3.Row, status: str, result: Mapping[str, Any], now: float,
    ) -> dict[str, Any] | None:
        return ScheduleExecutionRepository.job_delivery_locked(conn, row, status, result, now)

    def _settle_job_locked(
        self, conn: sqlite3.Connection, row: sqlite3.Row, status: str, result: dict[str, Any],
        now: float, *, completion_checker: Callable | None = None, completed_at: float | None = None,
    ) -> dict[str, Any] | None:
        return self._schedules.settle_job_locked(
            conn, row, status, result, now, completion_checker=completion_checker, completed_at=completed_at,
        )

    def settle_scheduled_job(
        self, job_id: str, *, status: str, result: Mapping[str, Any] | None = None,
        completion_checker: Callable | None = None, on_delivery: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any] | None:
        return self._schedules.settle_scheduled_job(
            job_id, status=status, result=result, completion_checker=completion_checker, on_delivery=on_delivery,
        )

    def reconcile_claimed_jobs(
        self, *, completion_checker: Callable | None = None, boot: bool = True,
        on_delivery: Callable[[dict[str, Any]], None] | None = None,
    ) -> list[str]:
        return self._schedules.reconcile_claimed_jobs(
            completion_checker=completion_checker, boot=boot, on_delivery=on_delivery,
        )

    @staticmethod
    def _insert_pending_job(
        conn: sqlite3.Connection, jid: str, session_id: str, prompt: str, due_at: float,
        meta: dict[str, Any], now: float, series_id: str | None, interval_s: float | None,
        cron_expr: str | None = None,
    ) -> None:
        insert_pending_job(conn, jid, session_id, prompt, due_at, meta, now, series_id, interval_s, cron_expr)

    @staticmethod
    def _normalize_script_spec(script: Mapping[str, Any]) -> dict[str, Any]:
        return ScheduleOfficeRepository.normalize_script_spec(script)

    def propose_scheduled_job(
        self, session_id: str, *, prompt: str, due_at: Any = None, interval_s: float | None = None,
        cron_expr: str | None = None, completion: Mapping[str, Any] | None = None,
        missed_runs: Mapping[str, Any] | None = None, script: Mapping[str, Any] | None = None,
        scheduled_workspace: str = "",
    ) -> dict[str, Any]:
        return self._schedule_office.propose_scheduled_job(
            session_id, prompt=prompt, due_at=due_at, interval_s=interval_s,
            cron_expr=cron_expr, completion=completion, missed_runs=missed_runs, script=script,
            scheduled_workspace=scheduled_workspace,
        )

    # ── Sessions & Transcript Messages ──────────────────────────────────────

    def create_session(
        self, *, title: str = "New Session", workspace: str = "",
        metadata: Mapping[str, Any] | None = None, session_id: str | None = None,
    ) -> dict[str, Any]:
        return self._sessions.create_session(title=title, workspace=workspace, metadata=metadata, session_id=session_id)

    @property
    def dispatch_id(self) -> str:
        from .dispatch import current
        with self._connect() as conn:
            return current(conn)

    def main_chat_session(self) -> dict[str, Any]:
        return self._sessions.main_chat_session()

    def test_log_session(self) -> dict[str, Any]:
        return self._sessions.test_log_session()

    def agent_session(self) -> dict[str, Any]:
        return self._sessions.agent_session()

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        return self._sessions.get_session(session_id)

    def patch_session_metadata(self, session_id: str, patch: Mapping[str, Any]) -> bool:
        """Atomically merge non-secret runtime metadata (e.g. last_turn_execution) into sessions.metadata_json."""
        if not session_id or not patch:
            return False
        payload = json.dumps(dict(patch), default=str)
        with self._lock, self._db.connect() as conn:
            cursor = conn.execute(
                "UPDATE sessions SET metadata_json = json_patch(coalesce(metadata_json, '{}'), ?) WHERE session_id = ?",
                (payload, session_id),
            )
            return cursor.rowcount == 1

    def update_session_preferences(
        self, session_id: str, *, model: str | None, workspace: str | None,
        pinned: bool | None = None, unread: bool | None = None, model_effort: str = "",
        worker_pair: Mapping[str, Any] | None = None,
        title: str | None = None, archived: bool | None = None, expected_revision: int | None = None,
    ) -> bool:
        """Commit one revision with all sidebar edits, clearing stale active_task atomically on workspace switch."""
        changes = {"model": model, "pinned": pinned, "unread": unread, "archived": archived}
        fields: dict[str, Any] = {key: value for key, value in changes.items() if value is not None}
        if model is not None:
            fields["model_effort"] = model_effort or None
            fields["worker_pair"] = {"effort": None, **worker_pair} if model and worker_pair else None
        patch = json.dumps(fields)
        updated_at = time.time() if title is not None or archived is not None else None
        with self._lock, self._db.connect() as conn:
            cursor = conn.execute(
                """UPDATE sessions SET
                   metadata_json=CASE
                     WHEN ? IS NOT NULL AND coalesce(workspace, '') != ? THEN
                       json_set(
                         json_remove(json_patch(metadata_json, ?), '$.active_task'),
                         '$.session_revision', coalesce(json_extract(metadata_json, '$.session_revision'), 1) + 1,
                         '$.active_task_revision', coalesce(json_extract(metadata_json, '$.active_task_revision'), 0) + 1
                       )
                     ELSE
                       json_set(
                         json_patch(metadata_json, ?),
                         '$.session_revision', coalesce(json_extract(metadata_json, '$.session_revision'), 1) + 1
                       )
                   END,
                   workspace=coalesce(?, workspace),
                   title=coalesce(?, title),
                   updated_at=coalesce(?, updated_at),
                   status=CASE WHEN ? = 1 THEN 'archived'
                               WHEN ? = 0 AND status='archived' THEN 'idle' ELSE status END
                   WHERE session_id=? AND (? IS NULL OR coalesce(json_extract(metadata_json, '$.session_revision'), 1)=?)""",
                (
                    workspace, workspace, patch, patch,
                    workspace, title, updated_at, archived, archived,
                    session_id, expected_revision, expected_revision,
                ),
            )
            return cursor.rowcount == 1

    def get_active_task(self, session_id: str) -> dict[str, Any] | None:
        """Return persisted session task-continuity hint (never permissions, grants, or cached instructions)."""
        sess = self.get_session(session_id)
        if sess is None:
            return None
        meta = sess.get("metadata") if isinstance(sess.get("metadata"), Mapping) else {}
        raw = meta.get("active_task")
        if not isinstance(raw, Mapping) or str(raw.get("status") or "active") != "active":
            return None
        return {
            "task_id": str(raw.get("task_id") or ""),
            "domain": str(raw.get("domain") or ""),
            "workspace": str(raw.get("workspace") or ""),
            "originating_request_id": str(raw.get("originating_request_id") or ""),
            "originating_message_id": int(raw.get("originating_message_id") or 0),
            "status": str(raw.get("status") or "active"),
            "updated_at": float(raw.get("updated_at") or 0.0),
            "task_revision": int(meta.get("active_task_revision") or 0),
        }

    def set_active_task(
        self,
        session_id: str,
        task: Mapping[str, Any],
        *,
        expected_task_revision: int | None = None,
        expected_workspace: str | None = None,
    ) -> tuple[bool, int]:
        """Atomically persist minimal task-continuity state with CAS revision & optional workspace checks."""
        clean = {
            "task_id": str(task.get("task_id") or "").strip(),
            "domain": str(task.get("domain") or "").strip(),
            "workspace": str(task.get("workspace") or ""),
            "originating_request_id": str(task.get("originating_request_id") or ""),
            "originating_message_id": int(task.get("originating_message_id") or 0),
            "status": str(task.get("status") or "active"),
            "updated_at": float(task.get("updated_at") or time.time()),
        }
        if not clean["task_id"] or not clean["domain"]:
            return False, 0
        with self._lock, self._db.connect() as conn:
            row = conn.execute(
                "SELECT workspace, metadata_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return False, 0
            cur_ws = str(row["workspace"] or "")
            meta = json.loads(row["metadata_json"] or "{}")
            cur_rev = int(meta.get("active_task_revision") or 0)
            if expected_task_revision is not None and cur_rev != int(expected_task_revision):
                return False, cur_rev
            if expected_workspace is not None and cur_ws != str(expected_workspace):
                return False, cur_rev
            next_rev = cur_rev + 1
            meta["active_task"] = clean
            meta["active_task_revision"] = next_rev
            conn.execute(
                "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                (json.dumps(meta), session_id),
            )
            return True, next_rev

    def clear_active_task(
        self,
        session_id: str,
        *,
        expected_task_id: str | None = None,
        expected_task_revision: int | None = None,
    ) -> bool:
        """Atomically clear session task continuity, rejecting stale late-worker clears."""
        with self._lock, self._db.connect() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return False
            meta = json.loads(row["metadata_json"] or "{}")
            cur_rev = int(meta.get("active_task_revision") or 0)
            existing = meta.get("active_task")
            if expected_task_revision is not None and cur_rev != int(expected_task_revision):
                return False
            if expected_task_id is not None:
                cur_id = str(existing.get("task_id") or "") if isinstance(existing, Mapping) else ""
                if cur_id != str(expected_task_id):
                    return False
            if "active_task" not in meta:
                return expected_task_id is None
            meta.pop("active_task", None)
            meta["active_task_revision"] = cur_rev + 1
            conn.execute(
                "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                (json.dumps(meta), session_id),
            )
            return True

    def rename_session(self, session_id: str, title: str) -> dict[str, Any] | None:
        return self._sessions.rename_session(session_id, title)

    def inactive_session_ids(self, ids: list[str]) -> set[str]:
        return self._sessions.inactive_session_ids(ids)

    def list_sessions(self, *, limit: int = 50, visibility: SessionVisibility = FULL_JOURNAL) -> list[dict[str, Any]]:
        return self._sessions.list_sessions(limit=limit, visibility=visibility)

    def list_sessions_with_counts(
        self, *, limit: int = 200, offset: int = 0, search: str = "",
        include_archived: bool = True, include_external: bool = True, visibility: SessionVisibility = FULL_JOURNAL,
    ) -> list[dict[str, Any]]:
        return self._sessions.list_sessions_with_counts(
            limit=limit, offset=offset, search=search,
            include_archived=include_archived, include_external=include_external, visibility=visibility,
        )

    def history_page(
        self,
        session_id: str,
        *,
        limit: int = 100,
        offset: int = 0,
        order: str = "latest",
        before_id: int | None = None,
        around_id: int | None = None,
        **options: Any,
    ) -> dict[str, Any]:
        return self._sessions.history_page(
            session_id,
            limit=limit,
            offset=offset,
            order=order,
            before_id=before_id,
            around_id=around_id,
            **options,
        )

    def delete_session(self, session_id: str) -> bool:
        return self._sessions.delete_session(session_id)

    def prune_abandoned_sessions(
        self, *, max_empty_age_s: float = 3600.0, max_oneshot_job_age_s: float = 7 * 86400.0,
    ) -> list[str]:
        return self._sessions.prune_abandoned_sessions(
            max_empty_age_s=max_empty_age_s, max_oneshot_job_age_s=max_oneshot_job_age_s,
        )

    def auto_archive_sessions(
        self, *, idle_days: float | None = None, now: float | None = None,
    ) -> list[str]:
        from .session_listing_policy import auto_archive_sessions as _run_auto_archive

        return _run_auto_archive(self, idle_days=idle_days, now=now)

    def set_session_status(self, session_id: str, status: str) -> None:
        self._sessions.set_session_status(session_id, status)

    def append_message(
        self, session_id: str, role: str, content: str, *, metadata: Mapping[str, Any] | None = None,
        handoff_target: tuple[float, str] | None = None,
    ) -> int:
        return self._sessions.append_message(
            session_id, role, content, metadata=metadata, handoff_target=handoff_target,
        )

    def list_chat_topics(
        self, query: str = "", *, limit: int = 100, include_external: bool = True, visibility: SessionVisibility = FULL_JOURNAL,
    ) -> list[dict[str, Any]]:
        return self._sessions.list_chat_topics(
            query, limit=limit, include_external=include_external, visibility=visibility,
        )

    def search_messages(
        self, query: str, *, session_id: str | None = None, limit: int = 15, include_external: bool = False,
        include_archived: bool = True, visibility: SessionVisibility = FULL_JOURNAL,
    ) -> list[dict[str, Any]]:
        return self._sessions.search_messages(
            query, session_id=session_id, limit=limit, include_external=include_external,
            include_archived=include_archived, visibility=visibility,
        )

    def list_messages(
        self, session_id: str | None, *, limit: int = 200, latest: bool = False,
        before_id: int | None = None, after_id: int | None = None,
        include_presentation: bool = False, exclude_internal: bool = False,
        visibility: SessionVisibility = FULL_JOURNAL,
    ) -> list[dict[str, Any]]:
        return self._sessions.list_messages(
            session_id, limit=limit, latest=latest, before_id=before_id, after_id=after_id,
            include_presentation=include_presentation, exclude_internal=exclude_internal, visibility=visibility,
        )

    # ── Office Presets ──────────────────────────────────────────────────────

    def office_presets(self) -> dict[str, Any]:
        return self._schedule_office.office_presets()

    def active_office_preset_id(self) -> str | None:
        return self._schedule_office.active_office_preset_id()

    def office_preset(self, preset_id: str) -> dict[str, Any] | None:
        return self._schedule_office.office_preset(preset_id)

    def save_office_preset(self, preset_id: str, document: dict[str, Any], *, draft_only: bool = False) -> dict[str, Any]:
        return self._schedule_office.save_office_preset(preset_id, document, draft_only=draft_only)

    def select_office_preset(self, preset_id: str | None) -> bool:
        return self._schedule_office.select_office_preset(preset_id)

    def undo_office_activation(self) -> dict[str, Any] | None:
        return self._schedule_office.undo_office_activation()

    # ── Checkpoints & Context Boundary ──────────────────────────────────────
    @staticmethod
    def _extract_topic_bullets(
        conn: sqlite3.Connection, session_id: str, *, after_id: int, upto_id: int, max_items: int = 6,
    ) -> list[str]:
        return CheckpointRepository.extract_topic_bullets(conn, session_id, after_id=after_id, upto_id=upto_id, max_items=max_items)

    @staticmethod
    def _merge_rolling_digest(existing: Any, additions: Sequence[str], *, cap: int = 8) -> list[str]:
        return CheckpointRepository.merge_rolling_digest(existing, additions, cap=cap)

    def get_session_checkpoints(self, session_id: str) -> dict[str, Any]:
        return self._checkpoints.get_session_checkpoints(session_id)

    def save_session_checkpoints(self, session_id: str, *, checkpoints: list[dict[str, Any]], active_project: str = "") -> dict[str, Any]:
        return self._checkpoints.save_session_checkpoints(session_id, checkpoints=checkpoints, active_project=active_project)

    def toggle_checkpoint_pin(
        self, session_id: str, *, message_id: int, title: str = "", project: str = "", summary: str = "", pinned: bool | None = None,
    ) -> dict[str, Any]:
        return self._checkpoints.toggle_checkpoint_pin(
            session_id, message_id=message_id, title=title, project=project, summary=summary, pinned=pinned,
        )

    def reset_session_context(
        self, session_id: str, *, reason: str = "owner_requested",
        runtime_signature: Mapping[str, Any] | None = None, upto_id: int | None = None,
    ) -> dict[str, Any]:
        return self._checkpoints.reset_session_context(session_id, reason=reason, runtime_signature=runtime_signature, upto_id=upto_id)

    def sync_single_thread_context(
        self, session_id: str, *, runtime_signature: Mapping[str, Any],
        idle_gap_s: float = 14400.0, current_prompt: str | None = None, legacy_rollover_threshold: int = 24,
    ) -> dict[str, Any]:
        return self._checkpoints.sync_single_thread_context(
            session_id, runtime_signature=runtime_signature, idle_gap_s=idle_gap_s,
            current_prompt=current_prompt, legacy_rollover_threshold=legacy_rollover_threshold,
        )

    def get_rolling_digest(self, session_id: str) -> list[str]:
        return self._checkpoints.get_rolling_digest(session_id)

    def get_context_reset_after_id(self, session_id: str) -> int:
        return self._checkpoints.get_context_reset_after_id(session_id)

    def count_messages_since_reset(self, session_id: str) -> dict[str, int]:
        return self._checkpoints.count_messages_since_reset(session_id)

    # ── Requests, Approvals, Notifications & Health ─────────────────────────

    @staticmethod
    def fingerprint(prompt: str, extra: Mapping[str, Any] | None = None) -> str:
        return EventJournalRepository.fingerprint(prompt, extra)

    def list_chat_work(self, session_id: str, *, limit: int = 30) -> list[dict[str, Any]]:
        return self._events.list_chat_work(session_id, limit=limit)

    def tool_usage(self, *, profile: str, since: float) -> list[dict[str, Any]]:
        return self._events.tool_usage(profile=profile, since=since)

    def get_request(self, request_id: str) -> dict[str, Any] | None:
        return self._events.get_request(request_id)

    def list_requests(
        self, *, session_id: str | None = None, status: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        return self._events.list_requests(session_id=session_id, status=status, limit=limit)

    def save_openai_response(
        self,
        *,
        response_id: str,
        session_id: str,
        model: str,
        status: str,
        payload: Mapping[str, Any],
        previous_response_id: str | None = None,
    ) -> dict[str, Any]:
        return self._events.save_openai_response(
            response_id=response_id,
            session_id=session_id,
            model=model,
            status=status,
            payload=payload,
            previous_response_id=previous_response_id,
        )

    def get_openai_response(self, response_id: str) -> dict[str, Any] | None:
        return self._events.get_openai_response(response_id)

    def list_openai_responses(self, *, session_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        return self._events.list_openai_responses(session_id=session_id, limit=limit)

    def delete_openai_response(self, response_id: str) -> bool:
        return self._events.delete_openai_response(response_id)

    def find_dispatch_receipt(self, session_id: str, request_id: str) -> dict[str, Any] | None:
        return self._events.find_dispatch_receipt(session_id, request_id)

    def admit_request(
        self, session_id: str, prompt: str, *, request_id: str | None = None, extra: Mapping[str, Any] | None = None,
        journal_eligible: bool = True,
    ) -> tuple[dict[str, Any], bool]:
        return self._events.admit_request(
            session_id, prompt, request_id=request_id, extra=extra, journal_eligible=journal_eligible,
        )

    def recover_interrupted_runs(self) -> list[dict[str, Any]]:
        return self._events.recover_interrupted_runs()
        self.clarifications.recover()

    def reconcile_stale_requests(self, *, max_age_s: float = 600.0) -> list[str]:
        return self._events.reconcile_stale_requests(max_age_s=max_age_s)

    def save_tool_receipt(self, request_id: str, receipt: Mapping[str, Any]) -> None:
        self._events.save_tool_receipt(request_id, receipt)

    def settle_request(
        self, request_id: str, status: str, result: Mapping[str, Any], *, journal_excluded: bool = False,
    ) -> None:
        self._events.settle_request(request_id, status, result, journal_excluded=journal_excluded)

    def record_acp_dispatch(self, request_id: str, receipt: Mapping[str, Any]) -> None:
        self._events.record_acp_dispatch(request_id, receipt)

    def acp_continuation(self, session_id: str, agent_id: str) -> dict[str, Any] | None:
        return self._events.acp_continuation(session_id, agent_id)

    def review_acp_dispatch(self, session_id: str, agent_id: str, request_id: str) -> bool:
        return self._events.review_acp_dispatch(session_id, agent_id, request_id)

    def health_check(self, *, deep_integrity: bool = True) -> dict[str, Any]:
        return self._events.health_check(deep_integrity=deep_integrity)

    def email_preferences(self) -> dict[str, Any]:
        return self._events.email_preferences()

    def save_email_preferences(self, recipient: str, responses: bool, tasks: bool) -> None:
        self._events.save_email_preferences(recipient, responses, tasks)

    def stage_notification_emails(self, hub) -> None:
        self._events.stage_notification_emails(hub)

    def create_approval(
        self, session_id: str, tool_name: str, prompt: str, *, execution_generation: int = 1,
    ) -> dict[str, Any]:
        return self._events.create_approval(
            session_id, tool_name, prompt, execution_generation=execution_generation,
        )

    def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        return self._events.get_approval(approval_id)

    def bind_generation_hub(self, hub: Any) -> None:
        """Attach the session event hub used to fence approvals against live generations."""
        self._events.bind_generation_hub(hub)

    def resolve_approval(
        self,
        approval_id: str,
        *,
        decision: str,
        note: str = "",
        allow_schedule_approval: bool = False,
        expected_generation: int | None = None,
    ) -> dict[str, Any] | None:
        return self._events.resolve_approval(
            approval_id,
            decision=decision,
            note=note,
            allow_schedule_approval=allow_schedule_approval,
            expected_generation=expected_generation,
        )

    def list_pending_approvals(self, *, session_id: str | None = None) -> list[dict[str, Any]]:
        return self._events.list_pending_approvals(session_id=session_id)

    def list_resolved_approvals(
        self, *, status: str | None = "approved", limit: int = 500,
    ) -> list[dict[str, Any]]:
        return self._events.list_resolved_approvals(status=status, limit=limit)

    # ── External Channels & Agent-to-Agent Bus ──────────────────────────────

    @staticmethod
    def _bounded_channel_string(value: Any, field: str, max_len: int) -> str:
        return ChannelAgentRepository.bounded_channel_string(value, field, max_len)

    def external_channel_destination(self, session_id: str) -> tuple[str, str] | None:
        return self._channels.external_channel_destination(session_id)

    def ingest_channel_message(
        self, channel: str, external_thread_id: str, external_message_id: str, sender: str, body: str,
        *, auto_reply_requested: bool = False,
    ) -> dict[str, Any]:
        return self._channels.ingest_channel_message(channel, external_thread_id, external_message_id, sender, body,
                                                     auto_reply_requested=auto_reply_requested)

    def send_agent_message(
        self, *, from_agent: str, to_agent: str, body: str, kind: str = "notice",
        subject: str = "", metadata: dict[str, Any] | None = None, reply_to: str | None = None,
    ) -> dict[str, Any]:
        return self._channels.send_agent_message(
            from_agent=from_agent, to_agent=to_agent, body=body, kind=kind,
            subject=subject, metadata=metadata, reply_to=reply_to,
        )

    def list_agent_messages(
        self, *, to_agent: str | None = None, from_agent: str | None = None,
        status: str | None = None, kind: str | None = None, limit: int = 50,
    ) -> list[dict[str, Any]]:
        return self._channels.list_agent_messages(
            to_agent=to_agent, from_agent=from_agent, status=status, kind=kind, limit=limit,
        )

    def count_unread_agent_messages(self, to_agent: str = "jaeger") -> int:
        return self._channels.count_unread_agent_messages(to_agent)

    def office_message_presence(self, roster_ids: set[str], now: float) -> dict[str, Any]:
        return self._channels.office_message_presence(roster_ids, now)

    def ack_agent_message(
        self, message_id: str, *, acked_by: str = "jaeger", reply_body: str = "",
    ) -> dict[str, Any] | None:
        return self._channels.ack_agent_message(message_id, acked_by=acked_by, reply_body=reply_body)


__all__ = [
    "AGENT_SESSION_ID",
    "MAIN_CHAT_SESSION_ID",
    "TEST_LOG_SESSION_ID",
    "GatewayStore",
    "RequestConflictError",
    "_is_complete_result",
    "_normalize_missed_runs",
    "_result_json_is_complete",
    "resolve_dispatch_session_id",
]
