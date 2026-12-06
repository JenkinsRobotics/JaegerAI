"""Standalone WAL SQLite Gateway store for sessions, transcripts, FTS5 search,
idempotent requests, approvals & scheduled jobs (one-shot, dependencies, and fixed-delay recurrence)."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Mapping

from jaeger_authority import redact_object, redact_text
from jaeger_contracts.completion import normalize_completion
from jaeger_orchestration import next_cron_time, validate_cron

from .stream import restore_saved_presentation
from .work_review import SCHEMA as WORK_REVIEW_SCHEMA

MAIN_CHAT_SESSION_ID = "sess_jaeger_chat"
TEST_LOG_SESSION_ID = "sess_jaeger_test"
AGENT_SESSION_ID = "sess_jaeger_agents"

# Bounds for inbound external-channel identifiers and payloads.
_CHANNEL_ID_MAX = 128
_EXTERNAL_ID_MAX = 256
_SENDER_MAX = 256
_CHANNEL_BODY_MAX = 20_000
_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_]{2,}")


def _is_complete_result(result: Mapping[str, Any] | None) -> bool:
    """True only for an unambiguous ``complete`` verdict."""
    if not result or result.get("verdict") != "complete":
        return False
    return result.get("ok") is not False and not any(
        bool(result.get(flag))
        for flag in ("error", "estop", "estop_active", "interrupted", "uncertain", "needs_owner", "blocked", "yielded")
    )


def _result_json_is_complete(result_json: Any) -> bool:
    """Canonical completion predicate over a persisted ``result_json`` payload."""
    try:
        parsed = json.loads(result_json) if isinstance(result_json, str) else None
    except (TypeError, ValueError):
        return False
    if not isinstance(parsed, Mapping):
        return False
    return _is_complete_result(parsed)


def _normalize_missed_runs(value: Any, *, cron_expr: str | None) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("missed_runs must be an object")
    mode = value.get("mode")
    if mode == "run_once" and set(value) == {"mode"}:
        return {"mode": mode}
    if mode == "skip" and set(value) == {"mode", "grace_seconds"}:
        grace = value["grace_seconds"]
        if type(grace) in (float, int) and 1 <= grace <= 86400:
            return {"mode": mode, "grace_seconds": float(grace)}
    if mode == "catch_up" and set(value) == {"mode", "max_runs"} and cron_expr:
        cap = value["max_runs"]
        if type(cap) is int and 1 <= cap <= 5:
            return {"mode": mode, "max_runs": cap}
    raise ValueError("Use run_once, skip with 1–86400 grace_seconds, or cron catch_up with 1–5 max_runs")


class RequestConflictError(ValueError):
    """Raised when an existing request_id is replayed with a different input fingerprint."""


class GatewayStore:
    """Durable WAL SQLite catalog for standalone Jaeger Gateway instances."""

    _SERIES_STATUSES = ("active", "paused", "cancelled")

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._fts_ready = False
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.create_function(
                "result_json_is_complete", 1, _result_json_is_complete, deterministic=True
            )
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(WORK_REVIEW_SCHEMA)
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS office_presets (
                    id TEXT PRIMARY KEY,
                    document_json TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 0 CHECK(active IN (0, 1))
                );
                CREATE UNIQUE INDEX IF NOT EXISTS office_one_active_preset
                    ON office_presets(active) WHERE active = 1;
                CREATE TABLE IF NOT EXISTS office_preset_undo (
                    slot INTEGER PRIMARY KEY CHECK(slot = 1),
                    previous_id TEXT REFERENCES office_presets(id)
                );
                CREATE TABLE IF NOT EXISTS event_routines (
                    routine_id TEXT PRIMARY KEY,
                    prompt TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    enabled INTEGER NOT NULL CHECK(enabled IN (0, 1))
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    workspace TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'idle',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS requests (
                    request_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS approvals (
                    approval_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    decision TEXT,
                    note TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    resolved_at REAL,
                    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS scheduled_jobs (
                    job_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    due_at REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    run_id TEXT,
                    result_json TEXT NOT NULL DEFAULT '{}',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    claimed_at REAL,
                    completed_at REAL,
                    series_id TEXT,
                    interval_s REAL,
                    cron_expr TEXT,
                    predecessor_job_id TEXT,
                    fire_seq INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_due
                    ON scheduled_jobs(status, due_at);
                CREATE INDEX IF NOT EXISTS idx_messages_session_role_id
                    ON messages(session_id, role, id DESC);
                CREATE INDEX IF NOT EXISTS idx_messages_session_req
                    ON messages(session_id, json_extract(metadata_json, '$.request_id'));
                CREATE INDEX IF NOT EXISTS idx_requests_session_updated
                    ON requests(session_id, updated_at DESC);
                CREATE TABLE IF NOT EXISTS email_preferences (
                    id INTEGER PRIMARY KEY CHECK(id=1), recipient TEXT NOT NULL,
                    responses INTEGER NOT NULL, tasks INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS notification_events (
                    event TEXT PRIMARY KEY, recipient TEXT NOT NULL, label TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS email_response_complete AFTER UPDATE OF status ON requests
                WHEN NEW.status='completed' AND OLD.status != NEW.status
                BEGIN
                    INSERT OR IGNORE INTO notification_events SELECT 'run:'||NEW.request_id, recipient,
                        'Jaeger finished a response.' FROM email_preferences WHERE responses=1;
                END;
                CREATE TRIGGER IF NOT EXISTS email_task_complete AFTER UPDATE OF status ON scheduled_jobs
                WHEN NEW.status IN ('done','failed') AND OLD.status != NEW.status
                BEGIN
                    INSERT OR IGNORE INTO notification_events SELECT 'job:'||NEW.job_id, recipient,
                        'Jaeger scheduled task status: '||NEW.status FROM email_preferences WHERE tasks=1;
                END;
                CREATE TABLE IF NOT EXISTS series_controls (
                    series_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active',
                    updated_at REAL NOT NULL,
                    PRIMARY KEY (series_id, session_id)
                );
                CREATE TABLE IF NOT EXISTS job_dependencies (
                    child_job_id TEXT NOT NULL,
                    parent_job_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (child_job_id, parent_job_id),
                    FOREIGN KEY(child_job_id) REFERENCES scheduled_jobs(job_id) ON DELETE CASCADE,
                    FOREIGN KEY(parent_job_id) REFERENCES scheduled_jobs(job_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_job_dependencies_parent
                    ON job_dependencies(parent_job_id);
                CREATE TABLE IF NOT EXISTS external_channel_threads (
                    channel TEXT NOT NULL,
                    external_thread_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (channel, external_thread_id),
                    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS external_channel_messages (
                    channel TEXT NOT NULL,
                    external_thread_id TEXT NOT NULL,
                    external_message_id TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    message_row_id INTEGER NOT NULL,
                    sender TEXT NOT NULL,
                    content_digest TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    PRIMARY KEY (channel, external_thread_id, external_message_id),
                    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE,
                    FOREIGN KEY(message_row_id) REFERENCES messages(id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_external_channel_messages_session
                    ON external_channel_messages(session_id, message_row_id);
                CREATE TABLE IF NOT EXISTS agent_messages (
                    message_id TEXT PRIMARY KEY,
                    from_agent TEXT NOT NULL,
                    to_agent TEXT NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'notice',
                    subject TEXT NOT NULL DEFAULT '',
                    body TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'unread',
                    reply_to TEXT,
                    reply_body TEXT NOT NULL DEFAULT '',
                    acked_by TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL,
                    acked_at REAL
                );
                CREATE INDEX IF NOT EXISTS idx_agent_messages_to_status
                    ON agent_messages(to_agent, status, created_at);
                """
            )
            existing_cols = {row["name"] for row in conn.execute("PRAGMA table_info(scheduled_jobs)")}
            for col_name, col_decl in (
                ("series_id", "TEXT"),
                ("interval_s", "REAL"),
                ("cron_expr", "TEXT"),
                ("predecessor_job_id", "TEXT"),
                ("fire_seq", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE scheduled_jobs ADD COLUMN {col_name} {col_decl}")
            conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_scheduled_jobs_series_predecessor
                    ON scheduled_jobs(series_id, predecessor_job_id)
                    WHERE series_id IS NOT NULL AND predecessor_job_id IS NOT NULL
                """
            )
            # SQLite FTS5 cross-session transcript search index (Hermes session_search parity).
            try:
                fts_exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='messages_fts'"
                ).fetchone()
                conn.executescript(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                        content,
                        content='messages',
                        content_rowid='id'
                    );
                    CREATE TRIGGER IF NOT EXISTS messages_fts_ai AFTER INSERT ON messages BEGIN
                        INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content);
                    END;
                    CREATE TRIGGER IF NOT EXISTS messages_fts_ad AFTER DELETE ON messages BEGIN
                        INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.id, old.content);
                    END;
                    CREATE TRIGGER IF NOT EXISTS messages_fts_au AFTER UPDATE OF content ON messages BEGIN
                        INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.id, old.content);
                        INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content);
                    END;
                    """
                )
                if fts_exists is None:
                    conn.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
                self._fts_ready = True
            except sqlite3.OperationalError:
                self._fts_ready = False
            # Workspace file index (FTS5) for retrieval over indexed directory roots.
            try:
                fts_files_exists = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='files_fts'"
                ).fetchone()
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS indexed_files(
                        path TEXT PRIMARY KEY,
                        root TEXT NOT NULL,
                        size INTEGER NOT NULL,
                        mtime REAL NOT NULL,
                        indexed_at REAL NOT NULL,
                        content TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_indexed_files_root ON indexed_files(root);
                    CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
                        content,
                        content='indexed_files',
                        content_rowid='rowid'
                    );
                    CREATE TRIGGER IF NOT EXISTS files_fts_ai AFTER INSERT ON indexed_files BEGIN
                        INSERT INTO files_fts(rowid, content) VALUES (new.rowid, new.content);
                    END;
                    CREATE TRIGGER IF NOT EXISTS files_fts_ad AFTER DELETE ON indexed_files BEGIN
                        INSERT INTO files_fts(files_fts, rowid, content) VALUES ('delete', old.rowid, old.content);
                    END;
                    """
                )
                if fts_files_exists is None:
                    conn.execute("INSERT INTO files_fts(files_fts) VALUES ('rebuild')")
                self._files_fts_ready = True
            except sqlite3.OperationalError:
                self._files_fts_ready = False

    _SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".idea", ".vscode", "dist", "build"}

    def index_directory(
        self,
        root: str,
        *,
        max_files: int = 2000,
        max_file_bytes: int = 262144,
    ) -> dict[str, Any]:
        """Index a bounded directory tree into the FTS5 workspace index.

        Walks ``root`` (skipping VCS/build dirs), reads text files up to
        ``max_file_bytes``, upserts them into ``indexed_files``, and removes
        stale rows for files that no longer exist. Returns counts.
        """
        import os
        import time

        root_abs = os.path.abspath(root)
        if not os.path.isdir(root_abs):
            raise FileNotFoundError(f"not a directory: {root_abs}")
        cap_files = max(1, min(int(max_files), 20000))
        cap_bytes = max(1024, int(max_file_bytes))
        now = time.time()
        indexed = 0
        skipped = 0
        seen: set[str] = set()
        # Walk & read files OUTSIDE self._lock so indexing never stalls the Gateway event loop.
        with self._lock, self._connect() as conn:
            existing_meta: dict[str, tuple[int, float]] = {
                row[0]: (int(row[1]), float(row[2]))
                for row in conn.execute(
                    "SELECT path, size, mtime FROM indexed_files WHERE root = ?", (root_abs,)
                ).fetchall()
            }

        pending: list[tuple[str, str, int, float, float, str]] = []
        unchanged = 0
        for dirpath, dirnames, filenames in os.walk(root_abs):
            dirnames[:] = [d for d in dirnames if d not in self._SKIP_DIRS]
            for name in filenames:
                if indexed + unchanged >= cap_files:
                    break
                path = os.path.join(dirpath, name)
                try:
                    st = os.stat(path)
                except OSError:
                    skipped += 1
                    continue
                if not os.path.isfile(path) or st.st_size > cap_bytes:
                    skipped += 1
                    continue
                seen.add(path)
                prev = existing_meta.get(path)
                if prev is not None and prev[0] == st.st_size and abs(prev[1] - st.st_mtime) < 1e-6:
                    unchanged += 1
                    continue
                try:
                    with open(path, "rb") as fh:
                        raw = fh.read(cap_bytes + 1)
                    content = raw.decode("utf-8", errors="replace")
                except OSError:
                    skipped += 1
                    continue
                pending.append((path, root_abs, st.st_size, st.st_mtime, now, content))
                indexed += 1
                if len(pending) >= 50:
                    with self._lock, self._connect() as conn:
                        conn.executemany(
                            """INSERT OR REPLACE INTO indexed_files
                               (path, root, size, mtime, indexed_at, content)
                               VALUES (?, ?, ?, ?, ?, ?)""",
                            pending,
                        )
                    pending.clear()
            if indexed + unchanged >= cap_files:
                break

        stale_paths = [p for p in existing_meta if p not in seen]
        if pending or stale_paths:
            with self._lock, self._connect() as conn:
                if pending:
                    conn.executemany(
                        """INSERT OR REPLACE INTO indexed_files
                           (path, root, size, mtime, indexed_at, content)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        pending,
                    )
                if stale_paths:
                    conn.executemany("DELETE FROM indexed_files WHERE path = ?", [(p,) for p in stale_paths])
        return {"root": root_abs, "indexed": indexed + unchanged, "updated": indexed, "unchanged": unchanged, "skipped": skipped}

    def search_indexed_files(
        self,
        query: str,
        *,
        root: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Full-text search (SQLite FTS5) across indexed workspace files."""
        import os

        cleaned = (query or "").strip()
        if not cleaned:
            return []
        cap = max(1, min(int(limit), 50))
        tokens = _FTS_TOKEN_RE.findall(cleaned)
        with self._lock, self._connect() as conn:
            rows: list[sqlite3.Row] = []
            if getattr(self, "_files_fts_ready", False) and tokens:
                fts_query = " AND ".join(f'"{tok}"' for tok in tokens[:8])
                params: list[Any] = [fts_query]
                filters = ["1=1"]
                if root:
                    filters.append("f.root = ?")
                    params.append(os.path.abspath(root))
                where = " AND ".join(filters)
                try:
                    rows = conn.execute(
                        f"""SELECT f.path, f.root, f.size, f.mtime,
                                   snippet(files_fts, 0, '[', ']', '...', 24) AS excerpt
                            FROM files_fts
                            JOIN indexed_files f ON f.rowid = files_fts.rowid
                            WHERE files_fts MATCH ? AND {where}
                            ORDER BY bm25(files_fts), f.path
                            LIMIT ?""",
                        (*params, cap),
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []
        return [
            {
                "path": r["path"],
                "root": r["root"],
                "size": r["size"],
                "mtime": r["mtime"],
                "excerpt": r["excerpt"],
            }
            for r in rows
        ]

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
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._insert_pending_job(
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
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM scheduled_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return dict(row) if row is not None else None

    @staticmethod
    def _event_key(value: Any) -> str:
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}", value):
            raise ValueError("Use a nonempty event or routine ID of at most 96 letters, digits, dots, dashes or underscores")
        return value

    def save_event_routine(self, routine_id: str, *, prompt: str = "", enabled: bool, completion: Any = None) -> None:
        """Bind a trusted owner-local event identity to a fixed scheduled prompt."""
        self._event_key(routine_id)
        if type(enabled) is not bool:
            raise ValueError("enabled must be a boolean")
        if enabled and (not isinstance(prompt, str) or not 1 <= len(prompt.strip()) <= 16000):
            raise ValueError("An enabled routine requires a prompt of 1–16000 characters")
        meta = {"routine_revision": uuid.uuid4().hex}
        if completion is not None:
            meta["completion"] = normalize_completion(completion)
        with self._lock, self._connect() as conn:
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

    def admit_routine_event(self, routine_id: str, event_id: str) -> tuple[dict[str, Any], bool]:
        """Deduplicate before entering the normal scheduler. Event content never becomes prompt text."""
        self._event_key(routine_id)
        self._event_key(event_id)
        job_id = "job_evt_" + hashlib.sha256(f"{routine_id}/{event_id}".encode()).hexdigest()[:32]
        now = time.time()
        self.main_chat_session()
        with self._lock, self._connect() as conn:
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
            self._insert_pending_job(conn, job_id, MAIN_CHAT_SESSION_ID, routine["prompt"], now, meta, now, None, None)
            return dict(conn.execute("SELECT * FROM scheduled_jobs WHERE job_id = ?", (job_id,)).fetchone()), False

    def is_scheduled_start_allowed(self, job_id: str, run_id: str | None) -> bool:
        with self._lock, self._connect() as conn:
            return conn.execute(
                """SELECT 1 FROM scheduled_jobs j WHERE j.job_id = ? AND j.run_id = ? AND j.status = 'claimed'
                   AND (json_extract(j.metadata_json, '$.routine_id') IS NULL OR EXISTS (
                       SELECT 1 FROM event_routines r WHERE r.enabled = 1
                         AND r.routine_id = json_extract(j.metadata_json, '$.routine_id')
                         AND json_extract(r.metadata_json, '$.routine_revision') =
                             json_extract(j.metadata_json, '$.routine_revision')))""",
                (job_id, run_id),
            ).fetchone() is not None

    def cancel_pending_job(self, job_id: str, session_id: str) -> dict[str, Any]:
        """Atomically cancel a PENDING one-shot job owned by ``session_id``."""
        now = time.time()
        with self._lock, self._connect() as conn:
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
        with self._lock, self._connect() as conn:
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
        with self._lock, self._connect() as conn:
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
        with self._lock, self._connect() as conn:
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
                conn.execute(
                    """INSERT INTO series_controls(series_id, session_id, status, updated_at)
                       VALUES (?, ?, ?, ?)
                       ON CONFLICT(series_id, session_id)
                       DO UPDATE SET status = excluded.status, updated_at = excluded.updated_at""",
                    (series_id, session_id, status, now),
                )
                if status == "cancelled":
                    conn.execute(
                        """UPDATE scheduled_jobs SET status = 'cancelled', completed_at = ?
                           WHERE series_id = ? AND session_id = ? AND status = 'pending'""",
                        (now, series_id, session_id),
                    )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return self.get_series_status(series_id, session_id) or {}

    def get_series_status(self, series_id: str, session_id: str) -> dict[str, Any] | None:
        """Read the effective control state of a series for a session."""
        with self._lock, self._connect() as conn:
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

    def claim_due_job(self, *, now: float | None = None,
                      on_delivery: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any] | None:
        """Atomically claim the oldest due pending ready job."""
        now = time.time() if now is None else float(now)
        run_id = f"run_{uuid.uuid4().hex[:12]}"
        delivery = None
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    """SELECT job_id FROM scheduled_jobs j
                       WHERE j.status = 'pending' AND j.due_at <= ?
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
                    (now,),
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
                    delivery = self._settle_job_locked(conn, claimed, "skipped", {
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
        with self._lock, self._connect() as conn:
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

    def _spawn_successor_locked(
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
        if cron_expr:
            try:
                cron_expr = validate_cron(str(cron_expr))
                next_due = next_cron_time(cron_expr, after=float(completed_at))
                if policy.get("mode") == "catch_up":
                    previous = int(metadata.get("catch_up_count") or 0)
                    missed_due = next_cron_time(cron_expr, after=float(job_row["due_at"]))
                    # The first overdue run counts toward the cap. This queues one
                    # occurrence at a time, so all normal scheduling controls apply.
                    if missed_due <= completed_at and previous + 1 < policy["max_runs"]:
                        next_due, catch_up_count = missed_due, previous + 1
            except ValueError:
                return None
        else:
            try:
                interval_s = float(interval_raw)
            except (TypeError, ValueError, OverflowError):
                return None
            if not math.isfinite(interval_s) or interval_s <= 0:
                return None
            next_due = float(completed_at) + interval_s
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
            **metadata,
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
    def _job_delivery_locked(
        conn: sqlite3.Connection, row: sqlite3.Row, status: str, result: Mapping[str, Any], now: float,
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

    def _settle_job_locked(
        self, conn: sqlite3.Connection, row: sqlite3.Row, status: str, result: dict[str, Any],
        now: float, *, completion_checker: Callable | None = None, completed_at: float | None = None,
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
        if status == "skipped" or (status == "done" and _is_complete_result(result)):
            next_row = self._spawn_successor_locked(conn, row, completed_at=completed_at if completed_at is not None else now)
            if next_row is not None and result.get("script_hash"):
                next_meta = json.loads(next_row.get("metadata_json") or "{}")
                next_meta["last_script_hash"] = str(result["script_hash"])
                conn.execute(
                    "UPDATE scheduled_jobs SET metadata_json = ? WHERE job_id = ?",
                    (json.dumps(next_meta, default=str), next_row["job_id"]),
                )
        delivery = self._job_delivery_locked(conn, row, status, result, now)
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
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT * FROM scheduled_jobs WHERE job_id = ? AND status = 'claimed'",
                                   (job_id,)).fetchone()
                delivery = self._settle_job_locked(conn, row, status, result_payload, now,
                                                   completion_checker=completion_checker) if row is not None else None
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        if delivery is not None and on_delivery is not None:
            on_delivery(delivery)
        return self.get_scheduled_job(job_id)

    def list_chat_work(self, session_id: str, *, limit: int = 30) -> list[dict[str, Any]]:
        """Read recent and active request receipts with their chat anchors."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                WITH top_reqs AS (
                    SELECT request_id, session_id, status, updated_at, result_json
                    FROM requests
                    WHERE session_id = ?
                    ORDER BY (status IN ('running', 'queued')) DESC, updated_at DESC
                    LIMIT ?
                )
                SELECT r.request_id, r.session_id, r.status, r.updated_at,
                       json_extract(r.result_json, '$.verdict') AS verdict,
                       json_extract(r.result_json, '$.goal.goal_id') AS goal_id,
                       m.id AS message_id, m.content AS prompt
                FROM top_reqs r
                LEFT JOIN messages m ON m.id = (
                    SELECT id FROM messages
                    WHERE session_id = r.session_id
                      AND json_extract(metadata_json, '$.request_id') = r.request_id
                      AND role = 'user'
                    ORDER BY id DESC LIMIT 1
                )
                ORDER BY (r.status IN ('running', 'queued')) DESC, r.updated_at DESC
                """,
                (session_id, limit),
            ).fetchall()
        items = []
        for row in rows:
            item = dict(row)
            prompt = item.pop("prompt") or ""
            if prompt.startswith("[In character: ") and "]\n\n" in prompt:
                prompt = prompt.split("]\n\n", 1)[1]
            item["title"] = " ".join(prompt.split())[:160] or "Chat request"
            items.append(item)
        return items

    def get_request(self, request_id: str) -> dict[str, Any] | None:
        """Read back a request row (status + result) by stable request ID."""
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM requests WHERE request_id = ?", (request_id,)).fetchone()
        if row is None:
            return None
        return {
            "request_id": row["request_id"],
            "session_id": row["session_id"],
            "status": row["status"],
            "result": json.loads(row["result_json"] or "{}"),
        }

    def reconcile_claimed_jobs(self, *, completion_checker: Callable | None = None, boot: bool = True,
                               on_delivery: Callable[[dict[str, Any]], None] | None = None) -> list[str]:
        """Boot-time reconciliation of jobs stuck in 'claimed' after a crash."""
        now = time.time()
        reconciled: list[str] = []
        deliveries = []
        with self._lock, self._connect() as conn:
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
                        delivery = self._settle_job_locked(
                            conn, row, status, dict(req["result"]), now, completion_checker=completion_checker,
                            completed_at=req.get("updated_at"),
                        )
                    elif boot or (req is None and float(row["claimed_at"] or 0) < now - 60):
                        delivery = self._settle_job_locked(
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

    @staticmethod
    def fingerprint(prompt: str, extra: Mapping[str, Any] | None = None) -> str:
        blob = json.dumps({"prompt": prompt, **(extra or {})}, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def create_session(
        self,
        *,
        title: str = "New Session",
        workspace: str = "",
        metadata: Mapping[str, Any] | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        sid = session_id or f"sess_{uuid.uuid4().hex[:12]}"
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO sessions(session_id, title, workspace, status, metadata_json, created_at, updated_at)
                   VALUES (?, ?, ?, 'idle', ?, ?, ?)""",
                (sid, title, workspace, json.dumps(dict(metadata or {})), now, now),
            )
        return self.get_session(sid) or {}

    def main_chat_session(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            now = time.time()
            conn.execute(
                """INSERT OR IGNORE INTO sessions(
                    session_id, title, workspace, status, metadata_json, created_at, updated_at
                ) VALUES (?, 'Jaeger Chat', '', 'idle', '{}', ?, ?)""",
                (MAIN_CHAT_SESSION_ID, now, now),
            )
        return self.get_session(MAIN_CHAT_SESSION_ID) or {}

    def test_log_session(self) -> dict[str, Any]:
        """Single dedicated testing & diagnostics log, kept strictly separate from the master chat."""
        with self._lock, self._connect() as conn:
            now = time.time()
            conn.execute(
                """INSERT OR IGNORE INTO sessions(
                    session_id, title, workspace, status, metadata_json, created_at, updated_at
                ) VALUES (?, 'Jaeger Test & Diagnostics Log', '', 'idle', '{"kind":"test_log"}', ?, ?)""",
                (TEST_LOG_SESSION_ID, now, now),
            )
        return self.get_session(TEST_LOG_SESSION_ID) or {}

    def agent_session(self) -> dict[str, Any]:
        """Dedicated internal Agent-to-Agent session for subagent handoffs, status updates, and completions.

        Kept strictly separate from `sess_jaeger_chat` so the owner's Main Chat stays a clean dispatcher.
        """
        with self._lock, self._connect() as conn:
            now = time.time()
            conn.execute(
                """INSERT OR IGNORE INTO sessions(
                    session_id, title, workspace, status, metadata_json, created_at, updated_at
                ) VALUES (?, 'Internal Agent-to-Agent Session', '', 'idle', '{"kind":"agent_to_agent","internal":true}', ?, ?)""",
                (AGENT_SESSION_ID, now, now),
            )
        return self.get_session(AGENT_SESSION_ID) or {}

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if row is None:
            return None
        return {
            "session_id": row["session_id"],
            "title": row["title"],
            "workspace": row["workspace"],
            "status": row["status"],
            "metadata": json.loads(row["metadata_json"] or "{}"),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def rename_session(self, session_id: str, title: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            conn.execute("UPDATE sessions SET title = ?, updated_at = ? WHERE session_id = ?",
                         (title, time.time(), session_id))
        return self.get_session(session_id)

    def list_sessions(self, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sessions ORDER BY updated_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [
            {
                "session_id": r["session_id"],
                "title": r["title"],
                "workspace": r["workspace"],
                "status": r["status"],
                "metadata": json.loads(r["metadata_json"] or "{}"),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def list_sessions_with_counts(self, *, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT s.session_id, s.title, s.workspace, s.status, s.metadata_json,
                          s.created_at, s.updated_at, COUNT(m.id) AS message_count
                   FROM sessions s
                   LEFT JOIN messages m ON m.session_id = s.session_id
                   GROUP BY s.session_id
                   ORDER BY s.updated_at DESC
                   LIMIT ?""",
                (max(1, min(500, int(limit))),),
            ).fetchall()
        return [
            {
                "session_id": r["session_id"],
                "title": r["title"],
                "workspace": r["workspace"],
                "status": r["status"],
                "message_count": int(r["message_count"] or 0),
                "metadata": json.loads(r["metadata_json"] or "{}"),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def delete_session(self, session_id: str) -> bool:
        sid = (session_id or "").strip()
        if not sid:
            return False
        with self._lock, self._connect() as conn:
            try:
                conn.execute("DELETE FROM messages_fts WHERE session_id = ?", (sid,))
            except sqlite3.OperationalError:
                pass
            conn.execute("DELETE FROM messages WHERE session_id = ?", (sid,))
            cur = conn.execute("DELETE FROM sessions WHERE session_id = ?", (sid,))
            return cur.rowcount > 0

    def prune_abandoned_sessions(
        self,
        *,
        max_empty_age_s: float = 3600.0,
        max_oneshot_job_age_s: float = 7 * 86400.0,
    ) -> list[str]:
        """Automatically prune abandoned empty drafts and week-old one-shot job logs (never touches primary/real chats)."""
        now = time.time()
        protected = {"sess_jaeger_chat", "sess_jaeger_agents", "sess_jaeger_test"}
        generic_titles = {"", "new session", "new chat", "new conversation"}
        pruned: list[str] = []
        rows = self.list_sessions_with_counts(limit=500)
        for r in rows:
            sid = str(r["session_id"] or "")
            if sid in protected or sid.startswith(("sess_bot_", "sess_job_series_")):
                continue
            if str(r.get("status") or "") == "running":
                continue
            age = now - float(r.get("updated_at") or now)
            cnt = int(r.get("message_count") or 0)
            title_low = str(r.get("title") or "").strip().lower()
            is_abandoned_empty = cnt == 0 and title_low in generic_titles and age >= max_empty_age_s
            is_old_oneshot_job = sid.startswith("sess_job_job_") and age >= max_oneshot_job_age_s
            if is_abandoned_empty or is_old_oneshot_job:
                if self.delete_session(sid):
                    pruned.append(sid)
        return pruned

    def set_session_status(self, session_id: str, status: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET status = ?, updated_at = ? WHERE session_id = ?",
                (status, time.time(), session_id),
            )

    @staticmethod
    def _extract_topic_bullets(
        conn: sqlite3.Connection,
        session_id: str,
        *,
        after_id: int,
        upto_id: int,
        max_items: int = 6,
    ) -> list[str]:
        """Extract concise user-intent topic snippets (never old assistant refusal walls)."""
        if upto_id <= after_id:
            return []
        rows = conn.execute(
            """SELECT content FROM messages
               WHERE session_id = ? AND role = 'user' AND id > ? AND id <= ?
               ORDER BY id DESC LIMIT ?""",
            (session_id, after_id, upto_id, max_items * 3),
        ).fetchall()
        topics: list[str] = []
        seen: set[str] = set()
        for r in reversed(rows):
            raw = " ".join(str(r["content"] or "").split()).strip()
            if not raw or raw.startswith(("/reset", "/health")):
                continue
            snippet = raw[:140] + ("…" if len(raw) > 140 else "")
            key = snippet.lower()
            if key not in seen:
                seen.add(key)
                topics.append(snippet)
        return topics[-max_items:]

    @staticmethod
    def _merge_rolling_digest(existing: Any, additions: Sequence[str], *, cap: int = 8) -> list[str]:
        merged: list[str] = []
        seen: set[str] = set()
        prior = existing if isinstance(existing, list) else []
        for item in [*prior, *additions]:
            text = " ".join(str(item or "").split()).strip()
            if not text:
                continue
            key = text.lower()
            if key not in seen:
                seen.add(key)
                merged.append(text[:160])
        return merged[-cap:]

    def office_presets(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT id, document_json, active FROM office_presets ORDER BY id").fetchall()
            can_undo = conn.execute("SELECT 1 FROM office_preset_undo WHERE slot = 1").fetchone() is not None
        return {
            "active_id": next((row["id"] for row in rows if row["active"]), None),
            "can_undo_activation": can_undo,
            "presets": [{"id": row["id"], **json.loads(row["document_json"])} for row in rows],
        }

    def active_office_preset_id(self) -> str | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT id FROM office_presets WHERE active = 1").fetchone()
        return row["id"] if row is not None else None

    def office_preset(self, preset_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT document_json FROM office_presets WHERE id = ?", (preset_id,)).fetchone()
        return json.loads(row["document_json"]) if row is not None else None

    def save_office_preset(self, preset_id: str, document: dict[str, Any], *, draft_only: bool = False) -> dict[str, Any]:
        from .office_presets import key, parse_preset

        key(preset_id)
        preset = parse_preset(document)
        encoded = json.dumps(preset, allow_nan=False, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 131072:
            raise ValueError("Office preset exceeds 128 KiB")
        with self._lock, self._connect() as conn:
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
        with self._lock, self._connect() as conn:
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
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            previous = conn.execute("SELECT previous_id FROM office_preset_undo WHERE slot = 1").fetchone()
            if previous is None:
                return None
            conn.execute("UPDATE office_presets SET active = 0 WHERE active = 1")
            if previous["previous_id"] is not None:
                conn.execute("UPDATE office_presets SET active = 1 WHERE id = ?", (previous["previous_id"],))
            conn.execute("DELETE FROM office_preset_undo WHERE slot = 1")
            return {"active_id": previous["previous_id"]}

    def get_session_checkpoints(self, session_id: str) -> dict[str, Any]:
        """Return persisted smart checkpoints for `session_id`, bootstrapping from SQLite history if needed."""
        from .checkpoints import build_heuristic_checkpoints

        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return {"active_project": "", "checkpoints": [], "total_messages": 0}
            meta = json.loads(row["metadata_json"] or "{}")
            stored = meta.get("smart_checkpoints")
            active_project = str(meta.get("active_project") or "")
            count_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM messages WHERE session_id = ? AND role IN ('user','assistant')",
                (session_id,),
            ).fetchone()
            total_messages = int(count_row["cnt"]) if count_row else 0
            if isinstance(stored, list) and stored:
                return {
                    "active_project": active_project,
                    "checkpoints": stored,
                    "total_messages": total_messages,
                }
            msg_rows = conn.execute(
                "SELECT id, role, content, created_at FROM messages WHERE session_id = ? AND role IN ('user','assistant') ORDER BY id ASC",
                (session_id,),
            ).fetchall()
            msgs = [dict(r) for r in msg_rows]
            built = build_heuristic_checkpoints(msgs)
            meta["smart_checkpoints"] = built["checkpoints"]
            meta["active_project"] = built["active_project"]
            conn.execute(
                "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                (json.dumps(meta, default=str), session_id),
            )
            return {
                "active_project": built["active_project"],
                "checkpoints": built["checkpoints"],
                "total_messages": total_messages,
            }

    def save_session_checkpoints(
        self,
        session_id: str,
        *,
        checkpoints: list[dict[str, Any]],
        active_project: str = "",
    ) -> dict[str, Any]:
        """Persist smart checkpoints while preserving any user-pinned checkpoints."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return {"active_project": active_project, "checkpoints": checkpoints}
            meta = json.loads(row["metadata_json"] or "{}")
            existing = meta.get("smart_checkpoints") if isinstance(meta.get("smart_checkpoints"), list) else []
            pinned_map = {
                int(c["message_id"]): dict(c)
                for c in existing
                if isinstance(c, dict) and c.get("pinned") and int(c.get("message_id") or 0) > 0
            }
            merged: dict[int, dict[str, Any]] = {}
            for c in checkpoints:
                if not isinstance(c, dict):
                    continue
                mid = int(c.get("message_id") or 0)
                if mid > 0:
                    merged[mid] = dict(c)
            merged.update(pinned_map)
            final_list = [merged[k] for k in sorted(merged.keys())]
            meta["smart_checkpoints"] = final_list
            if active_project:
                meta["active_project"] = active_project[:60]
            conn.execute(
                "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                (json.dumps(meta, default=str), session_id),
            )
            return {
                "active_project": str(meta.get("active_project") or ""),
                "checkpoints": final_list,
            }

    def toggle_checkpoint_pin(
        self,
        session_id: str,
        *,
        message_id: int,
        title: str = "",
        project: str = "",
        summary: str = "",
        pinned: bool | None = None,
    ) -> dict[str, Any]:
        """Pin/keep, unpin, or edit a smart checkpoint on `session_id`."""
        mid = int(message_id)
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return {"active_project": "", "checkpoints": []}
            meta = json.loads(row["metadata_json"] or "{}")
            items = list(meta.get("smart_checkpoints") or []) if isinstance(meta.get("smart_checkpoints"), list) else []
            found = None
            for it in items:
                if isinstance(it, dict) and int(it.get("message_id") or 0) == mid:
                    found = it
                    break
            if found is not None:
                new_pin = (not bool(found.get("pinned"))) if pinned is None else bool(pinned)
                found["pinned"] = new_pin
                if new_pin:
                    found["auto"] = False
                if title.strip():
                    found["title"] = title.strip()[:80]
                if project.strip():
                    found["project"] = project.strip()[:40]
                if summary.strip():
                    found["summary"] = summary.strip()[:160]
            else:
                new_pin = True if pinned is None else bool(pinned)
                items.append({
                    "id": f"cp_{mid}",
                    "message_id": mid,
                    "title": (title.strip() or f"Checkpoint #{mid}")[:80],
                    "project": (project.strip() or str(meta.get("active_project") or "Pinned"))[:40],
                    "summary": summary.strip()[:160],
                    "turns": 1,
                    "pinned": new_pin,
                    "auto": not new_pin,
                    "created_at": time.time(),
                })
            items.sort(key=lambda c: int(c.get("message_id") or 0))
            meta["smart_checkpoints"] = items
            conn.execute(
                "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                (json.dumps(meta, default=str), session_id),
            )
            return {
                "active_project": str(meta.get("active_project") or ""),
                "checkpoints": items,
            }

    def reset_session_context(
        self,
        session_id: str,
        *,
        reason: str = "owner_requested",
        runtime_signature: Mapping[str, Any] | None = None,
        upto_id: int | None = None,
    ) -> dict[str, Any]:
        """Mark a non-destructive context boundary for ``session_id``.

        Older messages remain stored and searchable in SQLite/FTS5, while new turns
        start with a clean conversation context after ``context_reset_after_id`` plus
        a compact user-topic rolling digest for continuity.
        """
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                if session_id == MAIN_CHAT_SESSION_ID:
                    conn.execute(
                        """INSERT OR IGNORE INTO sessions(
                            session_id, title, workspace, status, metadata_json, created_at, updated_at
                        ) VALUES (?, 'Jaeger Chat', '', 'idle', '{}', ?, ?)""",
                        (MAIN_CHAT_SESSION_ID, now, now),
                    )
                    meta: dict[str, Any] = {}
                else:
                    raise KeyError(f"session not found: {session_id}")
            else:
                meta = json.loads(row["metadata_json"] or "{}")
            max_row = conn.execute(
                "SELECT COALESCE(MAX(id), 0) AS max_id, COUNT(*) AS total FROM messages WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            max_id = int(max_row["max_id"] or 0)
            target_id = min(max_id, int(upto_id)) if upto_id is not None else max_id
            total_messages = int(max_row["total"] or 0)
            prev_reset = int(meta.get("context_reset_after_id") or 0)
            reset_count = int(meta.get("context_reset_count") or 0) + 1
            new_topics = self._extract_topic_bullets(conn, session_id, after_id=prev_reset, upto_id=target_id)
            meta["rolling_digest"] = self._merge_rolling_digest(meta.get("rolling_digest"), new_topics)
            meta["context_reset_after_id"] = target_id
            meta["context_reset_at"] = now
            meta["context_reset_reason"] = str(reason or "owner_requested")[:120]
            meta["context_reset_count"] = reset_count
            if runtime_signature is not None:
                meta["last_runtime_signature"] = dict(runtime_signature)
            conn.execute(
                "UPDATE sessions SET metadata_json = ?, status = 'idle', updated_at = ? WHERE session_id = ?",
                (json.dumps(meta, default=str), now, session_id),
            )
        return {
            "ok": True,
            "session_id": session_id,
            "context_reset_after_id": target_id,
            "previous_reset_after_id": prev_reset,
            "archived_messages_preserved": total_messages,
            "context_reset_count": reset_count,
            "rolling_digest": list(meta["rolling_digest"]),
            "reset_at": now,
            "reason": meta["context_reset_reason"],
        }

    def sync_single_thread_context(
        self,
        session_id: str,
        *,
        runtime_signature: Mapping[str, Any],
        idle_gap_s: float = 14400.0,
        current_prompt: str | None = None,
        legacy_rollover_threshold: int = 24,
    ) -> dict[str, Any]:
        """Automatically keep a single continuous chat thread fresh without manual `/reset`.

        Advances the verbatim context boundary (promoting user topics into ``rolling_digest``
        while preserving full searchable scrollback) whenever:
        - Execution/approval mode or sandbox changes (e.g., sandbox -> full_access)
        - Gateway upgrades to a new commit or tool visibility count changes
        - User returns after a long idle gap (default 4 hours)
        - A pre-upgrade thread has accumulated a large legacy backlog with no recorded signature
        """
        now = time.time()
        sig = dict(runtime_signature)
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT metadata_json FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if row is None:
                return {
                    "reset_after_id": 0,
                    "rolling_digest": [],
                    "auto_rolled": False,
                    "reason": None,
                }
            meta = json.loads(row["metadata_json"] or "{}")
            reset_after = max(0, int(meta.get("context_reset_after_id") or 0))
            last_sig = meta.get("last_runtime_signature")
            digest = list(meta.get("rolling_digest") or []) if isinstance(meta.get("rolling_digest"), list) else []

            # Find latest prior message BEFORE the current user prompt just persisted for this turn.
            recent_rows = conn.execute(
                """SELECT id, role, content, created_at FROM messages
                   WHERE session_id = ? AND id > ?
                   ORDER BY id DESC LIMIT 3""",
                (session_id, reset_after),
            ).fetchall()
            prior_row = None
            skipped_current = False
            for r in recent_rows:
                if (
                    not skipped_current
                    and current_prompt is not None
                    and r["role"] == "user"
                    and r["content"] == current_prompt
                ):
                    skipped_current = True
                    continue
                prior_row = r
                break

            if prior_row is None:
                if last_sig != sig:
                    meta["last_runtime_signature"] = sig
                    conn.execute(
                        "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                        (json.dumps(meta, default=str), session_id),
                    )
                return {
                    "reset_after_id": reset_after,
                    "rolling_digest": digest,
                    "auto_rolled": False,
                    "reason": None,
                }

            prior_id = int(prior_row["id"])
            prior_ts = float(prior_row["created_at"] or 0.0)
            active_prior_count = int(
                conn.execute(
                    "SELECT COUNT(*) FROM messages WHERE session_id = ? AND id > ? AND id <= ?",
                    (session_id, reset_after, prior_id),
                ).fetchone()[0]
            )

            roll_reason: str | None = None
            if isinstance(last_sig, dict) and last_sig:
                if (
                    last_sig.get("autonomy_mode") != sig.get("autonomy_mode")
                    or last_sig.get("sandbox") != sig.get("sandbox")
                ):
                    roll_reason = "auto_mode_change"
                elif idle_gap_s > 0 and prior_ts > 0 and (now - prior_ts) >= float(idle_gap_s):
                    roll_reason = "auto_idle_gap"
                # Note: intentionally do NOT roll/wipe verbatim history on Gateway restarts or
                # git commit upgrades (`boot_commit` / `tools_visible_count`); `_live_runtime_truth_block`
                # already supersedes stale runtime assumptions without causing mid-conversation amnesia.
            elif active_prior_count >= max(1, int(legacy_rollover_threshold)):
                roll_reason = "auto_legacy_rollover"

            if roll_reason is not None:
                new_topics = self._extract_topic_bullets(conn, session_id, after_id=reset_after, upto_id=prior_id)
                digest = self._merge_rolling_digest(digest, new_topics)
                meta["rolling_digest"] = digest
                meta["context_reset_after_id"] = prior_id
                meta["context_reset_at"] = now
                meta["context_reset_reason"] = roll_reason
                meta["context_reset_count"] = int(meta.get("context_reset_count") or 0) + 1
                meta["last_runtime_signature"] = sig
                conn.execute(
                    "UPDATE sessions SET metadata_json = ?, updated_at = ? WHERE session_id = ?",
                    (json.dumps(meta, default=str), now, session_id),
                )
                return {
                    "reset_after_id": prior_id,
                    "rolling_digest": digest,
                    "auto_rolled": True,
                    "reason": roll_reason,
                }

            if last_sig != sig:
                meta["last_runtime_signature"] = sig
                conn.execute(
                    "UPDATE sessions SET metadata_json = ? WHERE session_id = ?",
                    (json.dumps(meta, default=str), session_id),
                )
            return {
                "reset_after_id": reset_after,
                "rolling_digest": digest,
                "auto_rolled": False,
                "reason": None,
            }

    def get_rolling_digest(self, session_id: str) -> list[str]:
        sess = self.get_session(session_id)
        if not sess:
            return []
        meta = sess.get("metadata") or {}
        raw = meta.get("rolling_digest")
        return [str(x) for x in raw] if isinstance(raw, list) else []

    def get_context_reset_after_id(self, session_id: str) -> int:
        sess = self.get_session(session_id)
        if not sess:
            return 0
        meta = sess.get("metadata") or {}
        try:
            return max(0, int(meta.get("context_reset_after_id") or 0))
        except (TypeError, ValueError):
            return 0

    def count_messages_since_reset(self, session_id: str) -> dict[str, int]:
        reset_after = self.get_context_reset_after_id(session_id)
        with self._lock, self._connect() as conn:
            total = int(
                conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = ?", (session_id,)).fetchone()[0]
            )
            active = int(
                conn.execute(
                    "SELECT COUNT(*) FROM messages WHERE session_id = ? AND id > ?",
                    (session_id, reset_after),
                ).fetchone()[0]
            )
        return {"total_messages": total, "active_context_messages": active, "reset_after_id": reset_after}

    def reconcile_stale_requests(self, *, max_age_s: float = 600.0) -> list[str]:
        """Mark abandoned 'running' or 'queued' requests older than ``max_age_s`` as interrupted."""
        cutoff = time.time() - max(1.0, float(max_age_s))
        now = time.time()
        reconciled: list[str] = []
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT request_id, status FROM requests WHERE status IN ('running', 'queued') AND updated_at < ?",
                (cutoff,),
            ).fetchall()
            for r in rows:
                rid = str(r["request_id"])
                prev_status = str(r["status"])
                conn.execute(
                    "UPDATE requests SET status = 'interrupted', result_json = ?, updated_at = ? WHERE request_id = ?",
                    (
                        json.dumps({
                            "ok": False,
                            "verdict": "interrupted",
                            "error": f"Reconciled stale {prev_status} request",
                        }),
                        now,
                        rid,
                    ),
                )
                reconciled.append(rid)
        return reconciled

    def health_check(self, *, deep_integrity: bool = True) -> dict[str, Any]:
        """Verify SQLite integrity and report WAL / stuck-record counts."""
        with self._lock, self._connect() as conn:
            if deep_integrity:
                qc = conn.execute("PRAGMA quick_check(1)").fetchone()
                integrity = str(qc[0]) if qc else "unknown"
            else:
                conn.execute("SELECT 1").fetchone()
                integrity = "ok"
            stuck_jobs = int(
                conn.execute("SELECT COUNT(*) FROM scheduled_jobs WHERE status = 'claimed'").fetchone()[0]
            )
            running_reqs = int(
                conn.execute("SELECT COUNT(*) FROM requests WHERE status = 'running'").fetchone()[0]
            )
            queued_reqs = int(
                conn.execute("SELECT COUNT(*) FROM requests WHERE status = 'queued'").fetchone()[0]
            )
        wal_path = Path(f"{self.db_path}-wal")
        wal_bytes = wal_path.stat().st_size if wal_path.exists() else 0
        return {
            "ok": integrity == "ok",
            "integrity": integrity,
            "db_bytes": self.db_path.stat().st_size if self.db_path.exists() else 0,
            "wal_bytes": wal_bytes,
            "claimed_jobs": stuck_jobs,
            "running_requests": running_reqs,
            "queued_requests": queued_reqs,
        }

    def append_message(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        metadata: Mapping[str, Any] | None = None,
    ) -> int:
        now = time.time()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "INSERT INTO messages(session_id, role, content, metadata_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (session_id, role, content, json.dumps(dict(metadata or {}), default=str), now),
            )
            conn.execute("UPDATE sessions SET updated_at = ? WHERE session_id = ?", (now, session_id))
            # Auto-title generic focus sessions from the first real user prompt so "New chat" rows never pile up
            if role == "user" and session_id not in {"sess_jaeger_chat", "sess_jaeger_agents", "sess_jaeger_test"} and not session_id.startswith(("sess_bot_", "sess_job_")):
                srow = conn.execute("SELECT title FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
                cur_title = str(srow["title"] or "").strip().lower() if srow is not None else ""
                if cur_title in {"", "new session", "new chat", "new conversation"}:
                    clean_line = " ".join(str(content or "").strip().split())
                    if clean_line.startswith("[In character:") and "]" in clean_line:
                        clean_line = clean_line.split("]", 1)[1].strip()
                    auto_title = clean_line[:52].rstrip(" ,;:-")
                    if auto_title:
                        conn.execute("UPDATE sessions SET title = ? WHERE session_id = ?", (auto_title, session_id))
            return int(cur.lastrowid or 0)

    @staticmethod
    def _bounded_channel_string(value: Any, field: str, max_len: int) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string")
        if len(value) > max_len:
            raise ValueError(f"{field} exceeds maximum length of {max_len} characters")
        return value

    def external_channel_destination(self, session_id: str) -> tuple[str, str] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT channel, external_thread_id FROM external_channel_threads WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return (row["channel"], row["external_thread_id"]) if row is not None else None

    def ingest_channel_message(
        self,
        channel: str,
        external_thread_id: str,
        external_message_id: str,
        sender: str,
        body: str,
    ) -> dict[str, Any]:
        """Attribute one inbound external-channel message to a dedicated Gateway session."""
        channel = self._bounded_channel_string(channel, "channel", _CHANNEL_ID_MAX)
        external_thread_id = self._bounded_channel_string(
            external_thread_id, "external_thread_id", _EXTERNAL_ID_MAX
        )
        external_message_id = self._bounded_channel_string(
            external_message_id, "external_message_id", _EXTERNAL_ID_MAX
        )
        sender = self._bounded_channel_string(sender, "sender", _SENDER_MAX)
        if not isinstance(body, str) or not body.strip():
            raise ValueError("body must be a non-empty string")
        if len(body) > _CHANNEL_BODY_MAX:
            raise ValueError(f"body exceeds maximum length of {_CHANNEL_BODY_MAX} characters")

        digest = hashlib.sha256(
            json.dumps(
                {
                    "channel": channel,
                    "external_thread_id": external_thread_id,
                    "external_message_id": external_message_id,
                    "sender": sender,
                    "body": body,
                },
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()

        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute(
                    """SELECT session_id, message_row_id, sender, content_digest FROM external_channel_messages
                       WHERE channel = ? AND external_thread_id = ? AND external_message_id = ?""",
                    (channel, external_thread_id, external_message_id),
                ).fetchone()
                if existing is not None:
                    if (
                        existing["content_digest"] != digest
                        or existing["sender"] != redact_text(sender)[:_SENDER_MAX]
                    ):
                        conn.rollback()
                        raise RequestConflictError(
                            f"external message {external_message_id!r} on channel {channel!r} "
                            f"thread {external_thread_id!r} already ingested with a different payload"
                        )
                    conn.rollback()
                    return {
                        "session_id": existing["session_id"],
                        "message_id": external_message_id,
                        "message_row_id": int(existing["message_row_id"]),
                        "replayed": True,
                    }

                thread = conn.execute(
                    """SELECT session_id FROM external_channel_threads
                       WHERE channel = ? AND external_thread_id = ?""",
                    (channel, external_thread_id),
                ).fetchone()
                if thread is not None:
                    session_id = thread["session_id"]
                else:
                    session_id = f"sess_{uuid.uuid4().hex[:12]}"
                    conn.execute(
                        """INSERT INTO sessions(session_id, title, workspace, status, metadata_json, created_at, updated_at)
                           VALUES (?, ?, '', 'idle', ?, ?, ?)""",
                        (
                            session_id,
                            f"External {channel} thread",
                            json.dumps(
                                redact_object(
                                    {
                                        "source": "external_channel",
                                        "channel": channel,
                                        "external_thread_id": external_thread_id,
                                        "trust": "untrusted",
                                    }
                                ),
                                default=str,
                            ),
                            now,
                            now,
                        ),
                    )
                    conn.execute(
                        """INSERT INTO external_channel_threads(channel, external_thread_id, session_id, created_at)
                           VALUES (?, ?, ?, ?)""",
                        (channel, external_thread_id, session_id, now),
                    )

                provenance = redact_object(
                    {
                        "source": "external_channel",
                        "channel": channel,
                        "external_thread_id": external_thread_id,
                        "external_message_id": external_message_id,
                        "sender": sender,
                        "untrusted": True,
                        "trust": "untrusted",
                    }
                )
                cur = conn.execute(
                    "INSERT INTO messages(session_id, role, content, metadata_json, created_at) VALUES (?, 'external', ?, ?, ?)",
                    (
                        session_id,
                        redact_text(body)[:_CHANNEL_BODY_MAX],
                        json.dumps(provenance, default=str),
                        now,
                    ),
                )
                message_row_id = int(cur.lastrowid or 0)
                conn.execute(
                    """INSERT INTO external_channel_messages(
                           channel, external_thread_id, external_message_id, session_id,
                           message_row_id, sender, content_digest, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        channel,
                        external_thread_id,
                        external_message_id,
                        session_id,
                        message_row_id,
                        redact_text(sender)[:_SENDER_MAX],
                        digest,
                        now,
                    ),
                )
                conn.execute("UPDATE sessions SET updated_at = ? WHERE session_id = ?", (now, session_id))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return {
            "session_id": session_id,
            "message_id": external_message_id,
            "message_row_id": message_row_id,
            "replayed": False,
        }

    def list_chat_topics(
        self, query: str = "", *, limit: int = 100, include_external: bool = True,
    ) -> list[dict[str, Any]]:
        """Index user turns by their transcript position, without generating topics."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT m.id, m.created_at, substr(m.content, 1, 300) AS excerpt
                   FROM messages m JOIN sessions s ON s.session_id = m.session_id
                   WHERE m.role = 'user' AND (? = '' OR instr(lower(m.content), lower(?)) > 0)
                   AND (? OR json_extract(s.metadata_json, '$.source') IS NOT 'external_channel')
                   ORDER BY m.id DESC LIMIT ?""",
                (query, query, include_external, limit),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def search_messages(
        self,
        query: str,
        *,
        session_id: str | None = None,
        limit: int = 15,
        include_external: bool = False,
    ) -> list[dict[str, Any]]:
        """Full-text search (SQLite FTS5) across past session transcripts."""
        cleaned = (query or "").strip()
        if not cleaned:
            return []
        cap = max(1, min(int(limit), 50))
        tokens = _FTS_TOKEN_RE.findall(cleaned)
        with self._lock, self._connect() as conn:
            rows: list[sqlite3.Row] = []
            if self._fts_ready and tokens:
                fts_query = " AND ".join(f'"{tok}"' for tok in tokens[:8])
                params: list[Any] = [fts_query]
                filters = ["m.role IN ('user', 'assistant')"]
                if session_id:
                    filters.append("m.session_id = ?")
                    params.append(session_id)
                if not include_external:
                    filters.append("json_extract(s.metadata_json, '$.source') IS NOT 'external_channel'")
                where = " AND ".join(filters)
                try:
                    rows = conn.execute(
                        f"""SELECT m.id, m.session_id, s.title AS session_title, m.role,
                                   snippet(messages_fts, 0, '[', ']', '...', 24) AS excerpt,
                                   substr(m.content, 1, 500) AS content,
                                   m.created_at
                            FROM messages_fts
                            JOIN messages m ON m.id = messages_fts.rowid
                            JOIN sessions s ON s.session_id = m.session_id
                            WHERE messages_fts MATCH ? AND {where}
                            ORDER BY bm25(messages_fts), m.id DESC
                            LIMIT ?""",
                        (*params, cap),
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []
            if not rows:
                params2: list[Any] = [cleaned]
                filters2 = ["m.role IN ('user', 'assistant')", "instr(lower(m.content), lower(?)) > 0"]
                if session_id:
                    filters2.append("m.session_id = ?")
                    params2.append(session_id)
                if not include_external:
                    filters2.append("json_extract(s.metadata_json, '$.source') IS NOT 'external_channel'")
                rows = conn.execute(
                    f"""SELECT m.id, m.session_id, s.title AS session_title, m.role,
                               substr(m.content, 1, 300) AS excerpt,
                               substr(m.content, 1, 500) AS content,
                               m.created_at
                        FROM messages m
                        JOIN sessions s ON s.session_id = m.session_id
                        WHERE {' AND '.join(filters2)}
                        ORDER BY m.id DESC LIMIT ?""",
                    (*params2, cap),
                ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "session_id": r["session_id"],
                "session_title": r["session_title"],
                "role": r["role"],
                "excerpt": r["excerpt"],
                "content": r["content"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def list_messages(
        self, session_id: str | None, *, limit: int = 200, latest: bool = False,
        before_id: int | None = None, after_id: int | None = None, include_presentation: bool = False,
        exclude_internal: bool = False,
    ) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            params: list[int | str] = []
            conditions = []
            if session_id is not None:
                conditions.append("m.session_id = ?")
                params.append(session_id)
            elif exclude_internal:
                # Master chat history preserves user workspace conversations while strictly excluding
                # isolated test/diagnostic logs, internal agent-to-agent sessions, and subagent runners.
                conditions.append("m.session_id != ?")
                params.append(TEST_LOG_SESSION_ID)
                conditions.append("m.session_id != ?")
                params.append(AGENT_SESSION_ID)
                conditions.append("m.session_id NOT LIKE 'sess_job_%'")
                conditions.append("m.session_id NOT LIKE 'sess_subagent_%'")
                conditions.append("m.session_id NOT LIKE 'sess_auto_%'")
                conditions.append("m.session_id NOT LIKE 'sess_agent_%'")
                conditions.append("m.session_id NOT LIKE 'sess_bot_%'")
                conditions.append("COALESCE(json_extract(m.metadata_json, '$.source'), '') NOT IN ('autonomous_briefing', 'agent_to_agent', 'bot_dm')")
            if before_id is not None:
                conditions.append("m.id < ?")
                params.append(before_id)
            if after_id is not None:
                conditions.append("m.id > ?")
                params.append(after_id)
            where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
            reverse = after_id is None and (latest or before_id is not None)
            order = "DESC" if reverse else "ASC"
            rows = conn.execute(
                f"SELECT m.* FROM messages m{where} ORDER BY m.id {order} LIMIT ?",
                (*params, max(1, int(limit))),
            ).fetchall()
            if reverse:
                rows.reverse()
            items = [
                {
                    "id": row["id"], "session_id": row["session_id"],
                    "role": row["role"], "content": row["content"],
                    "metadata": json.loads(row["metadata_json"] or "{}"),
                    "created_at": row["created_at"],
                }
                for row in rows
            ]
            if include_presentation:
                for item in items:
                    metadata = item["metadata"]
                    request_id = metadata.get("request_id")
                    if item["role"] != "assistant" or metadata.get("presentation") is not None or not request_id:
                        continue
                    receipt = conn.execute(
                        "SELECT result_json FROM requests WHERE request_id = ? AND session_id = ? AND status = 'completed'",
                        (request_id, item["session_id"]),
                    ).fetchone()
                    if receipt:
                        parts = restore_saved_presentation(json.loads(receipt["result_json"]), item["content"])
                        if parts:
                            metadata["presentation"] = parts
            return items

    def find_dispatch_receipt(self, session_id: str, request_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("""SELECT content, metadata_json FROM messages
                WHERE session_id=? AND role='user' AND json_extract(metadata_json, '$.dispatch_request_id')=?
                ORDER BY id DESC LIMIT 1""", (session_id, request_id)).fetchone()
        return {"content": row["content"], "metadata": json.loads(row["metadata_json"])} if row else None

    def admit_request(
        self,
        session_id: str,
        prompt: str,
        *,
        request_id: str | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> tuple[dict[str, Any], bool]:
        """Idempotent request admission returning ``(record, is_replay)``."""
        rid = request_id or f"req_{uuid.uuid4().hex[:12]}"
        fp = self.fingerprint(prompt, extra)
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM requests WHERE request_id = ?", (rid,)).fetchone()
            if row is not None:
                if row["fingerprint"] != fp:
                    raise RequestConflictError(f"request_id {rid!r} already used with different payload")
                return {
                    "request_id": row["request_id"],
                    "session_id": row["session_id"],
                    "status": row["status"],
                    "result": json.loads(row["result_json"] or "{}"),
                }, True
            conn.execute(
                """INSERT INTO requests(request_id, session_id, fingerprint, status, result_json, created_at, updated_at)
                   VALUES (?, ?, ?, 'queued', '{}', ?, ?)""",
                (rid, session_id, fp, now, now),
            )
        return {"request_id": rid, "session_id": session_id, "status": "queued", "result": {}}, False

    def recover_interrupted_runs(self) -> None:
        """Save a restart handoff for abandoned running runs and sweep orphaned queued runs."""
        now = time.time()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT request_id, session_id, result_json FROM requests WHERE status = 'running'"
            ).fetchall()
            for row in rows:
                receipts = json.loads(row["result_json"]).get("tool_receipts", [])
                names = ", ".join(f"{item.get('tool', 'tool')} ({item['status']})" for item in receipts[-8:])
                content = "The Gateway restarted during this run. Check the workspace before continuing any interrupted action."
                if names:
                    content += f" Last saved tool results: {names}."
                parts = [
                    {"type": "tool", "callId": item.get("call_id", str(index)),
                     "toolName": item.get("tool", "tool"), "status": item["status"],
                     **{key: item[key] for key in ("output", "error", "fileChange") if key in item}}
                    for index, item in enumerate(receipts)
                ]
                parts.append({"type": "text", "text": content})
                metadata = {"request_id": row["request_id"], "verdict": "interrupted", "presentation": parts}
                conn.execute(
                    "INSERT INTO messages(session_id, role, content, metadata_json, created_at) VALUES (?, 'assistant', ?, ?, ?)",
                    (row["session_id"], content, json.dumps(metadata), now),
                )
                conn.execute(
                    "UPDATE requests SET status = 'failed', result_json = ?, updated_at = ? WHERE request_id = ?",
                    (json.dumps({"ok": False, "error": content, "tool_receipts": receipts}), now, row["request_id"]),
                )
                conn.execute("UPDATE sessions SET status = 'idle' WHERE session_id = ?", (row["session_id"],))
            # Sweep orphaned 'queued' requests left behind by an earlier process or restart
            # so they never appear permanently stuck as active "(0 s)" tasks in the UI.
            queued_rows = conn.execute(
                "SELECT request_id, session_id FROM requests WHERE status = 'queued'"
            ).fetchall()
            for qrow in queued_rows:
                conn.execute(
                    "UPDATE requests SET status = 'interrupted', result_json = ?, updated_at = ? WHERE request_id = ?",
                    (
                        json.dumps({
                            "ok": False,
                            "verdict": "interrupted",
                            "error": "Gateway restarted before this queued request started.",
                        }),
                        now,
                        qrow["request_id"],
                    ),
                )
                conn.execute(
                    "UPDATE sessions SET status = 'idle' WHERE session_id = ? AND status IN ('queued', 'running')",
                    (qrow["session_id"],),
                )

    def save_tool_receipt(self, request_id: str, receipt: Mapping[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT result_json FROM requests WHERE request_id = ? AND status = 'running'",
                (request_id,),
            ).fetchone()
            if row is None:
                return
            result = json.loads(row["result_json"])
            result["tool_receipts"] = [*result.get("tool_receipts", []), dict(receipt)][-50:]
            conn.execute(
                "UPDATE requests SET result_json = ?, updated_at = ? WHERE request_id = ?",
                (json.dumps(result, default=str), time.time(), request_id),
            )

    def email_preferences(self) -> dict[str, Any]:
        with self._connect() as conn:
            row = conn.execute("SELECT recipient, responses, tasks FROM email_preferences WHERE id=1").fetchone()
        return {"recipient": row[0], "responses": bool(row[1]), "tasks": bool(row[2])} if row else {"recipient": "", "responses": False, "tasks": False}

    def save_email_preferences(self, recipient: str, responses: bool, tasks: bool) -> None:
        with self._connect() as conn:
            conn.execute("INSERT OR REPLACE INTO email_preferences VALUES(1, ?, ?, ?)", (recipient, responses, tasks))

    def stage_notification_emails(self, hub) -> None:
        # Gateway commits the event with the job/run. A deterministic outbox ID
        # makes retry after a crash between these two SQLite commits harmless.
        with self._connect() as conn:
            for event, recipient, label in conn.execute("SELECT event, recipient, label FROM notification_events ORDER BY rowid LIMIT 100").fetchall():
                hub.stage_notification(event, recipient, label)
                conn.execute("DELETE FROM notification_events WHERE event=?", (event,))

    def settle_request(self, request_id: str, status: str, result: Mapping[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE requests SET status = ?, result_json = ?, updated_at = ? WHERE request_id = ?",
                (status, json.dumps(dict(result), default=str), time.time(), request_id),
            )

    def create_approval(self, session_id: str, tool_name: str, prompt: str) -> dict[str, Any]:
        aid = f"apr_{uuid.uuid4().hex[:10]}"
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """INSERT INTO approvals(approval_id, session_id, tool_name, prompt, status, created_at)
                   VALUES (?, ?, ?, ?, 'pending', ?)""",
                (aid, session_id, tool_name, prompt, now),
            )
        return {
            "approval_id": aid,
            "session_id": session_id,
            "tool_name": tool_name,
            "prompt": prompt,
            "status": "pending",
            "created_at": now,
        }

    @staticmethod
    def _insert_pending_job(
        conn: sqlite3.Connection, jid: str, session_id: str, prompt: str, due_at: float,
        meta: dict[str, Any], now: float, series_id: str | None, interval_s: float | None,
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

    @staticmethod
    def _normalize_script_spec(script: Mapping[str, Any]) -> dict[str, Any]:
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
        if clean_cron is not None:
            payload["cron_expr"] = clean_cron
        if completion is not None:
            payload["completion"] = normalize_completion(completion)
        if missed_runs is not None:
            payload["missed_runs"] = _normalize_missed_runs(missed_runs, cron_expr=clean_cron)
        if script is not None:
            payload["script"] = self._normalize_script_spec(script)
        return self.create_approval(session_id, "schedule-proposal", json.dumps(payload))

    def get_approval(self, approval_id: str) -> dict[str, Any] | None:
        """Get an approval by ID for owner authorization checking."""
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone()
        return dict(row) if row is not None else None

    def resolve_approval(
        self, approval_id: str, *, decision: str, note: str = "", allow_schedule_approval: bool = False,
    ) -> dict[str, Any] | None:
        now = time.time()
        status = "approved" if decision.lower() in ("approve", "approved", "allow", "allow_always", "always", "yes") else "denied"
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM approvals WHERE approval_id = ? AND status = 'pending'", (approval_id,),
            ).fetchone()
            if row is None:
                return None
            job_id = None
            if row["tool_name"] == "schedule-proposal":
                if not allow_schedule_approval:
                    return None
                if status == "approved":
                    payload = json.loads(row["prompt"])
                    interval = payload.get("interval_s")
                    cron_expr = payload.get("cron_expr")
                    job_id = f"job_{approval_id}"
                    series_id = f"series_{approval_id}" if (interval is not None or cron_expr) else None
                    if cron_expr:
                        meta: dict[str, Any] = {
                            "series_id": series_id, "cron_expr": cron_expr, "fire_seq": 0,
                            "recurrence": {"kind": "cron", "cron_expr": cron_expr},
                        }
                    elif interval is not None:
                        meta = {
                            "series_id": series_id, "interval_s": interval, "fire_seq": 0,
                            "recurrence": {"kind": "fixed_delay", "interval_s": interval},
                        }
                    else:
                        meta = {}
                    for field in ("completion", "missed_runs", "script"):
                        if field in payload:
                            meta[field] = payload[field]
                    self._insert_pending_job(
                        conn, job_id, row["session_id"], payload["prompt"], payload["due_at"],
                        meta, now, series_id, interval, cron_expr,
                    )
            conn.execute(
                "UPDATE approvals SET status = ?, decision = ?, note = ?, resolved_at = ? WHERE approval_id = ?",
                (status, decision, note, now, approval_id),
            )
            resolved = dict(row) | {"status": status, "decision": decision, "note": note, "resolved_at": now}
            return resolved if job_id is None else resolved | {"job_id": job_id}

    def list_pending_approvals(self, *, session_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            if session_id:
                rows = conn.execute(
                    "SELECT * FROM approvals WHERE status = 'pending' AND session_id = ? ORDER BY created_at ASC",
                    (session_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM approvals WHERE status = 'pending' ORDER BY created_at ASC"
                ).fetchall()
        return [dict(r) for r in rows]

    # ── Agent-to-Agent Direct Messaging Bus (SQLite WAL) ───────────────────

    def send_agent_message(
        self,
        *,
        from_agent: str,
        to_agent: str,
        body: str,
        kind: str = "notice",
        subject: str = "",
        metadata: dict[str, Any] | None = None,
        reply_to: str | None = None,
    ) -> dict[str, Any]:
        """Persist a direct peer-agent message (never touches the owner's master chat log)."""
        clean_from = (from_agent or "peer").strip()[:64]
        clean_to = (to_agent or "jaeger").strip()[:64]
        clean_kind = (kind or "notice").strip()[:32]
        clean_subject = (subject or "").strip()[:160]
        clean_body = (body or "").strip()
        if not clean_body:
            raise ValueError("Agent message body is required.")
        msg_id = f"amsg_{uuid.uuid4().hex[:12]}"
        now = time.time()
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO agent_messages(
                    message_id, from_agent, to_agent, kind, subject, body,
                    metadata_json, status, reply_to, reply_body, acked_by, created_at, acked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'unread', ?, '', '', ?, NULL)
                """,
                (msg_id, clean_from, clean_to, clean_kind, clean_subject, clean_body, meta_json, reply_to, now),
            )
        return {
            "message_id": msg_id,
            "from_agent": clean_from,
            "to_agent": clean_to,
            "kind": clean_kind,
            "subject": clean_subject,
            "body": clean_body,
            "metadata": metadata or {},
            "status": "unread",
            "reply_to": reply_to,
            "reply_body": "",
            "acked_by": "",
            "created_at": now,
            "acked_at": None,
        }

    def list_agent_messages(
        self,
        *,
        to_agent: str | None = None,
        from_agent: str | None = None,
        status: str | None = None,
        kind: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if to_agent:
            clauses.append("(to_agent = ? OR to_agent = 'all')")
            params.append(to_agent.strip())
        if from_agent:
            clauses.append("from_agent = ?")
            params.append(from_agent.strip())
        if status:
            clauses.append("status = ?")
            params.append(status.strip())
        if kind:
            clauses.append("kind = ?")
            params.append(kind.strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        lim = max(1, min(int(limit), 200))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM agent_messages {where} ORDER BY created_at DESC LIMIT ?",
                (*params, lim),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            try:
                item["metadata"] = json.loads(item.pop("metadata_json", "{}") or "{}")
            except Exception:  # noqa: BLE001
                item["metadata"] = {}
            out.append(item)
        return out

    def count_unread_agent_messages(self, to_agent: str = "jaeger") -> int:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM agent_messages WHERE (to_agent = ? OR to_agent = 'all') AND status = 'unread'",
                (to_agent.strip(),),
            ).fetchone()
        return int(row["n"]) if row else 0

    def office_message_presence(self, roster_ids: set[str], now: float) -> dict[str, Any]:
        """Read inbox counts and corroborated handoffs without exposing message bodies."""
        if not roster_ids:
            return {"unread": {}, "handoffs": []}
        # A reply or a recipient's substantive acknowledgement proves two-way activity.
        with self._lock, self._connect() as conn:
            unread = conn.execute(
                "SELECT to_agent, COUNT(*) AS count FROM agent_messages WHERE status = 'unread' GROUP BY to_agent"
            ).fetchall()
            rows = conn.execute(
                """SELECT m.message_id, m.from_agent, m.to_agent, m.created_at AS at
                   FROM agent_messages m JOIN agent_messages origin ON origin.message_id = m.reply_to
                   WHERE m.created_at >= ? AND origin.from_agent = m.to_agent AND origin.to_agent = m.from_agent
                   UNION ALL
                   SELECT message_id, from_agent, to_agent, acked_at AS at FROM agent_messages
                   WHERE acked_at >= ? AND acked_by = to_agent AND reply_body <> ''
                   ORDER BY at DESC LIMIT 40""",
                (now - 40, now - 40),
            ).fetchall()
        seen = set()
        handoffs = []
        for row in rows:
            pair = tuple(sorted((row["from_agent"], row["to_agent"])))
            if pair[0] == pair[1] or pair in seen or not roster_ids.issuperset(pair):
                continue
            seen.add(pair)
            handoffs.append({"id": row["message_id"], "participants": list(pair), "expiresAt": row["at"] + 40})
        return {"unread": {row["to_agent"]: row["count"] for row in unread if row["to_agent"] in roster_ids}, "handoffs": handoffs}

    def ack_agent_message(
        self,
        message_id: str,
        *,
        acked_by: str = "jaeger",
        reply_body: str = "",
    ) -> dict[str, Any] | None:
        now = time.time()
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM agent_messages WHERE message_id = ?",
                (message_id,),
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                """
                UPDATE agent_messages
                   SET status = 'acked', acked_by = ?, reply_body = ?, acked_at = ?
                 WHERE message_id = ?
                """,
                ((acked_by or "jaeger").strip()[:64], (reply_body or "").strip(), now, message_id),
            )
            updated = dict(row) | {
                "status": "acked",
                "acked_by": (acked_by or "jaeger").strip()[:64],
                "reply_body": (reply_body or "").strip(),
                "acked_at": now,
            }
            try:
                updated["metadata"] = json.loads(updated.pop("metadata_json", "{}") or "{}")
            except Exception:  # noqa: BLE001
                updated["metadata"] = {}
            return updated


__all__ = ["MAIN_CHAT_SESSION_ID", "GatewayStore", "RequestConflictError"]
