"""Unified memory transparency service: list, edit, forget, explain ("why"), and project memory scope.

Provides a single stdlib-only view over:
- SqliteStateMemory facts (fact:<subject>:<key>, with kind='user' for user profile facts)
- PersistentLearningStore entries (learning:<entry_id>)
- LocalWikiStore markdown pages (wiki:<relative_path>)

Stores lightweight provenance metadata (scope, project_id, source_session_id,
source_turn_id, reason) and per-project memory scope ('default', 'project_only', 'off')
in SQLite alongside the memory store.
"""

from __future__ import annotations

import logging

import sqlite3
import time

logger = logging.getLogger(__name__)
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

VALID_RECORD_KINDS = frozenset({"fact", "learning", "user", "wiki"})
VALID_RECORD_SCOPES = frozenset({"global", "project"})
VALID_PROJECT_MEMORY_MODES = frozenset({"default", "project_only", "off"})


class TransparencyError(ValueError):
    """Typed error raised by MemoryTransparencyService with a stable error code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class MemoryRecord:
    """Unified view of a persisted memory item across facts, learning, and wiki stores."""

    id: str
    kind: str
    key: str
    text: str
    scope: str = "global"
    project_id: str | None = None
    source_session_id: str | None = None
    source_turn_id: str | None = None
    created_at: float = 0.0
    updated_at: float = 0.0
    reason: str | None = None
    category: str | None = None
    tags: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "key": self.key,
            "text": self.text,
            "scope": self.scope,
            "project_id": self.project_id,
            "source_session_id": self.source_session_id,
            "source_turn_id": self.source_turn_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "reason": self.reason,
            "category": self.category,
            "tags": list(self.tags),
        }


@dataclass(frozen=True)
class MemoryExplanation:
    """Provenance and rationale for why a memory record exists."""

    record: MemoryRecord
    reason: str
    source_session_id: str | None
    source_turn_id: str | None
    source_excerpt: str | None
    origin_store: str
    recall_count: int = 0
    parent_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "record": self.record.to_dict(),
            "reason": self.reason,
            "source_session_id": self.source_session_id,
            "source_turn_id": self.source_turn_id,
            "source_excerpt": self.source_excerpt,
            "origin_store": self.origin_store,
            "recall_count": self.recall_count,
            "parent_ids": list(self.parent_ids),
        }


def make_fact_record_id(subject: str, key: str) -> str:
    return f"fact:{subject}:{key}"


def make_learning_record_id(entry_id: str) -> str:
    return f"learning:{entry_id}"


def make_wiki_record_id(relative_path: str) -> str:
    return f"wiki:{relative_path}"


def _parse_record_id(record_id: str) -> tuple[str, str, str | None]:
    """Return (store_kind, primary, secondary) or raise TransparencyError."""
    raw = str(record_id or "").strip()
    if raw.startswith("fact:"):
        rest = raw[5:]
        if ":" not in rest:
            raise TransparencyError("invalid_id", "Fact record id must be 'fact:<subject>:<key>'.")
        subject, key = rest.split(":", 1)
        if not subject or not key:
            raise TransparencyError("invalid_id", "Fact record id requires non-empty subject and key.")
        return ("fact", subject, key)
    if raw.startswith("learning:"):
        entry_id = raw[9:].strip()
        if not entry_id:
            raise TransparencyError("invalid_id", "Learning record id requires non-empty entry_id.")
        return ("learning", entry_id, None)
    if raw.startswith("wiki:"):
        rel_path = raw[5:].strip()
        if not rel_path or ".." in Path(rel_path).parts:
            raise TransparencyError("invalid_id", "Invalid wiki record id.")
        return ("wiki", rel_path, None)
    raise TransparencyError("invalid_id", f"Unknown memory record id prefix: {raw!r}")


class MemoryTransparencyService:
    """Unified read/update/forget/explain and project-scope service over Jaeger memory stores."""

    def __init__(
        self,
        *,
        memory_store: Any = None,
        learning_store: Any = None,
        wiki_store: Any = None,
        state_dir: Path | None = None,
        turn_excerpt_resolver: Callable[[str, str | None], str | None] | None = None,
    ) -> None:
        self._memory_store = memory_store
        self._learning_store = learning_store
        self._wiki_store = wiki_store
        self._state_dir = Path(state_dir) if state_dir is not None else None
        self._turn_excerpt_resolver = turn_excerpt_resolver
        self._mem_conn: sqlite3.Connection | None = None
        self._init_meta_tables()

    def _meta_connect(self) -> sqlite3.Connection:
        if self._memory_store is not None and hasattr(self._memory_store, "_connect"):
            return self._memory_store._connect()  # noqa: SLF001
        if self._state_dir is not None:
            self._state_dir.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(self._state_dir / "memory_transparency.db")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA busy_timeout=5000")
            return conn
        if self._mem_conn is None:
            self._mem_conn = sqlite3.connect(":memory:", check_same_thread=False)
        return self._mem_conn

    def _init_meta_tables(self) -> None:
        conn = self._meta_connect()
        try:
            with conn:
                conn.execute(
                    """CREATE TABLE IF NOT EXISTS memory_record_meta (
                        record_id TEXT PRIMARY KEY,
                        scope TEXT NOT NULL DEFAULT 'global',
                        project_id TEXT,
                        source_session_id TEXT,
                        source_turn_id TEXT,
                        reason TEXT,
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL
                    )"""
                )
                conn.execute(
                    """CREATE TABLE IF NOT EXISTS project_memory_scope (
                        project_id TEXT PRIMARY KEY,
                        mode TEXT NOT NULL DEFAULT 'default',
                        updated_at REAL NOT NULL
                    )"""
                )
        finally:
            if conn is not self._mem_conn:
                conn.close()

    def _load_meta_map(self) -> dict[str, dict[str, Any]]:
        conn = self._meta_connect()
        try:
            rows = conn.execute(
                """SELECT record_id, scope, project_id, source_session_id,
                          source_turn_id, reason, created_at, updated_at
                   FROM memory_record_meta"""
            ).fetchall()
        finally:
            if conn is not self._mem_conn:
                conn.close()
        return {
            r[0]: {
                "scope": r[1],
                "project_id": r[2],
                "source_session_id": r[3],
                "source_turn_id": r[4],
                "reason": r[5],
                "created_at": float(r[6] or 0.0),
                "updated_at": float(r[7] or 0.0),
            }
            for r in rows
        }

    def _get_meta(self, record_id: str) -> dict[str, Any] | None:
        conn = self._meta_connect()
        try:
            row = conn.execute(
                """SELECT scope, project_id, source_session_id,
                          source_turn_id, reason, created_at, updated_at
                   FROM memory_record_meta
                   WHERE record_id = ?""",
                (record_id,),
            ).fetchone()
        finally:
            if conn is not self._mem_conn:
                conn.close()
        if not row:
            return None
        return {
            "scope": row[0],
            "project_id": row[1],
            "source_session_id": row[2],
            "source_turn_id": row[3],
            "reason": row[4],
            "created_at": float(row[5] or 0.0),
            "updated_at": float(row[6] or 0.0),
        }

    def record_provenance(
        self,
        record_id: str,
        *,
        scope: str = "global",
        project_id: str | None = None,
        source_session_id: str | None = None,
        source_turn_id: str | None = None,
        reason: str | None = None,
    ) -> None:
        """Persist or update provenance and scope metadata for a memory record."""
        if scope not in VALID_RECORD_SCOPES:
            raise TransparencyError("invalid_argument", f"Invalid scope: {scope!r}")
        pid = (project_id or "").strip() or None
        if scope == "project" and not pid:
            raise TransparencyError("invalid_argument", "project_id is required when scope is 'project'.")
        if scope == "global":
            pid = None
        now = time.time()
        existing = self._get_meta(record_id)
        created_at = existing["created_at"] if existing else now
        conn = self._meta_connect()
        try:
            with conn:
                conn.execute(
                    """INSERT OR REPLACE INTO memory_record_meta(
                        record_id, scope, project_id, source_session_id,
                        source_turn_id, reason, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        record_id,
                        scope,
                        pid,
                        source_session_id if source_session_id is not None else (existing["source_session_id"] if existing else None),
                        source_turn_id if source_turn_id is not None else (existing["source_turn_id"] if existing else None),
                        reason if reason is not None else (existing["reason"] if existing else None),
                        created_at,
                        now,
                    ),
                )
        finally:
            if conn is not self._mem_conn:
                conn.close()

    def _delete_meta(self, record_ids: list[str]) -> None:
        if not record_ids:
            return
        conn = self._meta_connect()
        try:
            with conn:
                conn.executemany("DELETE FROM memory_record_meta WHERE record_id = ?", [(rid,) for rid in record_ids])
        finally:
            if conn is not self._mem_conn:
                conn.close()

    def get_project_memory_scope(self, project_id: str) -> dict[str, Any]:
        pid = str(project_id or "").strip()
        if not pid:
            raise TransparencyError("invalid_argument", "project_id is required.")
        conn = self._meta_connect()
        try:
            row = conn.execute(
                "SELECT mode, updated_at FROM project_memory_scope WHERE project_id = ?",
                (pid,),
            ).fetchone()
        finally:
            if conn is not self._mem_conn:
                conn.close()
        if not row:
            return {"project_id": pid, "mode": "default", "updated_at": None}
        return {"project_id": pid, "mode": str(row[0]), "updated_at": float(row[1])}

    def set_project_memory_scope(self, project_id: str, mode: str) -> dict[str, Any]:
        pid = str(project_id or "").strip()
        if not pid:
            raise TransparencyError("invalid_argument", "project_id is required.")
        clean_mode = str(mode or "").strip()
        if clean_mode not in VALID_PROJECT_MEMORY_MODES:
            raise TransparencyError(
                "invalid_argument",
                f"Invalid memory scope mode {clean_mode!r}; expected one of {sorted(VALID_PROJECT_MEMORY_MODES)}.",
            )
        now = time.time()
        conn = self._meta_connect()
        try:
            with conn:
                conn.execute(
                    """INSERT OR REPLACE INTO project_memory_scope(project_id, mode, updated_at)
                       VALUES (?, ?, ?)""",
                    (pid, clean_mode, now),
                )
        finally:
            if conn is not self._mem_conn:
                conn.close()
        return {"project_id": pid, "mode": clean_mode, "updated_at": now}

    def _collect_facts(self, meta_map: dict[str, dict[str, Any]]) -> list[MemoryRecord]:
        if self._memory_store is None or not hasattr(self._memory_store, "_connect"):
            return []
        with self._memory_store._connect() as conn:  # noqa: SLF001
            rows = conn.execute(
                "SELECT subject, key, value, category, updated_at FROM facts ORDER BY updated_at DESC"
            ).fetchall()
        records: list[MemoryRecord] = []
        for subject, key, value, category, updated_at in rows:
            rid = make_fact_record_id(str(subject), str(key))
            meta = meta_map.get(rid) or {}
            is_user = str(subject) == "user" and str(category or "").lower() in {"user", "profile", "user_profile"}
            ts = float(updated_at or 0.0)
            records.append(
                MemoryRecord(
                    id=rid,
                    kind="user" if is_user else "fact",
                    key=f"{subject}:{key}",
                    text=str(value),
                    scope=str(meta.get("scope") or "global"),
                    project_id=meta.get("project_id"),
                    source_session_id=meta.get("source_session_id"),
                    source_turn_id=meta.get("source_turn_id"),
                    created_at=float(meta.get("created_at") or ts),
                    updated_at=max(ts, float(meta.get("updated_at") or 0.0)),
                    reason=meta.get("reason"),
                    category=str(category) if category else None,
                )
            )
        return records

    def _collect_learning(self, meta_map: dict[str, dict[str, Any]]) -> list[MemoryRecord]:
        if self._learning_store is None or not hasattr(self._learning_store, "list_entries"):
            return []
        entries = self._learning_store.list_entries(limit=500)
        records: list[MemoryRecord] = []
        for entry in entries:
            rid = make_learning_record_id(entry.entry_id)
            meta = meta_map.get(rid) or {}
            records.append(
                MemoryRecord(
                    id=rid,
                    kind="learning",
                    key=f"{entry.scope}:{entry.subject}",
                    text=str(entry.content),
                    scope=str(meta.get("scope") or "global"),
                    project_id=meta.get("project_id"),
                    source_session_id=meta.get("source_session_id"),
                    source_turn_id=meta.get("source_turn_id"),
                    created_at=float(entry.created_at or meta.get("created_at") or 0.0),
                    updated_at=max(float(entry.updated_at or 0.0), float(meta.get("updated_at") or 0.0)),
                    reason=meta.get("reason"),
                    category=str(entry.scope),
                    tags=tuple(entry.tags or ()),
                )
            )
        return records

    def _collect_wiki(self, meta_map: dict[str, dict[str, Any]]) -> list[MemoryRecord]:
        if self._wiki_store is None or not hasattr(self._wiki_store, "browse"):
            return []
        pages = self._wiki_store.browse()
        records: list[MemoryRecord] = []
        for page in pages:
            rel_path = str(page.get("path") or "").strip()
            if not rel_path:
                continue
            rid = make_wiki_record_id(rel_path)
            meta = meta_map.get(rid) or {}
            text = ""
            try:
                content = str(self._wiki_store.read_page(rel_path).get("content") or "")
                text = content[:2000]
            except Exception:  # noqa: BLE001
                logger.warning("Failed to read wiki page %s during listing", rel_path, exc_info=True)
                text = str(page.get("title") or rel_path)
            mtime = float(page.get("updated_at") or page.get("mtime") or 0.0)
            records.append(
                MemoryRecord(
                    id=rid,
                    kind="wiki",
                    key=rel_path,
                    text=text,
                    scope=str(meta.get("scope") or "global"),
                    project_id=meta.get("project_id"),
                    source_session_id=meta.get("source_session_id"),
                    source_turn_id=meta.get("source_turn_id"),
                    created_at=float(meta.get("created_at") or mtime),
                    updated_at=max(mtime, float(meta.get("updated_at") or 0.0)),
                    reason=meta.get("reason"),
                    category=str(page.get("section") or "wiki"),
                )
            )
        return records

    def list_records(
        self,
        *,
        scope: str | None = None,
        project_id: str | None = None,
        kind: str | None = None,
        query: str | None = None,
        limit: int = 100,
        respect_project_mode: bool = False,
    ) -> list[MemoryRecord]:
        if scope is not None and scope not in VALID_RECORD_SCOPES:
            raise TransparencyError("invalid_argument", f"Invalid scope: {scope!r}")
        if kind is not None and kind not in VALID_RECORD_KINDS:
            raise TransparencyError("invalid_argument", f"Invalid kind: {kind!r}")

        pid = (project_id or "").strip() or None
        effective_scope = scope
        if respect_project_mode and pid:
            mode = self.get_project_memory_scope(pid)["mode"]
            if mode == "off":
                return []
            if mode == "project_only":
                effective_scope = "project"

        meta_map = self._load_meta_map()
        all_records: list[MemoryRecord] = []
        if kind in (None, "fact", "user"):
            all_records.extend(self._collect_facts(meta_map))
        if kind in (None, "learning"):
            all_records.extend(self._collect_learning(meta_map))
        if kind in (None, "wiki"):
            all_records.extend(self._collect_wiki(meta_map))

        needle = (query or "").strip().lower()
        filtered: list[MemoryRecord] = []
        for rec in all_records:
            if kind is not None and rec.kind != kind:
                continue
            if effective_scope is not None and rec.scope != effective_scope:
                continue
            if pid is not None:
                if effective_scope == "project":
                    if rec.project_id != pid:
                        continue
                elif rec.scope == "project" and rec.project_id != pid:
                    continue
            if needle:
                haystack = " ".join(
                    filter(None, [rec.id, rec.key, rec.text, rec.category or "", rec.reason or "", " ".join(rec.tags)])
                ).lower()
                if needle not in haystack:
                    continue
            filtered.append(rec)

        filtered.sort(key=lambda r: (-r.updated_at, r.id))
        clamped = max(1, min(int(limit), 500))
        return filtered[:clamped]

    def get_record(self, record_id: str) -> MemoryRecord | None:
        store_kind, primary, secondary = _parse_record_id(record_id)
        meta = self._get_meta(record_id) or {}
        if store_kind == "fact":
            if self._memory_store is None or not hasattr(self._memory_store, "_connect"):
                return None
            with self._memory_store._connect() as conn:  # noqa: SLF001
                row = conn.execute(
                    "SELECT subject, key, value, category, updated_at FROM facts WHERE subject = ? AND key = ?",
                    (primary, secondary),
                ).fetchone()
            if not row:
                return None
            subject, key, value, category, updated_at = row
            is_user = str(subject) == "user" and str(category or "").lower() in {"user", "profile", "user_profile"}
            ts = float(updated_at or 0.0)
            return MemoryRecord(
                id=record_id,
                kind="user" if is_user else "fact",
                key=f"{subject}:{key}",
                text=str(value),
                scope=str(meta.get("scope") or "global"),
                project_id=meta.get("project_id"),
                source_session_id=meta.get("source_session_id"),
                source_turn_id=meta.get("source_turn_id"),
                created_at=float(meta.get("created_at") or ts),
                updated_at=max(ts, float(meta.get("updated_at") or 0.0)),
                reason=meta.get("reason"),
                category=str(category) if category else None,
            )

        if store_kind == "learning":
            if self._learning_store is None or not hasattr(self._learning_store, "_connect"):
                return None
            with self._learning_store._connect() as conn:  # noqa: SLF001
                row = conn.execute(
                    "SELECT * FROM learning_entries WHERE entry_id = ?",
                    (primary,),
                ).fetchone()
            if not row:
                return None
            entry = self._learning_store._row_to_entry(row)  # noqa: SLF001
            return MemoryRecord(
                id=record_id,
                kind="learning",
                key=f"{entry.scope}:{entry.subject}",
                text=str(entry.content),
                scope=str(meta.get("scope") or "global"),
                project_id=meta.get("project_id"),
                source_session_id=meta.get("source_session_id"),
                source_turn_id=meta.get("source_turn_id"),
                created_at=float(entry.created_at or meta.get("created_at") or 0.0),
                updated_at=max(float(entry.updated_at or 0.0), float(meta.get("updated_at") or 0.0)),
                reason=meta.get("reason"),
                category=str(entry.scope),
                tags=tuple(entry.tags or ()),
            )

        if store_kind == "wiki":
            if self._wiki_store is None or not hasattr(self._wiki_store, "read_page"):
                return None
            try:
                page = self._wiki_store.read_page(primary)
            except Exception:  # noqa: BLE001
                logger.warning("Failed to read wiki page %s", primary, exc_info=True)
                return None
            mtime = float(page.get("updated_at") or page.get("mtime") or 0.0)
            return MemoryRecord(
                id=record_id,
                kind="wiki",
                key=primary,
                text=str(page.get("content") or ""),
                scope=str(meta.get("scope") or "global"),
                project_id=meta.get("project_id"),
                source_session_id=meta.get("source_session_id"),
                source_turn_id=meta.get("source_turn_id"),
                created_at=float(meta.get("created_at") or mtime),
                updated_at=max(mtime, float(meta.get("updated_at") or 0.0)),
                reason=meta.get("reason"),
                category=str(page.get("section") or "wiki"),
            )
        return None

    def update_record(
        self,
        record_id: str,
        *,
        text: str | None = None,
        scope: str | None = None,
        project_id: str | None = None,
        reason: str | None = None,
    ) -> MemoryRecord:
        existing = self.get_record(record_id)
        if existing is None:
            raise TransparencyError("not_found", f"Memory record not found: {record_id}")

        store_kind, primary, secondary = _parse_record_id(record_id)
        now = time.time()

        if text is not None:
            clean_text = str(text).strip()
            if not clean_text:
                raise TransparencyError("invalid_argument", "text cannot be empty.")
            if store_kind == "fact":
                with self._memory_store._connect() as conn:  # noqa: SLF001
                    conn.execute(
                        "UPDATE facts SET value = ?, updated_at = ? WHERE subject = ? AND key = ?",
                        (clean_text, now, primary, secondary),
                    )
            elif store_kind == "learning":
                with self._learning_store._connect() as conn:  # noqa: SLF001
                    conn.execute(
                        "UPDATE learning_entries SET content = ?, updated_at = ? WHERE entry_id = ?",
                        (clean_text, now, primary),
                    )
            elif store_kind == "wiki":
                parts = Path(primary).parts
                if len(parts) != 2:
                    raise TransparencyError("invalid_id", "Wiki path must be '<section>/<name>'.")
                self._wiki_store.write_page(section=parts[0], name=Path(parts[1]).stem, content=clean_text)

        if scope is not None or project_id is not None or reason is not None:
            new_scope = scope if scope is not None else existing.scope
            new_pid = project_id if project_id is not None else existing.project_id
            self.record_provenance(
                record_id,
                scope=new_scope,
                project_id=new_pid,
                reason=reason if reason is not None else existing.reason,
            )

        updated = self.get_record(record_id)
        if updated is None:
            raise TransparencyError("not_found", f"Memory record disappeared after update: {record_id}")
        return updated

    def forget_record(self, record_id: str, *, cascade: bool = True) -> dict[str, Any]:
        existing = self.get_record(record_id)
        if existing is None:
            raise TransparencyError("not_found", f"Memory record not found: {record_id}")

        store_kind, primary, secondary = _parse_record_id(record_id)
        removed: list[str] = [record_id]

        if store_kind == "fact":
            with self._memory_store._connect() as conn:  # noqa: SLF001
                conn.execute("DELETE FROM facts WHERE subject = ? AND key = ?", (primary, secondary))
        elif store_kind == "learning":
            ids = self._learning_store.forget(primary, cascade=cascade)
            removed = [make_learning_record_id(eid) for eid in ids] or [record_id]
        elif store_kind == "wiki":
            safe_entries = self._wiki_store._safe_entries()  # noqa: SLF001
            target = safe_entries.get(primary)
            if target is None or not target.exists():
                raise TransparencyError("not_found", f"Wiki page not found: {primary}")
            target.unlink()

        self._delete_meta(removed)
        return {"deleted": record_id, "removed": removed, "count": len(removed)}

    def explain_record(self, record_id: str) -> MemoryExplanation:
        record = self.get_record(record_id)
        if record is None:
            raise TransparencyError("not_found", f"Memory record not found: {record_id}")

        store_kind, primary, _ = _parse_record_id(record_id)
        recall_count = 0
        parent_ids: tuple[str, ...] = ()
        origin_store = "facts" if store_kind == "fact" else store_kind

        if store_kind == "learning" and self._learning_store is not None:
            with self._learning_store._connect() as conn:  # noqa: SLF001
                row = conn.execute(
                    "SELECT * FROM learning_entries WHERE entry_id = ?",
                    (primary,),
                ).fetchone()
            if row:
                entry = self._learning_store._row_to_entry(row)  # noqa: SLF001
                recall_count = int(entry.recall_count or 0)
                parent_ids = tuple(entry.parent_ids or ())

        excerpt: str | None = None
        if record.source_session_id and self._turn_excerpt_resolver is not None:
            try:
                excerpt = self._turn_excerpt_resolver(record.source_session_id, record.source_turn_id)
            except Exception:  # noqa: BLE001
                logger.warning("Failed to resolve turn excerpt for %s", record.source_session_id, exc_info=True)
                excerpt = None

        reason = (record.reason or "").strip()
        if not reason:
            if store_kind == "fact":
                cat = f" ({record.category})" if record.category else ""
                reason = f"Saved as a {record.scope} fact{cat} under {record.key}."
            elif store_kind == "learning":
                reason = (
                    f"Learned entry in {record.category or 'learning'} scope "
                    f"(recalled {recall_count} time{'s' if recall_count != 1 else ''})."
                )
            else:
                reason = f"Stored as local wiki page {record.key}."

        return MemoryExplanation(
            record=record,
            reason=reason,
            source_session_id=record.source_session_id,
            source_turn_id=record.source_turn_id,
            source_excerpt=excerpt,
            origin_store=origin_store,
            recall_count=recall_count,
            parent_ids=parent_ids,
        )


__all__ = [
    "MemoryExplanation",
    "MemoryRecord",
    "MemoryTransparencyService",
    "TransparencyError",
    "VALID_PROJECT_MEMORY_MODES",
    "VALID_RECORD_KINDS",
    "VALID_RECORD_SCOPES",
    "make_fact_record_id",
    "make_learning_record_id",
    "make_wiki_record_id",
]
