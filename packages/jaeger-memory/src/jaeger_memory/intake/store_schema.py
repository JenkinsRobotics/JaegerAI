"""Unified Knowledge Intake SQLite ledger (KI-0 + KI-2 + KI-3b + KI-4).

One local-only database at ``~/.jaeger/intake/intake.sqlite3`` (override with
``JAEGER_INTAKE_DB`` or ``JAEGER_STATE_DIR``). WAL mode, 0o700 directory, all 14
built-in catalog sources off by default, atomic item+watermark commits, FTS5 +
embeddings, keep-and-mark-missing pass tracking, and zero send paths.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

from .redact import content_hash, normalize_text, redact_payload, redact_text, sanitize_item, scrub_item_text, scrub_people

SCHEMA_VERSION = 1
INTAKE_SCHEMA_VERSION = 1
BATCH = 200

CURSOR_KINDS = ("live", "backfill")
LANES = CURSOR_KINDS

SOURCE_STATUSES = ("idle", "ok", "needs_permission", "unavailable")
PERMISSION_STATES = ("unknown", "granted", "denied")

TRIAGE_PENDING = "pending"
TRIAGE_ACTION = "action"
TRIAGE_KNOWLEDGE = "knowledge"
TRIAGE_JUNK = "junk"
TRIAGE_ERROR = "error"
TRIAGE_STATES = (TRIAGE_PENDING, TRIAGE_ACTION, TRIAGE_KNOWLEDGE, TRIAGE_JUNK, TRIAGE_ERROR)

DRAFT_STATUSES = ("draft", "approved", "discarded")

MAX_ITEM_TEXT_CHARS = 60_000
MAX_PEOPLE = 64

SOURCE_KINDS: tuple[str, ...] = (
    "mail",
    "messages",
    "calendar",
    "notes",
    "reminders",
    "documents",
    "desktop",
    "downloads",
    "nas_personal",
    "nas_robotics",
    "gdrive",
    "icloud",
    "onedrive",
    "ai_chats",
)

SOURCE_LABELS: dict[str, str] = {
    "mail": "Apple Mail (all accounts)",
    "messages": "Messages / iMessage",
    "calendar": "Calendar",
    "notes": "Notes",
    "reminders": "Reminders",
    "documents": "Documents",
    "desktop": "Desktop",
    "downloads": "Downloads",
    "nas_personal": "NAS Personal-Drive",
    "nas_robotics": "NAS robotics share",
    "gdrive": "Google Drive",
    "icloud": "iCloud Drive",
    "onedrive": "OneDrive Personal",
    "ai_chats": "Old AI chat histories",
}

SOURCE_CATALOG: tuple[dict[str, str], ...] = (
    {"source": "mail", "label": "Apple Mail (all accounts)", "kind": "mail"},
    {"source": "messages", "label": "Messages / iMessage", "kind": "messages"},
    {"source": "calendar", "label": "Calendar", "kind": "calendar"},
    {"source": "notes", "label": "Notes", "kind": "notes"},
    {"source": "reminders", "label": "Reminders", "kind": "reminders"},
    {"source": "documents", "label": "Documents", "kind": "files"},
    {"source": "desktop", "label": "Desktop", "kind": "files"},
    {"source": "downloads", "label": "Downloads", "kind": "files"},
    {"source": "nas_personal", "label": "NAS personal share", "kind": "files"},
    {"source": "nas_robotics", "label": "NAS robotics share", "kind": "files"},
    {"source": "gdrive", "label": "Google Drive", "kind": "cloud"},
    {"source": "icloud", "label": "iCloud Drive", "kind": "cloud"},
    {"source": "onedrive", "label": "OneDrive Personal", "kind": "cloud"},
    {"source": "ai_chats", "label": "Old AI chat histories", "kind": "ai_chats"},
)

SPEC_COLUMNS: dict[str, tuple[str, ...]] = {
    "items": (
        "item_id", "source", "source_id", "thread_id", "ts", "people_json",
        "title", "text", "content_hash", "link", "attachments_json",
        "lane", "triage_state", "triaged_at", "triage_model", "triage_json",
    ),
    "sources": ("enabled", "status", "last_error", "permission_state"),
    "watermarks": ("source_id", "cursor", "updated_at"),
    "identities": ("handle", "kind", "person_key", "registry_person_id"),
    "actions": ("item_id", "board_item_id", "kind"),
    "drafts": ("item_id", "channel", "recipient", "body", "status"),
    "knowledge_writes": ("item_id", "wiki_path", "fact_hash"),
    "backfill_progress": ("source_id", "cursor", "done", "total"),
}

_UNSET = object()


class IntakeError(Exception):
    """Base class for intake store errors."""


class UnknownSource(IntakeError, ValueError):
    """Raised when a source id was never registered."""


class SourceDisabled(IntakeError):
    """Raised when ingestion is attempted for a source that is switched off."""


@dataclass(frozen=True)
class CommitResult:
    """Outcome of one atomic ingest batch."""

    added: int = 0
    duplicates: int = 0
    updated: int = 0
    cursor: Any = None
    item_ids: tuple[str, ...] = ()

    @property
    def total(self) -> int:
        return self.added + self.duplicates + self.updated

    def as_dict(self) -> dict[str, Any]:
        return {
            "added": self.added,
            "duplicates": self.duplicates,
            "updated": self.updated,
            "cursor": self.cursor,
            "item_ids": list(self.item_ids),
        }


def catalog_source_id(kind: str) -> str:
    """Switch id of a kind built-in row."""
    return f"{kind}:all"


def catalog_specs(kinds: Iterable[str] = SOURCE_KINDS) -> list[dict[str, Any]]:
    return [
        {"source_id": catalog_source_id(kind), "kind": kind, "label": SOURCE_LABELS.get(kind, kind)}
        for kind in kinds
    ]


def _default_state_dir() -> Path:
    root = os.environ.get("JAEGER_STATE_DIR") or "~/.jaeger"
    return Path(root).expanduser()


def default_intake_db_path() -> Path:
    override = os.environ.get("JAEGER_INTAKE_DB")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".jaeger" / "intake" / "intake.sqlite3"


def default_intake_path(state_dir: Path | str | None = None) -> Path:
    if state_dir is not None:
        return Path(state_dir).expanduser() / "intake" / "intake.sqlite3"
    return default_intake_db_path()


def default_db_path(base: Path | str | None = None) -> Path:
    if base is not None:
        return Path(base).expanduser() / "intake" / "intake.sqlite3"
    return default_intake_path()


def stable_item_id(source: str, source_id: str) -> str:
    """Stable hash of (source, source_id) — the dedupe key across re-reads."""
    return hashlib.sha256(f"{source}\x00{source_id}".encode("utf-8")).hexdigest()[:40]


item_id_for = stable_item_id


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _load(raw: Any, *, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        return default


def _list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _text(value: Any) -> str | None:
    if value is None:
        return None
    s = str(value)
    return s if s != "" else None


def _num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return None


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _identity_id(kind: str, handle: str) -> str:
    return _digest(f"{kind}:{handle.strip().lower()}")


def _people_text(people_json: Any) -> str:
    people = _load(people_json, default=[])
    parts: list[str] = []
    if isinstance(people, list):
        for p in people:
            if isinstance(p, Mapping):
                for k in ("display", "handle", "name"):
                    v = p.get(k)
                    if v:
                        parts.append(str(v))
    return " ".join(parts)


_PASS_INDEXES = (
    "CREATE INDEX IF NOT EXISTS items_source_pass ON items (source, last_seen_pass)",
    "CREATE INDEX IF NOT EXISTS items_source_hash ON items (source, content_hash)",
)

_SCHEMA_SQL = (
    """CREATE TABLE IF NOT EXISTS intake_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS sources (
        source_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL DEFAULT '',
        label TEXT NOT NULL DEFAULT '',
        root TEXT NOT NULL DEFAULT '',
        enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0, 1)),
        status TEXT NOT NULL DEFAULT 'idle',
        permission_state TEXT NOT NULL DEFAULT 'unknown' CHECK (permission_state IN ('unknown', 'granted', 'denied')),
        last_error TEXT,
        last_poll_at REAL NOT NULL DEFAULT 0,
        config_json TEXT NOT NULL DEFAULT '{}',
        pass_count INTEGER NOT NULL DEFAULT 0,
        created_at REAL NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS watermarks (
        source_id TEXT NOT NULL,
        cursor_kind TEXT NOT NULL,
        cursor TEXT NOT NULL,
        updated_at REAL NOT NULL,
        PRIMARY KEY (source_id, cursor_kind)
    )""",
    """CREATE TABLE IF NOT EXISTS identities (
        identity_id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        handle TEXT NOT NULL,
        person_key TEXT NOT NULL,
        registry_person_id TEXT,
        display_name TEXT,
        created_at REAL NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL DEFAULT 0,
        UNIQUE (kind, handle)
    )""",
    """CREATE TABLE IF NOT EXISTS items (
        item_id TEXT PRIMARY KEY,
        source_account TEXT NOT NULL DEFAULT '',
        source TEXT NOT NULL,
        source_id TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'item',
        thread_id TEXT,
        ts REAL,
        people_json TEXT NOT NULL DEFAULT '[]',
        title TEXT DEFAULT '',
        text TEXT DEFAULT '',
        content_hash TEXT DEFAULT '',
        link TEXT DEFAULT '',
        attachments_json TEXT NOT NULL DEFAULT '[]',
        payload_json TEXT NOT NULL DEFAULT '{}',
        extra_json TEXT NOT NULL DEFAULT '{}',
        meta TEXT NOT NULL DEFAULT '{}',
        redacted INTEGER NOT NULL DEFAULT 0,
        lane TEXT NOT NULL DEFAULT 'live',
        triage_state TEXT NOT NULL DEFAULT 'pending' CHECK (triage_state IN ('pending', 'action', 'knowledge', 'junk', 'error')),
        triaged_at REAL,
        triage_model TEXT,
        triage_json TEXT,
        last_seen_pass INTEGER,
        last_seen_at INTEGER,
        created_pass INTEGER,
        missing_since INTEGER,
        moved_to TEXT,
        created_at REAL NOT NULL DEFAULT 0,
        ingested_at REAL NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL DEFAULT 0,
        UNIQUE (source, source_id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_items_source_ts ON items(source, ts)",
    "CREATE INDEX IF NOT EXISTS idx_items_hash ON items(content_hash)",
    "CREATE INDEX IF NOT EXISTS idx_items_triage ON items(triage_state)",
    """CREATE TABLE IF NOT EXISTS item_links (
        content_hash TEXT NOT NULL,
        item_id TEXT NOT NULL,
        PRIMARY KEY (content_hash, item_id)
    ) WITHOUT ROWID""",
    """CREATE VIRTUAL TABLE IF NOT EXISTS items_fts USING fts5(
        item_id UNINDEXED, title, text, people
    )""",
    """CREATE TABLE IF NOT EXISTS embeddings (
        item_id TEXT NOT NULL,
        chunk INTEGER NOT NULL DEFAULT 0,
        vector BLOB NOT NULL,
        model TEXT NOT NULL DEFAULT '',
        PRIMARY KEY (item_id, chunk)
    )""",
    """CREATE TABLE IF NOT EXISTS actions (
        action_id TEXT PRIMARY KEY,
        item_id TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'proposed',
        board_item_id TEXT,
        dedupe_key TEXT NOT NULL UNIQUE,
        payload_json TEXT NOT NULL DEFAULT '{}',
        created_at REAL NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS drafts (
        draft_id TEXT PRIMARY KEY,
        item_id TEXT,
        channel TEXT,
        recipient TEXT,
        subject TEXT,
        body TEXT NOT NULL DEFAULT '',
        status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'approved', 'discarded')),
        dedupe_key TEXT NOT NULL UNIQUE,
        created_at REAL NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS drafts_item ON drafts (item_id)",
    """CREATE TABLE IF NOT EXISTS knowledge_writes (
        write_id TEXT PRIMARY KEY,
        item_id TEXT NOT NULL,
        wiki_path TEXT NOT NULL,
        fact_hash TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        created_at REAL NOT NULL DEFAULT 0,
        UNIQUE (item_id, wiki_path)
    )""",
    """CREATE TABLE IF NOT EXISTS backfill_progress (
        source_id TEXT PRIMARY KEY,
        phase TEXT NOT NULL DEFAULT 'idle',
        cursor TEXT,
        done INTEGER NOT NULL DEFAULT 0,
        total INTEGER,
        finished INTEGER NOT NULL DEFAULT 0,
        updated_at REAL NOT NULL DEFAULT 0
    )""",
)


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {str(row[1]) for row in rows}


def migrate_schema(conn: sqlite3.Connection) -> None:
    """Idempotently add KI-3b pass/missing columns and indexes to any intake DB."""
    existing = _table_columns(conn, "items")
    if existing:
        for name, decl in (
            ("last_seen_pass", "INTEGER"),
            ("last_seen_at", "INTEGER"),
            ("created_pass", "INTEGER"),
            ("missing_since", "INTEGER"),
            ("moved_to", "TEXT"),
        ):
            if name not in existing:
                conn.execute(f"ALTER TABLE items ADD COLUMN {name} {decl}")
    src_cols = _table_columns(conn, "sources")
    if src_cols and "pass_count" not in src_cols:
        conn.execute("ALTER TABLE sources ADD COLUMN pass_count INTEGER NOT NULL DEFAULT 0")
    if existing:
        for statement in _PASS_INDEXES:
            conn.execute(statement)


