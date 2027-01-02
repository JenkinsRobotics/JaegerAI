"""Unified Knowledge Intake SQLite ledger (KI-0 + KI-2 + KI-3b + KI-4)."""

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

from .store_queries import _IntakeStoreQueriesMixin
from .store_schema import (
    BATCH,
    CURSOR_KINDS,
    CommitResult,
    DRAFT_STATUSES,
    INTAKE_SCHEMA_VERSION,
    IntakeError,
    LANES,
    MAX_ITEM_TEXT_CHARS,
    MAX_PEOPLE,
    PERMISSION_STATES,
    SCHEMA_VERSION,
    SOURCE_CATALOG,
    SOURCE_KINDS,
    SOURCE_LABELS,
    SOURCE_STATUSES,
    SPEC_COLUMNS,
    SourceDisabled,
    TRIAGE_ACTION,
    TRIAGE_ERROR,
    TRIAGE_JUNK,
    TRIAGE_KNOWLEDGE,
    TRIAGE_PENDING,
    TRIAGE_STATES,
    UnknownSource,
    _PASS_INDEXES,
    _SCHEMA_SQL,
    _UNSET,
    _default_state_dir,
    _digest,
    _identity_id,
    _json,
    _list,
    _load,
    _num,
    _people_text,
    _table_columns,
    _text,
    catalog_source_id,
    catalog_specs,
    default_db_path,
    default_intake_db_path,
    default_intake_path,
    item_id_for,
    migrate_schema,
    stable_item_id,
)


class IntakeStore(_IntakeStoreQueriesMixin):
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

    def _sync_fts(self, conn: sqlite3.Connection, item_id: str, title: str, text: str, people: str = "", *, fresh: bool = False) -> None:
        # item_id is UNINDEXED in FTS5. A DELETE per new record scans the entire
        # catalog. Only replace rows already present in the canonical ledger.
        if not fresh:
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
        require_enabled: bool = False,
    ) -> CommitResult:
        if require_enabled and (not source or source_id is not None or cursor_kind is not None):
            raise ValueError("Scheduled commits require one explicit source and lane")
        if source_id is not None and cursor_kind is not None:
            return self._commit_items_ki0(source_id, cursor_kind, None if cursor is _UNSET else cursor, items or ())
        return self._commit_items_ki2(items=items or (), cursor=None if cursor is _UNSET else cursor, source=source, lane=lane or "live",
                                      require_enabled=require_enabled)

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

    def _commit_items_ki2(self, *, items: Iterable[Mapping[str, Any]], cursor: Any, source: str | None = None,
                          lane: str = "live", require_enabled: bool = False) -> CommitResult:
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
                # Writers changing consent serialize against this transaction, even
                # on a separate connection. Items and cursor share the same check.
                if require_enabled and (self.paused() or not self.is_enabled(source)):
                    raise PermissionError("Intake source no longer authorized")
                for raw in batch:
                    src = str(raw.get("source") or source or "")
                    if require_enabled and src != source:
                        raise PermissionError("Reader returned an unexpected source")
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
                    self._sync_fts(conn, iid, clean_title, clean_text, _people_text(people_json), fresh=existing is None)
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
