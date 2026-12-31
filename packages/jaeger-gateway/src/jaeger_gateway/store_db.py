"""Shared WAL SQLite connection, lock, schema initialization & core predicates for GatewayStore."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any, Mapping

from .awake import SCHEMA as AWAKE_SCHEMA
from .routine_history import SCHEMA as ROUTINE_HISTORY_SCHEMA
from .work_review import SCHEMA as WORK_REVIEW_SCHEMA

logger = logging.getLogger(__name__)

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
        logger.debug("Suppressed exception", exc_info=True)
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


_CORE_SCHEMA = """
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
CREATE TABLE IF NOT EXISTS nexus_preferences (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dispatch_home (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    session_id TEXT NOT NULL REFERENCES sessions(session_id) ON DELETE RESTRICT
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
    admitted_prompt TEXT,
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
    execution_generation INTEGER NOT NULL DEFAULT 1,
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
CREATE TABLE IF NOT EXISTS openai_responses (
    response_id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    previous_response_id TEXT,
    model TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'completed',
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    FOREIGN KEY(session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_openai_responses_session
    ON openai_responses(session_id, created_at DESC);
CREATE TABLE IF NOT EXISTS objectives (
    sid TEXT,
    rid TEXT,
    agent TEXT,
    label TEXT,
    done INTEGER,
    total INTEGER,
    state TEXT,
    updated REAL,
    PRIMARY KEY(sid, rid)
);
CREATE INDEX IF NOT EXISTS idx_objectives_agent_updated
    ON objectives(agent, updated DESC);
CREATE TABLE IF NOT EXISTS store_migrations (
    key TEXT PRIMARY KEY,
    applied_at REAL NOT NULL
);
"""


class StoreDatabase:
    """Single canonical SQLite WAL connection, lock, and schema initializer."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._fts_ready = False
        self._files_fts_ready = False
        self.init_db()
        self.migrate_legacy_objectives()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=15000;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.create_function(
                "result_json_is_complete", 1, _result_json_is_complete, deterministic=True
            )
            with conn:
                yield conn
        finally:
            conn.close()

    def init_db(self) -> None:
        with self._lock, self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.executescript(WORK_REVIEW_SCHEMA)
            conn.executescript(_CORE_SCHEMA)
            conn.executescript(AWAKE_SCHEMA)
            conn.executescript(ROUTINE_HISTORY_SCHEMA)
            journal_cols = {r["name"] for r in conn.execute("PRAGMA table_info(awake_work)")}
            if "pinned" not in journal_cols:
                conn.execute("ALTER TABLE awake_work ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
            if "reviewed_at" not in journal_cols:
                conn.execute("ALTER TABLE awake_work ADD COLUMN reviewed_at REAL")
            if "assessment" not in journal_cols:
                conn.execute("ALTER TABLE awake_work ADD COLUMN assessment TEXT")
            request_cols = {row["name"] for row in conn.execute("PRAGMA table_info(requests)")}
            if "journal_eligible" not in request_cols:
                # Legacy links retain their evidence, but their turn identity cannot be proven.
                conn.execute("ALTER TABLE requests ADD COLUMN journal_eligible INTEGER NOT NULL DEFAULT 0")
            if "admitted_prompt" not in request_cols:
                conn.execute("ALTER TABLE requests ADD COLUMN admitted_prompt TEXT")
            approval_cols = {row["name"] for row in conn.execute("PRAGMA table_info(approvals)")}
            if "execution_generation" not in approval_cols:
                conn.execute("ALTER TABLE approvals ADD COLUMN execution_generation INTEGER NOT NULL DEFAULT 1")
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

    def migrate_legacy_objectives(self, legacy_path: Path | str | None = None) -> int:
        """One-time, idempotent migration of rows from legacy shared_objectives.sqlite3."""
        source = (
            Path(legacy_path).expanduser().resolve()
            if legacy_path is not None
            else (self.db_path.parent / "shared_objectives.sqlite3").resolve()
        )
        if source == self.db_path or not source.is_file():
            return 0
        marker_key = f"legacy_objectives_migrated:{source}"
        with self._lock, self.connect() as conn:
            already = conn.execute(
                "SELECT 1 FROM store_migrations WHERE key = ?",
                (marker_key,),
            ).fetchone()
            if already is not None:
                return 0
        rows: list[tuple[Any, ...]] = []
        try:
            with closing(sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=5.0)) as legacy_conn:
                has_table = legacy_conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'objectives'"
                ).fetchone()
                if has_table is not None:
                    rows = list(
                        legacy_conn.execute(
                            "SELECT sid, rid, agent, label, done, total, state, updated FROM objectives"
                        ).fetchall()
                    )
        except sqlite3.Error:
            logger.warning("Failed to read legacy shared_objectives database %s", source, exc_info=True)
            return 0
        inserted = 0
        with self._lock, self.connect() as conn:
            already = conn.execute(
                "SELECT 1 FROM store_migrations WHERE key = ?",
                (marker_key,),
            ).fetchone()
            if already is not None:
                return 0
            for row in rows:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO objectives(sid, rid, agent, label, done, total, state, updated) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    row,
                )
                if cur.rowcount:
                    inserted += 1
            conn.execute(
                "INSERT OR IGNORE INTO store_migrations(key, applied_at) VALUES (?, ?)",
                (marker_key, time.time()),
            )
        return inserted
