"""Per-specialist durable memory store with strict isolation and owner visibility (F-020)."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

_SLUG_RE = re.compile(r"[^a-z0-9_-]+")
_TOKEN_RE = re.compile(r"[a-z0-9_./-]{2,}", re.IGNORECASE)
_MAX_CONTENT_CHARS = 4_000
_MAX_KEY_CHARS = 120
_MAX_CATEGORY_CHARS = 48
_MAX_TAGS = 12


def normalize_specialist_id(specialist_id: str) -> str:
    """Normalize a specialist identifier into a safe, canonical lowercase slug."""
    raw = str(specialist_id or "").strip().lower().lstrip("@")
    cleaned = _SLUG_RE.sub("_", raw).strip("_")[:64]
    if not cleaned:
        raise ValueError("specialist_id must be a non-empty identifier")
    return cleaned


@dataclass(frozen=True)
class SpecialistMemoryNote:
    """Immutable durable memory note owned by a single specialist."""

    note_id: str
    specialist_id: str
    key: str
    content: str
    category: str
    tags: tuple[str, ...]
    source: str
    created_at: float
    updated_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "note_id": self.note_id,
            "specialist_id": self.specialist_id,
            "key": self.key,
            "content": self.content,
            "category": self.category,
            "tags": list(self.tags),
            "source": self.source,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class _ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> bool:
        try:
            return super().__exit__(exc_type, exc_val, exc_tb)
        finally:
            self.close()


class SpecialistMemoryStore:
    """SQLite WAL store for durable per-specialist notes, isolated by specialist_id."""

    def __init__(self, state_dir: Path | str) -> None:
        self._state_dir = Path(state_dir).expanduser().resolve()
        self._state_dir.mkdir(parents=True, exist_ok=True)
        self._db_path = self._state_dir / "specialist_memory.sqlite3"
        self._lock = threading.RLock()
        self._init_db()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self._db_path),
            timeout=5.0,
            check_same_thread=False,
            factory=_ClosingConnection,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """CREATE TABLE IF NOT EXISTS specialist_notes (
                    note_id TEXT PRIMARY KEY,
                    specialist_id TEXT NOT NULL,
                    note_key TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'note',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    source TEXT NOT NULL DEFAULT 'specialist',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )"""
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_specialist_notes_owner "
                "ON specialist_notes(specialist_id, updated_at DESC)"
            )
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_specialist_notes_key "
                "ON specialist_notes(specialist_id, note_key) WHERE note_key != ''"
            )

    @staticmethod
    def _row_to_note(row: sqlite3.Row) -> SpecialistMemoryNote:
        try:
            raw_tags = json.loads(row["tags_json"] or "[]")
        except json.JSONDecodeError:
            raw_tags = []
        tags = tuple(str(t).strip() for t in raw_tags if str(t).strip()) if isinstance(raw_tags, list) else ()
        return SpecialistMemoryNote(
            note_id=str(row["note_id"]),
            specialist_id=str(row["specialist_id"]),
            key=str(row["note_key"] or ""),
            content=str(row["content"]),
            category=str(row["category"] or "note"),
            tags=tags,
            source=str(row["source"] or "specialist"),
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
        )

    def record(
        self,
        specialist_id: str,
        content: str,
        *,
        key: str = "",
        category: str = "note",
        tags: Sequence[str] = (),
        source: str = "specialist",
    ) -> SpecialistMemoryNote:
        """Record or update a durable note strictly inside specialist_id's namespace."""
        sid = normalize_specialist_id(specialist_id)
        clean_content = str(content or "").strip()
        if not clean_content:
            raise ValueError("content must be non-empty")
        if len(clean_content) > _MAX_CONTENT_CHARS:
            clean_content = clean_content[:_MAX_CONTENT_CHARS].rstrip()
        clean_key = str(key or "").strip()[:_MAX_KEY_CHARS]
        clean_cat = re.sub(r"[^a-z0-9_-]+", "_", str(category or "note").strip().lower()).strip("_")[:_MAX_CATEGORY_CHARS] or "note"
        clean_tags: list[str] = []
        for raw_t in tags:
            t = str(raw_t or "").strip().lower()[:40]
            if t and t not in clean_tags:
                clean_tags.append(t)
            if len(clean_tags) >= _MAX_TAGS:
                break
        clean_source = str(source or "specialist").strip().lower()[:32] or "specialist"
        now = time.time()

        with self._lock, self._connect() as conn:
            if clean_key:
                existing = conn.execute(
                    "SELECT note_id, created_at FROM specialist_notes WHERE specialist_id = ? AND note_key = ?",
                    (sid, clean_key),
                ).fetchone()
                if existing is not None:
                    note_id = str(existing["note_id"])
                    conn.execute(
                        """UPDATE specialist_notes
                           SET content = ?, category = ?, tags_json = ?, source = ?, updated_at = ?
                           WHERE note_id = ? AND specialist_id = ?""",
                        (clean_content, clean_cat, json.dumps(clean_tags), clean_source, now, note_id, sid),
                    )
                    row = conn.execute(
                        "SELECT * FROM specialist_notes WHERE note_id = ? AND specialist_id = ?",
                        (note_id, sid),
                    ).fetchone()
                    return self._row_to_note(row)
            note_id = f"sm_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """INSERT INTO specialist_notes(
                    note_id, specialist_id, note_key, content, category, tags_json, source, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (note_id, sid, clean_key, clean_content, clean_cat, json.dumps(clean_tags), clean_source, now, now),
            )
            row = conn.execute(
                "SELECT * FROM specialist_notes WHERE note_id = ? AND specialist_id = ?",
                (note_id, sid),
            ).fetchone()
            return self._row_to_note(row)

    def recall(
        self,
        specialist_id: str,
        *,
        query: str = "",
        category: str = "",
        limit: int = 20,
    ) -> list[SpecialistMemoryNote]:
        """Recall notes belonging ONLY to specialist_id."""
        sid = normalize_specialist_id(specialist_id)
        lim = max(1, min(int(limit), 100))
        clean_cat = str(category or "").strip().lower()
        clean_q = str(query or "").strip().lower()

        with self._lock, self._connect() as conn:
            if clean_cat:
                rows = conn.execute(
                    "SELECT * FROM specialist_notes WHERE specialist_id = ? AND category = ? ORDER BY updated_at DESC LIMIT ?",
                    (sid, clean_cat, 200 if clean_q else lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM specialist_notes WHERE specialist_id = ? ORDER BY updated_at DESC LIMIT ?",
                    (sid, 200 if clean_q else lim),
                ).fetchall()

        notes = [self._row_to_note(r) for r in rows]
        if not clean_q:
            return notes[:lim]

        tokens = [t.lower() for t in _TOKEN_RE.findall(clean_q)]
        if not tokens:
            tokens = [clean_q]

        scored: list[tuple[int, float, SpecialistMemoryNote]] = []
        for note in notes:
            haystack = f"{note.key} {note.category} {' '.join(note.tags)} {note.content}".lower()
            hits = 0
            if clean_q in haystack:
                hits += 5
            for tok in tokens:
                if tok in haystack:
                    hits += 2
            if hits > 0:
                scored.append((hits, note.updated_at, note))
        scored.sort(key=lambda item: (-item[0], -item[1]))
        return [n for _, _, n in scored[:lim]]

    def delete(self, specialist_id: str, note_id_or_key: str) -> bool:
        """Delete a note by note_id or key, strictly scoped to specialist_id."""
        sid = normalize_specialist_id(specialist_id)
        target = str(note_id_or_key or "").strip()
        if not target:
            return False
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM specialist_notes WHERE specialist_id = ? AND (note_id = ? OR (note_key != '' AND note_key = ?))",
                (sid, target, target),
            )
            return cur.rowcount > 0

    def list_specialists(self) -> list[dict[str, Any]]:
        """Owner-facing summary of all specialists with durable memory notes."""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT specialist_id, COUNT(*) AS note_count, MAX(updated_at) AS last_updated_at
                   FROM specialist_notes
                   GROUP BY specialist_id
                   ORDER BY last_updated_at DESC"""
            ).fetchall()
        return [
            {
                "specialist_id": str(r["specialist_id"]),
                "note_count": int(r["note_count"]),
                "last_updated_at": float(r["last_updated_at"]),
            }
            for r in rows
        ]

    def list_all_for_owner(
        self,
        *,
        specialist_id: str = "",
        query: str = "",
        limit: int = 100,
    ) -> list[SpecialistMemoryNote]:
        """Owner visibility across one or all specialists."""
        if specialist_id:
            return self.recall(specialist_id, query=query, limit=limit)
        lim = max(1, min(int(limit), 200))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM specialist_notes ORDER BY updated_at DESC LIMIT ?",
                (lim,),
            ).fetchall()
        notes = [self._row_to_note(r) for r in rows]
        clean_q = str(query or "").strip().lower()
        if not clean_q:
            return notes
        return [
            n
            for n in notes
            if clean_q in f"{n.specialist_id} {n.key} {n.category} {' '.join(n.tags)} {n.content}".lower()
        ]

    def render_prompt_block(
        self,
        specialist_id: str,
        *,
        limit: int = 12,
        max_chars: int = 2_400,
    ) -> str:
        """Render a bounded prompt block of this specialist's own durable notes."""
        try:
            notes = self.recall(specialist_id, limit=limit)
        except ValueError:
            return ""
        if not notes:
            return ""
        sid = normalize_specialist_id(specialist_id)
        header = f"[Specialist Memory (@{sid})]"
        lines: list[str] = [header]
        used = len(header)
        for note in notes:
            prefix = f"- [{note.category}]"
            if note.key:
                prefix += f" {note.key}:"
            body = re.sub(r"\s+", " ", note.content).strip()[:280]
            line = f"{prefix} {body}"
            if used + len(line) + 1 > max_chars:
                break
            lines.append(line)
            used += len(line) + 1
        return "\n".join(lines) if len(lines) > 1 else ""
