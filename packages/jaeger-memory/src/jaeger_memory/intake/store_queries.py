"""Query, reporting, identity, and privacy methods for IntakeStore."""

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


class _IntakeStoreQueriesMixin:
    """Mixin providing read, query, identity, and reporting operations for IntakeStore."""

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
