# health: allow JH009 -- merged 0.0.9-dev intake module; follow-up split tracked separately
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


class IntakeStore:
    """Unified SQLite ledger for Knowledge Intake (KI-0, KI-2, KI-3b, KI-4)."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        state_dir: Path | str | None = None,
        seed_catalog: bool = True,
        register_catalog: bool = True,
    ) -> None:
        seed_catalog = bool(seed_catalog and register_catalog)
        if db_path is not None:
            self._db_path = Path(db_path).expanduser()
        else:
            self._db_path = default_intake_path(state_dir)
        self._lock = threading.RLock()
        parent = self._db_path.parent
        existed = parent.exists()
        parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if not existed:
            try:
                os.chmod(parent, 0o700)
            except OSError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
                pass
        self._legacy_ki3 = False
        self._conn = self._connect()
        self._init_schema(seed_catalog=seed_catalog)

    @property
    def db_path(self) -> Path:
        return self._db_path

    @property
    def path(self) -> Path:
        return self._db_path

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
                pass

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    @contextmanager
    def _session(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except BaseException:
                if self._conn.in_transaction:
                    self._conn.rollback()
                raise

    def _src_pk(self) -> str:
        return "source" if self._legacy_ki3 else "source_id"

    def _fts_cols(self) -> list[str]:
        rows = self._conn.execute("PRAGMA table_info(items_fts)").fetchall()
        return [str(r[1]) for r in rows]

    def _sync_fts(self, conn: sqlite3.Connection, item_id: str, title: str, text: str, people: str = "") -> None:
        conn.execute("DELETE FROM items_fts WHERE item_id = ?", (item_id,))
        cols = [str(r[1]) for r in conn.execute("PRAGMA table_info(items_fts)").fetchall()]
        if "people" in cols:
            conn.execute(
                "INSERT INTO items_fts (item_id, title, text, people) VALUES (?, ?, ?, ?)",
                (item_id, title or "", text or "", people or ""),
            )
        else:
            conn.execute(
                "INSERT INTO items_fts (title, text, item_id) VALUES (?, ?, ?)",
                (title or "", text or "", item_id),
            )

    def _init_schema(self, *, seed_catalog: bool = True) -> None:
        with self._lock:
            conn = self._conn
            src_cols = _table_columns(conn, "sources")
            if src_cols and "source" in src_cols and "source_id" not in src_cols:
                self._legacy_ki3 = True
                migrate_schema(conn)
                conn.commit()
                return
            for statement in _SCHEMA_SQL:
                conn.execute(statement)
            migrate_schema(conn)
            conn.execute("INSERT OR IGNORE INTO intake_meta (key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),))
            conn.execute("INSERT OR IGNORE INTO kv (key, value) VALUES ('schema_version', ?)", (str(INTAKE_SCHEMA_VERSION),))
            conn.execute("INSERT OR IGNORE INTO kv (key, value) VALUES ('intake_pause', '0')")
            if seed_catalog:
                now = time.time()
                for spec in catalog_specs():
                    conn.execute(
                        """INSERT OR IGNORE INTO sources(
                               source_id, kind, label, root, enabled, status, permission_state,
                               config_json, created_at, updated_at
                           ) VALUES (?, ?, ?, '', 0, 'idle', 'unknown', '{}', ?, ?)""",
                        (spec["source_id"], spec["kind"], spec["label"], now, now),
                    )
            conn.commit()

    # ------------------------------------------------------------------ sources
    def _resolve_source_id(self, conn: sqlite3.Connection, source_id: str) -> str | None:
        pk = self._src_pk()
        row = conn.execute(f"SELECT {pk} FROM sources WHERE {pk} = ?", (source_id,)).fetchone()
        if row is not None:
            return str(row[0])
        if not self._legacy_ki3 and ":" not in source_id:
            cat = catalog_source_id(source_id)
            row = conn.execute("SELECT source_id FROM sources WHERE source_id = ?", (cat,)).fetchone()
            if row is not None:
                return str(row[0])
        return None

    def _require_source(self, conn: sqlite3.Connection, source_id: str) -> sqlite3.Row:
        resolved = self._resolve_source_id(conn, source_id)
        if resolved is None:
            raise UnknownSource(f"unknown intake source: {source_id}")
        pk = self._src_pk()
        return conn.execute(f"SELECT * FROM sources WHERE {pk} = ?", (resolved,)).fetchone()

    def _source_row(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        if self._legacy_ki3:
            src = str(d.get("source") or "")
            return {
                "source_id": src, "source": src, "name": src, "kind": src, "label": src,
                "root": str(d.get("root") or ""), "enabled": bool(d.get("enabled")),
                "status": str(d.get("status") or "unknown"), "permission_state": "unknown",
                "permission": "unknown", "last_error": d.get("last_error"), "last_poll_at": 0.0,
                "config": {}, "pass_count": int(d.get("pass_count") or 0),
                "created_at": d.get("updated_at"), "updated_at": d.get("updated_at"),
            }
        sid = str(d["source_id"])
        kind = str(d.get("kind") or (sid.split(":", 1)[0] if ":" in sid else sid))
        bare = kind if sid == catalog_source_id(kind) else sid
        perm = str(d.get("permission_state") or "unknown")
        return {
            "source_id": sid, "source": bare, "name": bare, "kind": kind,
            "label": str(d.get("label") or bare), "root": str(d.get("root") or ""),
            "enabled": bool(d.get("enabled")), "status": str(d.get("status") or "idle"),
            "permission_state": perm, "permission": perm, "last_error": d.get("last_error"),
            "last_poll_at": float(d.get("last_poll_at") or 0.0),
            "config": _load(d.get("config_json"), default={}),
            "pass_count": int(d.get("pass_count") or 0),
            "created_at": d.get("created_at"), "updated_at": d.get("updated_at"),
        }

    def ensure_source(self, source_id: str, *, kind: str | None = None, label: str | None = None, config: Mapping[str, Any] | None = None) -> dict[str, Any]:
        if not source_id or ":" not in source_id:
            raise ValueError(f"source_id must be '<kind>:<account>', got {source_id!r}")
        prefix = source_id.split(":", 1)[0]
        if kind is not None and kind != prefix:
            raise ValueError(f"source_id {source_id!r} does not match kind {kind!r}")
        src_kind = kind or prefix
        src_label = label or SOURCE_LABELS.get(src_kind, source_id)
        now = time.time()
        with self._lock:
            self._conn.execute(
                """INSERT OR IGNORE INTO sources(
                       source_id, kind, label, root, enabled, status, permission_state,
                       config_json, created_at, updated_at
                   ) VALUES (?, ?, ?, '', 0, 'idle', 'unknown', ?, ?, ?)""",
                (source_id, src_kind, src_label, _json(dict(config or {})), now, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM sources WHERE source_id = ?", (source_id,)).fetchone()
        return self._source_row(row)

    def register_sources(self, specs: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        return [self.ensure_source(str(s["source_id"]), kind=s.get("kind"), label=s.get("label"), config=s.get("config")) for s in specs]

    def register_source(self, source: str, root: str | Path, *, enabled: bool = False) -> None:
        now = int(time.time())
        with self._lock:
            if self._legacy_ki3:
                self._conn.execute(
                    """INSERT INTO sources (source, root, enabled, status, updated_at) VALUES (?, ?, ?, 'unknown', ?)
                       ON CONFLICT(source) DO UPDATE SET root = excluded.root, updated_at = excluded.updated_at""",
                    (source, str(root), int(bool(enabled)), now),
                )
            else:
                resolved = self._resolve_source_id(self._conn, source)
                if resolved is not None:
                    self._conn.execute("UPDATE sources SET root = ?, updated_at = ? WHERE source_id = ?", (str(root), now, resolved))
                    if enabled:
                        self._conn.execute("UPDATE sources SET enabled = 1, updated_at = ? WHERE source_id = ?", (now, resolved))
                else:
                    self._conn.execute(
                        """INSERT INTO sources (source_id, kind, label, root, enabled, status, permission_state, created_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, 'unknown', 'unknown', ?, ?)""",
                        (source, source.split(":", 1)[0], source, str(root), int(bool(enabled)), now, now),
                    )
            self._conn.commit()

    def get_source(self, source_id: str) -> dict[str, Any] | None:
        with self._lock:
            resolved = self._resolve_source_id(self._conn, source_id)
            if resolved is None:
                return None
            pk = self._src_pk()
            row = self._conn.execute(f"SELECT * FROM sources WHERE {pk} = ?", (resolved,)).fetchone()
        return self._source_row(row) if row is not None else None

    def list_sources(self) -> list[dict[str, Any]]:
        pk = self._src_pk()
        with self._lock:
            rows = self._conn.execute(f"SELECT * FROM sources ORDER BY {pk}").fetchall()
        return [self._source_row(r) for r in rows]

    def set_enabled(self, source_id: str, enabled: bool, *, actor: str = "owner") -> dict[str, Any]:
        if actor != "owner":
            raise PermissionError("Only the owner may toggle intake sources.")
        with self._lock:
            row = self._require_source(self._conn, source_id)
            pk = self._src_pk()
            resolved = str(row[pk])
            self._conn.execute(f"UPDATE sources SET enabled = ?, updated_at = ? WHERE {pk} = ?", (1 if enabled else 0, time.time(), resolved))
            self._conn.commit()
            updated = self._conn.execute(f"SELECT * FROM sources WHERE {pk} = ?", (resolved,)).fetchone()
        return self._source_row(updated)

    def is_enabled(self, source_id: str) -> bool:
        src = self.get_source(source_id)
        return bool(src["enabled"]) if src is not None else False

    def enabled_sources(self) -> list[str]:
        return [s["source"] for s in self.list_sources() if s["enabled"]]

    def record_source_state(self, source_id: str, status: str, *, error: str | None = None) -> dict[str, Any]:
        if status not in SOURCE_STATUSES:
            raise ValueError(f"status must be one of {SOURCE_STATUSES}, got {status!r}")
        masked_err = redact_text(error) if error is not None else None
        with self._lock:
            row = self._require_source(self._conn, source_id)
            pk = self._src_pk()
            resolved = str(row[pk])
            self._conn.execute(f"UPDATE sources SET status = ?, last_error = ?, updated_at = ? WHERE {pk} = ?", (status, masked_err, time.time(), resolved))
            self._conn.commit()
            updated = self._conn.execute(f"SELECT * FROM sources WHERE {pk} = ?", (resolved,)).fetchone()
        return self._source_row(updated)

    def set_source_status(self, source: str, status: str, *, error: str = "", permission: str | None = None, polled: bool = False) -> dict[str, Any]:
        now = time.time()
        masked_err = redact_text(error) if error else None
        with self._lock:
            row = self._require_source(self._conn, source)
            pk = self._src_pk()
            resolved = str(row[pk])
            if permission is not None and permission in PERMISSION_STATES:
                self._conn.execute(f"UPDATE sources SET permission_state = ? WHERE {pk} = ?", (permission, resolved))
            if polled:
                self._conn.execute(f"UPDATE sources SET status = ?, last_error = ?, last_poll_at = ?, updated_at = ? WHERE {pk} = ?", (status, masked_err, now, now, resolved))
            else:
                self._conn.execute(f"UPDATE sources SET status = ?, last_error = ?, updated_at = ? WHERE {pk} = ?", (status, masked_err, now, resolved))
            self._conn.commit()
            updated = self._conn.execute(f"SELECT * FROM sources WHERE {pk} = ?", (resolved,)).fetchone()
        return self._source_row(updated)

    def set_status(self, source: str, status: str, error: str | None = None) -> None:
        now = int(time.time())
        masked = redact_text(error) if error else None
        with self._lock:
            resolved = self._resolve_source_id(self._conn, source)
            if resolved is None:
                return
            pk = self._src_pk()
            self._conn.execute(f"UPDATE sources SET status = ?, last_error = ?, updated_at = ? WHERE {pk} = ?", (status, masked, now, resolved))
            self._conn.commit()

    def source_status(self, source: str) -> dict[str, Any] | None:
        return self.get_source(source)

    def set_permission_state(self, source_id: str, permission_state: str) -> dict[str, Any]:
        if permission_state not in PERMISSION_STATES:
            raise ValueError(f"permission_state must be one of {PERMISSION_STATES}, got {permission_state!r}")
        with self._lock:
            row = self._require_source(self._conn, source_id)
            pk = self._src_pk()
            resolved = str(row[pk])
            self._conn.execute(f"UPDATE sources SET permission_state = ?, updated_at = ? WHERE {pk} = ?", (permission_state, time.time(), resolved))
            self._conn.commit()
            updated = self._conn.execute(f"SELECT * FROM sources WHERE {pk} = ?", (resolved,)).fetchone()
        return self._source_row(updated)

    def set_source(self, name: str, *, status: str, error: str | None = None, enabled: bool | None = None) -> None:
        now = time.time()
        err = redact_text(error)[:500] if error else None
        with self._lock:
            resolved = self._resolve_source_id(self._conn, name)
            if resolved is not None:
                if enabled is not None:
                    self._conn.execute("UPDATE sources SET status = ?, last_error = ?, enabled = ?, updated_at = ? WHERE source_id = ?", (status, err, int(bool(enabled)), now, resolved))
                else:
                    self._conn.execute("UPDATE sources SET status = ?, last_error = ?, updated_at = ? WHERE source_id = ?", (status, err, now, resolved))
            else:
                self._conn.execute(
                    """INSERT INTO sources (source_id, kind, label, root, enabled, status, permission_state, last_error, created_at, updated_at)
                       VALUES (?, ?, ?, '', ?, ?, 'unknown', ?, ?, ?)""",
                    (name, name, name, int(bool(enabled)) if enabled is not None else 0, status, err, now, now),
                )
            self._conn.commit()

    def sources(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM sources WHERE status != 'idle' OR enabled != 0 OR source_id NOT LIKE '%:all' ORDER BY source_id").fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                s = self._source_row(r)
                cnt = int(self._conn.execute("SELECT count(*) FROM items WHERE source = ? OR source_account = ?", (s["name"], s["source_id"])).fetchone()[0])
                s["items"] = cnt
                out.append(s)
            return out

    # ------------------------------------------------------------------ pause
    def set_pause(self, paused: bool, *, actor: str = "owner") -> bool:
        if actor != "owner":
            raise PermissionError("Only the owner may pause or resume intake.")
        with self._lock:
            self._conn.execute("INSERT INTO kv (key, value) VALUES ('intake_pause', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", ("1" if paused else "0",))
            self._conn.commit()
        return bool(paused)

    def paused(self) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv WHERE key = 'intake_pause'").fetchone()
        return bool(row and str(row[0]) == "1")

    # ------------------------------------------------------------------ watermarks
    @staticmethod
    def _check_cursor_kind(cursor_kind: str) -> None:
        if cursor_kind not in CURSOR_KINDS:
            raise ValueError(f"cursor_kind must be one of {CURSOR_KINDS}, got {cursor_kind!r}")

    def watermark(self, source_id: str, cursor_kind: Any = _UNSET) -> Any:
        ki4_mode = cursor_kind is _UNSET and ":" not in source_id
        kind = "backfill" if ki4_mode else ("live" if cursor_kind is _UNSET else str(cursor_kind))
        if cursor_kind is not _UNSET:
            self._check_cursor_kind(kind)
        with self._lock:
            if self._legacy_ki3:
                row = self._conn.execute("SELECT cursor FROM watermarks WHERE source = ?", (source_id,)).fetchone()
            else:
                row = self._conn.execute("SELECT cursor FROM watermarks WHERE source_id = ? AND cursor_kind = ?", (source_id, kind)).fetchone()
                if row is None and ki4_mode:
                    row = self._conn.execute("SELECT cursor FROM watermarks WHERE source_id = ? AND cursor_kind = 'live'", (source_id,)).fetchone()
        if row is None:
            return {} if ki4_mode else None
        raw = row[0]
        if ki4_mode:
            parsed = _load(raw, default={})
            return parsed if isinstance(parsed, dict) else {}
        return str(raw) if raw is not None else None

    def get_watermark(self, source: str, lane: str = "live") -> Any:
        with self._lock:
            row = self._conn.execute("SELECT cursor FROM watermarks WHERE source_id = ? AND cursor_kind = ?", (source, lane)).fetchone()
        if row is None:
            return None
        raw = row[0]
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return raw

    def set_watermark(self, source: str, lane_or_cursor: Any, cursor: Any = _UNSET) -> None:
        if cursor is _UNSET:
            lane = "backfill"
            val = lane_or_cursor
        else:
            lane = str(lane_or_cursor)
            val = cursor
        encoded = json.dumps(val, sort_keys=True) if not isinstance(val, str) else val
        with self._lock:
            self._conn.execute(
                """INSERT INTO watermarks (source_id, cursor_kind, cursor, updated_at) VALUES (?, ?, ?, ?)
                   ON CONFLICT(source_id, cursor_kind) DO UPDATE SET cursor = excluded.cursor, updated_at = excluded.updated_at""",
                (source, lane, encoded, time.time()),
            )
            self._conn.commit()

    def get_cursor(self, source: str) -> dict[str, Any]:
        with self._lock:
            if self._legacy_ki3:
                row = self._conn.execute("SELECT cursor FROM watermarks WHERE source = ?", (source,)).fetchone()
            else:
                row = self._conn.execute("SELECT cursor FROM watermarks WHERE source_id = ? AND cursor_kind = 'backfill'", (source,)).fetchone()
        if not row or not row[0]:
            return {}
        parsed = _load(row[0], default={})
        return parsed if isinstance(parsed, dict) else {}

    def set_cursor(self, source: str, cursor: Mapping[str, Any]) -> None:
        with self._lock:
            self._write_cursor(source, cursor)
            self._conn.commit()

    def _write_cursor(self, source: str, cursor: Mapping[str, Any]) -> None:
        encoded = json.dumps(dict(cursor), sort_keys=True)
        now = int(time.time())
        if self._legacy_ki3:
            self._conn.execute(
                """INSERT INTO watermarks (source, cursor, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(source) DO UPDATE SET cursor = excluded.cursor, updated_at = excluded.updated_at""",
                (source, encoded, now),
            )
        else:
            self._conn.execute(
                """INSERT INTO watermarks (source_id, cursor_kind, cursor, updated_at) VALUES (?, 'backfill', ?, ?)
                   ON CONFLICT(source_id, cursor_kind) DO UPDATE SET cursor = excluded.cursor, updated_at = excluded.updated_at""",
                (source, encoded, now),
            )

    # ------------------------------------------------------------------ items
    def commit_items(
        self,
        source_id: str | None = None,
        cursor_kind: str | None = None,
        cursor: Any = _UNSET,
        items: Iterable[Mapping[str, Any]] | None = None,
        *,
        source: str | None = None,
        lane: str | None = None,
    ) -> CommitResult:
        if source_id is not None and cursor_kind is not None:
            return self._commit_items_ki0(source_id, cursor_kind, None if cursor is _UNSET else cursor, items or ())
        return self._commit_items_ki2(items=items or (), cursor=None if cursor is _UNSET else cursor, source=source, lane=lane or "live")

    def _commit_items_ki0(self, source_id: str, cursor_kind: str, cursor: Any, items: Iterable[Mapping[str, Any]]) -> CommitResult:
        self._check_cursor_kind(cursor_kind)
        added = duplicates = 0
        item_ids: list[str] = []
        with self._lock:
            conn = self._conn
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = self._require_source(conn, source_id)
                if not int(row["enabled"] or 0):
                    raise SourceDisabled(f"source is switched off: {source_id}")
                source_kind = str(row["kind"])
                now = time.time()
                for raw in items or ():
                    item = sanitize_item(dict(raw))
                    native_id = str(item.get("source_id") or "")
                    if not native_id:
                        raise ValueError("item is missing source_id (the native id)")
                    iid = stable_item_id(source_kind, native_id)
                    people_json = _json(_list(item.get("people")))
                    title = _text(item.get("title")) or ""
                    text = _text(item.get("text")) or ""
                    chash = str(item["content_hash"])
                    cur = conn.execute(
                        """INSERT INTO items(
                               item_id, source_account, source, source_id, kind, thread_id, ts,
                               people_json, title, text, content_hash, link, attachments_json,
                               payload_json, lane, triage_state, created_at, ingested_at, updated_at
                           ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)
                           ON CONFLICT DO NOTHING""",
                        (
                            iid, source_id, source_kind, native_id, str(item.get("kind") or "item"),
                            _text(item.get("thread_id")), _num(item.get("ts")), people_json, title, text,
                            chash, _text(item.get("link")) or "", _json(_list(item.get("attachments"))),
                            _json(item.get("payload") or {}), cursor_kind, now, now, now,
                        ),
                    )
                    if cur.rowcount == 1:
                        added += 1
                        item_ids.append(iid)
                        self._sync_fts(conn, iid, title, text, _people_text(people_json))
                        if chash:
                            conn.execute("INSERT OR IGNORE INTO item_links (content_hash, item_id) VALUES (?, ?)", (chash, iid))
                    else:
                        duplicates += 1
                next_cursor = _text(cursor)
                if next_cursor is None:
                    if added + duplicates:
                        raise ValueError(f"batch ingested {added + duplicates} item(s) for {source_id} but named no cursor ({cursor!r}): the watermark cannot advance")
                    conn.rollback()
                else:
                    conn.execute(
                        """INSERT INTO watermarks(source_id, cursor_kind, cursor, updated_at) VALUES (?, ?, ?, ?)
                           ON CONFLICT(source_id, cursor_kind) DO UPDATE SET cursor = excluded.cursor, updated_at = excluded.updated_at""",
                        (source_id, cursor_kind, next_cursor, now),
                    )
                    conn.commit()
            except BaseException:
                conn.rollback()
                raise
        return CommitResult(added=added, duplicates=duplicates, cursor=next_cursor, item_ids=tuple(item_ids))

    def _commit_items_ki2(self, *, items: Iterable[Mapping[str, Any]], cursor: Any, source: str | None = None, lane: str = "live") -> CommitResult:
        batch = list(items)
        if batch and cursor is None:
            raise ValueError("cursor is required when committing non-empty items")
        if not batch and cursor is None:
            return CommitResult(added=0, duplicates=0, updated=0, cursor=None, item_ids=())
        added = updated = 0
        item_ids: list[str] = []
        now = time.time()
        inferred_source = source
        with self._lock:
            conn = self._conn
            conn.execute("BEGIN IMMEDIATE")
            try:
                for raw in batch:
                    src = str(raw.get("source") or source or "")
                    if not src:
                        raise ValueError("item missing source")
                    if inferred_source is None:
                        inferred_source = src
                    native_id = str(raw.get("source_id") or "")
                    if not native_id:
                        raise ValueError("item missing source_id")
                    iid = stable_item_id(src, native_id)
                    item_lane = str(raw.get("lane") or lane or "live")
                    clean_text = scrub_item_text(str(raw.get("text") or ""))
                    clean_title = scrub_item_text(str(raw.get("title") or ""), limit=500)
                    chash = str(raw.get("content_hash") or content_hash(clean_text))
                    people = scrub_people(_list(raw.get("people"))[:MAX_PEOPLE])
                    people_json = _json(people)
                    attachments_json = _json(redact_payload(_list(raw.get("attachments"))))
                    link = redact_text(str(raw.get("link") or ""))
                    thread_id = redact_text(str(raw.get("thread_id") or ""))
                    ts = _num(raw.get("ts")) or 0.0
                    existing = conn.execute("SELECT 1 FROM items WHERE item_id = ?", (iid,)).fetchone()
                    if existing is None:
                        conn.execute(
                            """INSERT INTO items(
                                   item_id, source_account, source, source_id, kind, thread_id, ts,
                                   people_json, title, text, content_hash, link, attachments_json,
                                   lane, triage_state, created_at, ingested_at, updated_at
                               ) VALUES (?, ?, ?, ?, 'item', ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)""",
                            (
                                iid, catalog_source_id(src) if src in SOURCE_KINDS else src, src, native_id,
                                thread_id, ts, people_json, clean_title, clean_text, chash, link,
                                attachments_json, item_lane, now, now, now,
                            ),
                        )
                        added += 1
                    else:
                        conn.execute(
                            """UPDATE items SET thread_id = ?, ts = ?, people_json = ?, title = ?, text = ?,
                                   content_hash = ?, link = ?, attachments_json = ?, updated_at = ? WHERE item_id = ?""",
                            (thread_id, ts, people_json, clean_title, clean_text, chash, link, attachments_json, now, iid),
                        )
                        updated += 1
                    item_ids.append(iid)
                    self._sync_fts(conn, iid, clean_title, clean_text, _people_text(people_json))
                    if chash:
                        conn.execute("INSERT OR IGNORE INTO item_links (content_hash, item_id) VALUES (?, ?)", (chash, iid))
                if inferred_source is not None and cursor is not None:
                    encoded = json.dumps(cursor, sort_keys=True) if not isinstance(cursor, str) else cursor
                    conn.execute(
                        """INSERT INTO watermarks (source_id, cursor_kind, cursor, updated_at) VALUES (?, ?, ?, ?)
                           ON CONFLICT(source_id, cursor_kind) DO UPDATE SET cursor = excluded.cursor, updated_at = excluded.updated_at""",
                        (inferred_source, lane, encoded, now),
                    )
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        return CommitResult(added=added, duplicates=0, updated=updated, cursor=cursor, item_ids=tuple(item_ids))

    # -- KI-3b upsert_item / commit_batch / missing-file policy
    def upsert_item(self, item: Mapping[str, Any]) -> tuple[str, bool]:
        with self._lock, self._conn:
            return self._upsert_ki3b(item)

    def _upsert_ki3b(self, item: Mapping[str, Any], *, pass_id: int | None = None) -> tuple[str, bool]:
        source = str(item["source"])
        source_id = str(item["source_id"])
        item_id = item_id_for(source, source_id)
        text = item.get("text")
        redacted = 0
        if text:
            cleaned = redact_text(str(text))
            redacted = 1 if cleaned != text else 0
            text = cleaned
        meta = json.dumps(dict(item.get("meta") or {}), sort_keys=True)
        title = item.get("title")
        link = item.get("link")
        chash = item.get("content_hash")
        now = int(time.time())
        existing = self._conn.execute("SELECT 1 FROM items WHERE item_id = ?", (item_id,)).fetchone()
        created = existing is None
        if self._legacy_ki3:
            self._conn.execute(
                """INSERT INTO items (item_id, source, source_id, ts, title, text, link,
                                      content_hash, meta, redacted, last_seen_pass, last_seen_at, created_pass,
                                      created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(item_id) DO UPDATE SET
                       source = excluded.source, source_id = excluded.source_id, ts = excluded.ts,
                       title = excluded.title, text = excluded.text, link = excluded.link,
                       content_hash = excluded.content_hash, meta = excluded.meta, redacted = excluded.redacted,
                       last_seen_pass = COALESCE(?, items.last_seen_pass),
                       last_seen_at = COALESCE(?, items.last_seen_at),
                       missing_since = CASE WHEN ? IS NULL THEN items.missing_since ELSE NULL END,
                       moved_to = CASE WHEN ? IS NULL THEN items.moved_to ELSE NULL END,
                       updated_at = excluded.updated_at""",
                (item_id, source, source_id, item.get("ts"), title, text, link, chash, meta, redacted,
                 pass_id, now if pass_id is not None else None, pass_id, now, now,
                 pass_id, now if pass_id is not None else None, pass_id, pass_id),
            )
        else:
            self._conn.execute(
                """INSERT INTO items (item_id, source_account, source, source_id, ts, title, text, link,
                                      content_hash, meta, redacted, lane, triage_state,
                                      last_seen_pass, last_seen_at, created_pass, created_at, ingested_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'backfill', 'pending', ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(item_id) DO UPDATE SET
                       source = excluded.source, source_id = excluded.source_id, ts = excluded.ts,
                       title = excluded.title, text = excluded.text, link = excluded.link,
                       content_hash = excluded.content_hash, meta = excluded.meta, redacted = excluded.redacted,
                       last_seen_pass = COALESCE(?, items.last_seen_pass),
                       last_seen_at = COALESCE(?, items.last_seen_at),
                       missing_since = CASE WHEN ? IS NULL THEN items.missing_since ELSE NULL END,
                       moved_to = CASE WHEN ? IS NULL THEN items.moved_to ELSE NULL END,
                       updated_at = excluded.updated_at""",
                (item_id, source, source, source_id, item.get("ts"), title, text, link, chash, meta, redacted,
                 pass_id, now if pass_id is not None else None, pass_id, now, now, now,
                 pass_id, now if pass_id is not None else None, pass_id, pass_id),
            )
        self._sync_fts(self._conn, item_id, str(title or ""), str(text or ""), "")
        self._conn.execute("DELETE FROM item_links WHERE item_id = ?", (item_id,))
        if chash:
            self._conn.execute("INSERT OR IGNORE INTO item_links (content_hash, item_id) VALUES (?, ?)", (chash, item_id))
        return item_id, created

    def _in_progress_pass(self, source: str) -> int:
        return self.pass_count(source) + 1

    def commit_batch(self, source: str, items: Iterable[Mapping[str, Any]], cursor: Mapping[str, Any], *, finish_pass: bool = False) -> int:
        now = int(time.time())
        with self._lock, self._conn:
            pass_id = self._in_progress_pass(source)
            count = 0
            for item in items:
                self._upsert_ki3b(item, pass_id=pass_id)
                count += 1
            self._write_cursor(source, cursor)
            resolved = self._resolve_source_id(self._conn, source)
            if resolved is not None:
                pk = self._src_pk()
                self._conn.execute(f"UPDATE sources SET status = 'ok', last_error = NULL, updated_at = ? WHERE {pk} = ?", (now, resolved))
            if finish_pass:
                self._finish_pass(source, pass_id, now)
        return count

    def _finish_pass(self, source: str, pass_id: int, now: int) -> bool:
        resolved = self._resolve_source_id(self._conn, source)
        if resolved is None:
            return False
        pk = self._src_pk()
        row = self._conn.execute(f"SELECT pass_count FROM sources WHERE {pk} = ?", (resolved,)).fetchone()
        if row is None or int(row[0] or 0) + 1 != pass_id:
            return False
        self._conn.execute(f"UPDATE sources SET pass_count = ?, updated_at = ? WHERE {pk} = ?", (pass_id, now, resolved))
        self._conn.execute(
            """UPDATE items
               SET moved_to = (
                       SELECT s.item_id FROM items s
                       WHERE s.source = items.source AND s.content_hash = items.content_hash
                         AND s.item_id != items.item_id AND s.last_seen_pass = ? AND s.created_pass = ?
                       ORDER BY s.item_id LIMIT 1
                   ),
                   missing_since = NULL,
                   updated_at = ?
               WHERE source = ? AND moved_to IS NULL AND content_hash IS NOT NULL AND content_hash != ''
                 AND last_seen_pass IS NOT NULL AND last_seen_pass < ?
                 AND EXISTS (
                       SELECT 1 FROM items s
                       WHERE s.source = items.source AND s.content_hash = items.content_hash
                         AND s.item_id != items.item_id AND s.last_seen_pass = ? AND s.created_pass = ?
                 )""",
            (pass_id, pass_id, now, source, pass_id, pass_id, pass_id),
        )
        self._conn.execute(
            """UPDATE items SET missing_since = COALESCE(missing_since, ?), updated_at = ?
               WHERE source = ? AND moved_to IS NULL AND last_seen_pass IS NOT NULL AND last_seen_pass < ?""",
            (now, now, source, pass_id),
        )
        return True

    def pass_count(self, source: str) -> int:
        with self._lock:
            resolved = self._resolve_source_id(self._conn, source)
            if resolved is None:
                return 0
            pk = self._src_pk()
            row = self._conn.execute(f"SELECT pass_count FROM sources WHERE {pk} = ?", (resolved,)).fetchone()
        return int(row[0] or 0) if row else 0

    # -- KI-4 upsert
    def upsert(self, items: Iterable[Any], *, lane: str = "backfill") -> dict[str, int]:
        now = time.time()
        added = revised = unchanged = 0
        with self._lock:
            conn = self._conn
            conn.execute("BEGIN")
            try:
                batch: list[Any] = []
                for item in items:
                    batch.append(item)
                    if len(batch) == BATCH:
                        added, revised, unchanged = self._upsert_ki4_batch(conn, batch, lane, now, added, revised, unchanged)
                        batch = []
                if batch:
                    added, revised, unchanged = self._upsert_ki4_batch(conn, batch, lane, now, added, revised, unchanged)
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return {"added": added, "revised": revised, "unchanged": unchanged}

    def _upsert_ki4_batch(self, conn: sqlite3.Connection, batch: list[Any], lane: str, now: float, added: int, revised: int, unchanged: int) -> tuple[int, int, int]:
        marks = ",".join("?" * len(batch))
        prior = {row["item_id"]: row["content_hash"] for row in conn.execute(f"SELECT item_id, content_hash FROM items WHERE item_id IN ({marks})", [item.item_id() for item in batch])}
        for item in batch:
            digest = item.content_hash()
            iid = item.item_id()
            if prior.get(iid) == digest:
                unchanged += 1
                continue
            people_json = json.dumps(item.people or [])
            title = (item.title or "")[:1000]
            text = item.text or ""
            triage_json = json.dumps(item.triage_json) if item.triage_json else None
            extra_json = json.dumps(item.extra or {}, sort_keys=True)
            if iid in prior:
                conn.execute(
                    """UPDATE items SET source=?, source_id=?, thread_id=?, ts=?, people_json=?, title=?, text=?,
                           content_hash=?, link=?, attachments_json=?, lane=?, triage_state=?, triage_model=?,
                           triage_json=NULL, triaged_at=NULL, ingested_at=?, updated_at=?, extra_json=? WHERE item_id=?""",
                    (item.source, item.source_id, item.thread_id, item.ts, people_json, title, text,
                     digest, item.link or "", json.dumps(item.attachments or []), lane,
                     item.triage_state, item.triage_model, now, now, extra_json, iid),
                )
                revised += 1
            else:
                conn.execute(
                    """INSERT INTO items(item_id, source_account, source, source_id, thread_id, ts, people_json, title, text,
                           content_hash, link, attachments_json, lane, triage_state, triage_model, triage_json,
                           created_at, ingested_at, updated_at, extra_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (iid, item.source, item.source, item.source_id, item.thread_id, item.ts, people_json, title, text,
                     digest, item.link or "", json.dumps(item.attachments or []), lane,
                     item.triage_state, item.triage_model, triage_json, now, now, now, extra_json),
                )
                added += 1
            self._sync_fts(conn, iid, title, text, _people_text(people_json))
        return added, revised, unchanged

    # ------------------------------------------------------------------ item queries
    def _item_row(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        if "people_json" in d:
            d["people"] = _load(d.get("people_json"), default=[])
        if "attachments_json" in d:
            d["attachments"] = _load(d.get("attachments_json"), default=[])
        if "payload_json" in d:
            d["payload"] = _load(d.get("payload_json"), default={})
        if "triage_json" in d:
            d["triage"] = _load(d.get("triage_json"), default={})
        return d

    def item(self, item_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM items WHERE item_id = ?", (item_id,)).fetchone()
        return self._item_row(row) if row is not None else None

    def get_item(self, item_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM items WHERE item_id = ?", (item_id,)).fetchone()
        return dict(row) if row is not None else None

    def item_by_source_id(self, source: str, source_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM items WHERE source = ? AND source_id = ?", (source, source_id)).fetchone()
        return self._item_row(row) if row is not None else None

    def items_by_hash(self, chash: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM items WHERE content_hash = ? ORDER BY ts DESC", (chash,)).fetchall()
        return [self._item_row(r) for r in rows]

    def pending_items(self, limit: int = 100, *, lane: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if lane is not None:
                rows = self._conn.execute("SELECT * FROM items WHERE triage_state = 'pending' AND lane = ? ORDER BY ts DESC LIMIT ?", (lane, int(limit))).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM items WHERE triage_state = 'pending' ORDER BY ts DESC LIMIT ?", (int(limit),)).fetchall()
        return [self._item_row(r) for r in rows]

    def items_for_source(self, source: str, limit: int = 500) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM items WHERE source = ? ORDER BY ts DESC LIMIT ?", (source, int(limit))).fetchall()
        return [self._item_row(r) for r in rows]

    def count_items(self, source: str | None = None, lane: str | None = None) -> int:
        sql = ["SELECT COUNT(*) FROM items WHERE 1=1"]
        params: list[Any] = []
        if source is not None:
            sql.append("AND source = ?")
            params.append(source)
        if lane is not None:
            sql.append("AND lane = ?")
            params.append(lane)
        with self._lock:
            return int(self._conn.execute(" ".join(sql), params).fetchone()[0])

    def recent_items(self, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM items ORDER BY ingested_at DESC LIMIT ?", (int(limit),)).fetchall()
        return [self._item_row(r) for r in rows]

    def recent(self, *, source: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            if source:
                rows = self._conn.execute("SELECT item_id, source, source_id, title, ts, link, substr(text, 1, 240) AS excerpt FROM items WHERE source = ? ORDER BY ts DESC LIMIT ?", (source, int(limit))).fetchall()
            else:
                rows = self._conn.execute("SELECT item_id, source, source_id, title, ts, link, substr(text, 1, 240) AS excerpt FROM items ORDER BY ts DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    def search(self, query: str, *, source: str | None = None, limit: int = 20) -> list[dict[str, Any]]:
        if query == "":
            return self.recent(source=source, limit=limit)
        tokens = re.findall(r"[\w@./+#-]+", query or "")[:32]
        if not tokens:
            return []
        match = " ".join('"' + t.replace('"', '""') + '"' for t in tokens)
        cols = self._fts_cols()
        text_col = cols.index("text") if "text" in cols else 2
        where = " AND i.source = ?" if source else ""
        params: list[Any] = [match]
        if source:
            params.append(source)
        params.append(int(limit))
        with self._lock:
            rows = self._conn.execute(
                f"""SELECT i.*, snippet(items_fts, {text_col}, '[', ']', '…', 24) AS excerpt, bm25(items_fts) AS rank
                    FROM items_fts f JOIN items i ON i.item_id = f.item_id
                    WHERE items_fts MATCH ?{where} ORDER BY rank LIMIT ?""",
                params,
            ).fetchall()
        return [self._item_row(r) for r in rows]

    def duplicates(self, item_id: str) -> list[dict[str, Any]]:
        sql = """SELECT i.item_id AS item_id, i.source AS source, i.source_id AS source_id,
                        i.title AS title, i.link AS link, i.content_hash AS content_hash
                 FROM items i JOIN item_links l ON l.item_id = i.item_id
                 WHERE l.content_hash = (SELECT content_hash FROM items WHERE item_id = ?)
                   AND i.item_id != ? ORDER BY i.source, i.source_id"""
        return self.fetch_all(sql, (item_id, item_id))

    def mark_triage(self, item_id: str, state: str, *, model: str = "", payload: Mapping[str, Any] | None = None) -> None:
        if state not in TRIAGE_STATES:
            raise ValueError(f"invalid triage state: {state!r}")
        now = time.time()
        with self._lock:
            self._conn.execute(
                "UPDATE items SET triage_state = ?, triaged_at = ?, triage_model = ?, triage_json = ?, updated_at = ? WHERE item_id = ?",
                (state, now, model, _json(redact_payload(dict(payload or {}))), now, item_id),
            )
            self._conn.commit()

    # ------------------------------------------------------------------ identities
    def link_identity(self, handle: str, *, kind: str, person_key: str | None = None, registry_person_id: str | None = None, display_name: str | None = None) -> tuple[dict[str, Any], bool]:
        if kind not in ("email", "phone", "name"):
            raise ValueError(f"invalid identity kind: {kind!r}")
        norm_handle = str(handle).strip().lower()
        if not norm_handle:
            raise ValueError("handle is required")
        iid = _identity_id(kind, norm_handle)
        pkey = person_key or iid
        now = time.time()
        with self._lock:
            existing = self._conn.execute("SELECT 1 FROM identities WHERE kind = ? AND handle = ?", (kind, norm_handle)).fetchone()
            created = existing is None
            self._conn.execute(
                """INSERT INTO identities(identity_id, kind, handle, person_key, registry_person_id, display_name, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(kind, handle) DO UPDATE SET person_key = excluded.person_key,
                     registry_person_id = COALESCE(excluded.registry_person_id, identities.registry_person_id),
                     display_name = COALESCE(excluded.display_name, identities.display_name), updated_at = excluded.updated_at""",
                (iid, kind, norm_handle, pkey, registry_person_id, redact_text(display_name) if display_name else None, now, now),
            )
            if registry_person_id:
                self._conn.execute("UPDATE identities SET registry_person_id = ?, updated_at = ? WHERE person_key = ? AND registry_person_id IS NULL", (registry_person_id, now, pkey))
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM identities WHERE kind = ? AND handle = ?", (kind, norm_handle)).fetchone()
        return dict(row), created

    def get_identity(self, handle: str, *, kind: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM identities WHERE kind = ? AND handle = ?", (kind, handle.strip().lower())).fetchone()
        return dict(row) if row is not None else None

    def list_identities(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM identities ORDER BY kind, handle").fetchall()
        return [dict(r) for r in rows]

    def upsert_identity(self, handle: str, kind: str, display: str = "", *, person_key: str = "") -> str:
        norm = handle.strip().lower()
        pkey = person_key or _digest(f"person:{kind}:{norm}")
        iid = _identity_id(kind, norm)
        now = time.time()
        with self._lock:
            existing = self._conn.execute("SELECT person_key FROM identities WHERE kind = ? AND handle = ?", (kind, norm)).fetchone()
            if existing is not None and not person_key:
                pkey = str(existing["person_key"])
            self._conn.execute(
                """INSERT INTO identities(identity_id, kind, handle, person_key, display_name, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(kind, handle) DO UPDATE SET
                     display_name = CASE WHEN excluded.display_name != '' THEN excluded.display_name ELSE identities.display_name END,
                     person_key = excluded.person_key, updated_at = excluded.updated_at""",
                (iid, kind, norm, pkey, redact_text(display), now, now),
            )
            self._conn.commit()
        return pkey

    def link_registry_person(self, person_key: str, registry_person_id: str) -> int:
        with self._lock:
            cur = self._conn.execute("UPDATE identities SET registry_person_id = ?, updated_at = ? WHERE person_key = ?", (registry_person_id, time.time(), person_key))
            self._conn.commit()
            return cur.rowcount

    def identities(self) -> list[dict[str, Any]]:
        return [{"handle": r["handle"], "kind": r["kind"], "display": r.get("display_name") or "", "person_key": r["person_key"], "registry_person_id": r.get("registry_person_id") or "", "updated_at": r.get("updated_at") or 0} for r in self.list_identities()]

    def people(self) -> list[dict[str, Any]]:
        grouped: dict[str, dict[str, Any]] = {}
        for row in self.identities():
            pk = row["person_key"]
            entry = grouped.setdefault(pk, {"person_key": pk, "registry_person_id": row["registry_person_id"], "display": row["display"], "handles": []})
            if not entry["display"] and row["display"]:
                entry["display"] = row["display"]
            if not entry["registry_person_id"] and row["registry_person_id"]:
                entry["registry_person_id"] = row["registry_person_id"]
            entry["handles"].append({"kind": row["kind"], "handle": row["handle"]})
        return list(grouped.values())

    # ------------------------------------------------------------------ actions & drafts
    def propose_action(self, item_id: str, kind: str, dedupe_key: str | None = None, *, payload: Mapping[str, Any] | None = None) -> tuple[dict[str, Any], bool]:
        dkey = dedupe_key or _digest(f"action:{item_id}:{kind}")
        aid = _digest(f"aid:{dkey}")
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                """INSERT OR IGNORE INTO actions(action_id, item_id, kind, status, dedupe_key, payload_json, created_at, updated_at)
                   VALUES (?, ?, ?, 'proposed', ?, ?, ?, ?)""",
                (aid, item_id, kind, dkey, _json(redact_payload(dict(payload or {}))), now, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM actions WHERE dedupe_key = ?", (dkey,)).fetchone()
        d = dict(row)
        d["payload"] = _load(d.get("payload_json"), default={})
        return d, cur.rowcount == 1

    def attach_board_item(self, action_id: str, board_item_id: str) -> dict[str, Any]:
        with self._lock:
            self._conn.execute("UPDATE actions SET board_item_id = ?, updated_at = ? WHERE action_id = ?", (board_item_id, time.time(), action_id))
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM actions WHERE action_id = ?", (action_id,)).fetchone()
        if row is None:
            raise IntakeError(f"unknown action_id: {action_id}")
        d = dict(row)
        d["payload"] = _load(d.get("payload_json"), default={})
        return d

    def mark_action(self, action_id: str, status: str) -> dict[str, Any]:
        with self._lock:
            self._conn.execute("UPDATE actions SET status = ?, updated_at = ? WHERE action_id = ?", (status, time.time(), action_id))
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM actions WHERE action_id = ?", (action_id,)).fetchone()
        if row is None:
            raise IntakeError(f"unknown action_id: {action_id}")
        d = dict(row)
        d["payload"] = _load(d.get("payload_json"), default={})
        return d

    def record_action(self, item_id: str, board_item_id: str, kind: str = "") -> None:
        dkey = f"item:{item_id}"
        aid = _digest(f"aid:{dkey}")
        now = time.time()
        with self._lock:
            self._conn.execute(
                """INSERT INTO actions(action_id, item_id, kind, status, board_item_id, dedupe_key, created_at, updated_at)
                   VALUES (?, ?, ?, 'proposed', ?, ?, ?, ?)
                   ON CONFLICT(dedupe_key) DO UPDATE SET board_item_id = excluded.board_item_id, kind = excluded.kind, updated_at = excluded.updated_at""",
                (aid, item_id, kind, board_item_id, dkey, now, now),
            )
            self._conn.commit()

    def action_for_item(self, item_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM actions WHERE item_id = ? LIMIT 1", (item_id,)).fetchone()
        return dict(row) if row is not None else None

    def save_draft(self, dedupe_key: str | None = None, *, item_id: str | None = None, channel: str | None = None, recipient: str | None = None, subject: str | None = None, body: str = "", status: str = "draft") -> tuple[dict[str, Any], bool]:
        if status not in DRAFT_STATUSES:
            raise ValueError(f"draft status must be one of {DRAFT_STATUSES}, got {status!r}")
        masked_body = redact_text(body)
        masked_subject = redact_text(subject) if subject is not None else None
        masked_recipient = redact_text(recipient) if recipient is not None else None
        dkey = dedupe_key or _digest(f"draft:{item_id}:{channel}:{masked_recipient}:{masked_body}")
        did = _digest(f"did:{dkey}")
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                """INSERT OR IGNORE INTO drafts(draft_id, item_id, channel, recipient, subject, body, status, dedupe_key, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (did, item_id, channel, masked_recipient, masked_subject, masked_body, status, dkey, now, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM drafts WHERE dedupe_key = ?", (dkey,)).fetchone()
        return dict(row), cur.rowcount == 1

    def list_drafts(self, *, status: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if status is not None:
                rows = self._conn.execute("SELECT * FROM drafts WHERE status = ? ORDER BY created_at DESC", (status,)).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM drafts ORDER BY created_at DESC").fetchall()
        return [dict(r) for r in rows]

    def add_draft(self, item_id: str, *, channel: str, recipient: str, body: str) -> str:
        draft, _ = self.save_draft(item_id=item_id, channel=channel, recipient=recipient, body=body, dedupe_key=_digest(f"k2draft:{item_id}:{channel}:{recipient}"))
        return str(draft["draft_id"])

    def set_draft_status(self, draft_id: str, status: str, *, actor: str = "owner") -> bool:
        if status not in DRAFT_STATUSES:
            raise ValueError(f"draft status must be one of {DRAFT_STATUSES}, got {status!r}")
        if actor != "owner":
            raise PermissionError("Only the owner may change draft status.")
        with self._lock:
            cur = self._conn.execute("UPDATE drafts SET status = ?, updated_at = ? WHERE draft_id = ?", (status, time.time(), draft_id))
            self._conn.commit()
            return cur.rowcount > 0

    def drafts(self, *, item_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        sql = ["SELECT * FROM drafts WHERE 1=1"]
        params: list[Any] = []
        if item_id is not None:
            sql.append("AND item_id = ?")
            params.append(item_id)
        if status is not None:
            sql.append("AND status = ?")
            params.append(status)
        sql.append("ORDER BY created_at DESC")
        with self._lock:
            rows = self._conn.execute(" ".join(sql), params).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------ knowledge_writes
    def record_knowledge_write(self, item_id: str, wiki_path: str, fact_hash: str, *, status: str = "pending") -> tuple[dict[str, Any], bool]:
        wid = _digest(f"kw:{item_id}:{wiki_path}:{fact_hash}")
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO knowledge_writes(write_id, item_id, wiki_path, fact_hash, status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (wid, item_id, wiki_path, fact_hash, status, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM knowledge_writes WHERE item_id = ? AND wiki_path = ?", (item_id, wiki_path)).fetchone()
        return dict(row), cur.rowcount == 1

    def knowledge_written(self, wiki_path: str, fact_hash: str) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT 1 FROM knowledge_writes WHERE wiki_path = ? AND fact_hash = ? LIMIT 1", (wiki_path, fact_hash)).fetchone()
        return row is not None

    # ------------------------------------------------------------------ backfill_progress
    def backfill(self, source_id: str) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM backfill_progress WHERE source_id = ?", (source_id,)).fetchone()
        if row is None:
            return {"source_id": source_id, "phase": "idle", "cursor": None, "done": 0, "total": None, "finished": False}
        d = dict(row)
        d["finished"] = bool(d.get("finished"))
        return d

    def set_backfill(self, source_id: str, *, phase: str = "running", cursor: Any = _UNSET, done: Any = _UNSET, total: Any = _UNSET) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self._require_source(self._conn, source_id)
            prev = self._conn.execute("SELECT cursor, done, total FROM backfill_progress WHERE source_id = ?", (source_id,)).fetchone()
            cur_val = (prev["cursor"] if prev else None) if cursor is _UNSET else cursor
            done_val = (int(prev["done"]) if prev else 0) if done is _UNSET else int(done)
            total_val = (prev["total"] if prev else None) if total is _UNSET else total
            self._conn.execute(
                """INSERT INTO backfill_progress(source_id, phase, cursor, done, total, finished, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(source_id) DO UPDATE SET phase = excluded.phase, cursor = excluded.cursor, done = excluded.done,
                     total = excluded.total, finished = excluded.finished, updated_at = excluded.updated_at""",
                (source_id, phase, cur_val, done_val, total_val, 1 if phase == "done" else 0, now),
            )
            self._conn.commit()
        return self.backfill(source_id)

    def get_backfill_progress(self, source: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM backfill_progress WHERE source_id = ?", (source,)).fetchone()
        if row is None:
            return None
        d = dict(row)
        d["source"] = d["source_id"]
        d["cursor"] = _load(d.get("cursor"), default=d.get("cursor"))
        d["finished"] = bool(d.get("finished"))
        return d

    def set_backfill_progress(self, source: str, *, cursor: Any, done: int, total: int, finished: bool = False) -> None:
        now = time.time()
        encoded = json.dumps(cursor, sort_keys=True) if cursor is not None and not isinstance(cursor, str) else cursor
        with self._lock:
            self._conn.execute(
                """INSERT INTO backfill_progress(source_id, phase, cursor, done, total, finished, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(source_id) DO UPDATE SET phase = excluded.phase, cursor = excluded.cursor, done = excluded.done,
                     total = excluded.total, finished = excluded.finished, updated_at = excluded.updated_at""",
                (source, "done" if finished else "running", encoded, int(done), int(total), 1 if finished else 0, now),
            )
            self._conn.commit()

    # ------------------------------------------------------------------ counts, status, raw reads
    def counts(self) -> dict[str, int]:
        with self._lock:
            base = {table: int(self._conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]) for table in ("sources", "items", "watermarks", "identities", "actions", "drafts", "knowledge_writes", "backfill_progress")}
            for row in self._conn.execute("SELECT source, count(*) FROM items GROUP BY source").fetchall():
                base[str(row[0])] = int(row[1])
            return base

    def status(self) -> dict[str, Any]:
        sources = self.list_sources()
        with self._lock:
            last_row = self._conn.execute("SELECT MAX(ingested_at) AS last FROM items").fetchone()
            pending = int(self._conn.execute("SELECT count(*) FROM items WHERE triage_state = 'pending'").fetchone()[0])
            by_state = {str(r[0]): int(r[1]) for r in self._conn.execute("SELECT triage_state, COUNT(*) FROM items GROUP BY triage_state").fetchall()}
            cursors = self._conn.execute("SELECT source_id, cursor_kind, cursor, updated_at FROM watermarks ORDER BY source_id, cursor_kind").fetchall()
            totals = {table: int(self._conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]) for table in ("items", "drafts", "actions")}
            draft_open = int(self._conn.execute("SELECT count(*) FROM drafts WHERE status = 'draft'").fetchone()[0])
        return {
            "db_path": str(self._db_path), "db": str(self._db_path),
            "schema_version": SCHEMA_VERSION, "local_only": True, "paused": self.paused(),
            "sources_total": len(sources),
            "sources_enabled": [s["source_id"] for s in sources if s.get("enabled")],
            "sources": [{"source_id": s["source_id"], "source": s["source"], "kind": s["kind"], "label": s["label"], "enabled": s["enabled"], "status": s["status"], "permission_state": s["permission_state"], "permission": s["permission"], "last_error": s["last_error"], "last_poll_at": s["last_poll_at"]} for s in sources],
            "items_total": totals["items"], "items": totals["items"], "items_pending": pending,
            "by_state": by_state, "drafts_total": totals["drafts"], "drafts": draft_open,
            "actions_total": totals["actions"], "actions": totals["actions"],
            "last_ingested_at": last_row["last"] if last_row is not None else None,
            "watermarks": [{"source_id": r["source_id"], "cursor_kind": r["cursor_kind"], "cursor": r["cursor"], "updated_at": r["updated_at"]} for r in cursors],
        }

    def fetch_all(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(row) for row in self._conn.execute(sql, tuple(params)).fetchall()]

    def fetch_value(self, sql: str, params: Sequence[Any] = ()) -> Any:
        with self._lock:
            row = self._conn.execute(sql, tuple(params)).fetchone()
            return row[0] if row else None


__all__ = [
    "BATCH", "CURSOR_KINDS", "CommitResult", "DRAFT_STATUSES", "INTAKE_SCHEMA_VERSION",
    "IntakeError", "IntakeStore", "LANES", "MAX_ITEM_TEXT_CHARS", "MAX_PEOPLE",
    "PERMISSION_STATES", "SCHEMA_VERSION", "SOURCE_CATALOG", "SOURCE_KINDS", "SOURCE_LABELS",
    "SOURCE_STATUSES", "SPEC_COLUMNS", "SourceDisabled", "TRIAGE_ACTION", "TRIAGE_ERROR",
    "TRIAGE_JUNK", "TRIAGE_KNOWLEDGE", "TRIAGE_PENDING", "TRIAGE_STATES", "UnknownSource",
    "catalog_source_id", "catalog_specs", "content_hash", "default_db_path",
    "default_intake_db_path", "default_intake_path", "item_id_for", "migrate_schema",
    "normalize_text", "stable_item_id",
]
