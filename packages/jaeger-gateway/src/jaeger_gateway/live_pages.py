"""Bot-Built Live Pages: SQLite WAL persistent interactive dashboards & docs (Rakazo Pages pattern).

Zero Docker/Postgres: stores versioned Markdown or sandboxed HTML pages created & updated in place
by Jaeger or specialist bots, ready for full-screen Studio viewing and 'Ask bot about this page'.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

__all__ = ["LivePage", "LivePageStore"]

_SLUG_RE = re.compile(r"[^a-z0-9-]+")
_SCRIPT_EVENT_RE = re.compile(r"\bon(?:error|load|click|mouseover)\s*=", re.IGNORECASE)


def _slugify(text: str) -> str:
    clean = _SLUG_RE.sub("-", str(text or "").strip().lower()).strip("-")
    return clean[:64] or f"page-{uuid.uuid4().hex[:6]}"


@dataclass
class LivePage:
    page_id: str
    slug: str
    title: str
    bot_id: str
    format: str  # markdown | html
    content: str
    summary: str = ""
    version: int = 1
    pinned: bool = False
    created_at: float = 0.0
    updated_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class LivePageStore:
    """SQLite WAL store for persistent bot-built dashboards and documents with revision history."""

    def __init__(self, state_dir: Path | str) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = self._dir / "live_pages.sqlite3"
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS live_pages (
                    page_id TEXT PRIMARY KEY,
                    slug TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    bot_id TEXT NOT NULL DEFAULT 'chief',
                    format TEXT NOT NULL DEFAULT 'markdown',
                    content TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    version INTEGER NOT NULL DEFAULT 1,
                    pinned INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS live_page_revisions (
                    rev_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    page_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    updated_by TEXT NOT NULL DEFAULT 'chief',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_live_pages_updated ON live_pages(pinned DESC, updated_at DESC);
                """
            )

    @staticmethod
    def _row_to_page(row: sqlite3.Row) -> LivePage:
        return LivePage(
            page_id=str(row["page_id"]),
            slug=str(row["slug"]),
            title=str(row["title"]),
            bot_id=str(row["bot_id"]),
            format=str(row["format"]),
            content=str(row["content"]),
            summary=str(row["summary"]),
            version=int(row["version"]),
            pinned=bool(row["pinned"]),
            created_at=float(row["created_at"]),
            updated_at=float(row["updated_at"]),
        )

    def upsert_page(
        self,
        *,
        title: str,
        content: str,
        slug: str = "",
        bot_id: str = "chief",
        fmt: str = "markdown",
        summary: str = "",
        pinned: bool | None = None,
    ) -> LivePage:
        clean_title = " ".join(str(title or "").split()).strip()[:140]
        clean_content = str(content or "")
        if not clean_title or not clean_content.strip():
            raise ValueError("title and non-empty content are required.")
        if len(clean_content) > 512_000:
            raise ValueError("Page content exceeds 512 KB limit.")
        clean_fmt = "html" if str(fmt or "markdown").strip().lower() == "html" else "markdown"
        clean_slug = _slugify(slug or clean_title)
        clean_bot = str(bot_id or "chief").strip().lower()[:40] or "chief"
        clean_summary = str(summary or "").strip()[:300]
        now = time.time()

        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT * FROM live_pages WHERE slug = ?", (clean_slug,)).fetchone()
            if existing is None:
                pid = f"pg_{uuid.uuid4().hex[:10]}"
                version = 1
                is_pinned = 1 if bool(pinned) else 0
                conn.execute(
                    """INSERT INTO live_pages(page_id, slug, title, bot_id, format, content, summary, version, pinned, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (pid, clean_slug, clean_title, clean_bot, clean_fmt, clean_content, clean_summary, version, is_pinned, now, now),
                )
            else:
                pid = str(existing["page_id"])
                version = int(existing["version"]) + 1
                is_pinned = int(existing["pinned"]) if pinned is None else (1 if pinned else 0)
                conn.execute(
                    """UPDATE live_pages
                       SET title = ?, bot_id = ?, format = ?, content = ?, summary = ?, version = ?, pinned = ?, updated_at = ?
                       WHERE page_id = ?""",
                    (clean_title, clean_bot, clean_fmt, clean_content, clean_summary or str(existing["summary"]), version, is_pinned, now, pid),
                )
            conn.execute(
                "INSERT INTO live_page_revisions(page_id, version, content, updated_by, created_at) VALUES (?, ?, ?, ?, ?)",
                (pid, version, clean_content, clean_bot, now),
            )
            row = conn.execute("SELECT * FROM live_pages WHERE page_id = ?", (pid,)).fetchone()
        return self._row_to_page(row)

    def get(self, page_id_or_slug: str) -> LivePage | None:
        key = str(page_id_or_slug or "").strip()
        if not key:
            return None
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM live_pages WHERE page_id = ? OR slug = ? LIMIT 1",
                (key, key.lower()),
            ).fetchone()
        return self._row_to_page(row) if row is not None else None

    def list_pages(self, *, bot_id: str | None = None, limit: int = 50) -> list[LivePage]:
        with self._lock, self._connect() as conn:
            if bot_id:
                rows = conn.execute(
                    "SELECT * FROM live_pages WHERE bot_id = ? ORDER BY pinned DESC, updated_at DESC LIMIT ?",
                    (str(bot_id).strip().lower(), max(1, min(int(limit), 200))),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM live_pages ORDER BY pinned DESC, updated_at DESC LIMIT ?",
                    (max(1, min(int(limit), 200)),),
                ).fetchall()
        return [self._row_to_page(r) for r in rows]

    def list_revisions(self, page_id: str, *, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT version, updated_by, created_at, length(content) AS bytes FROM live_page_revisions WHERE page_id = ? ORDER BY version DESC LIMIT ?",
                (str(page_id), max(1, min(int(limit), 100))),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_page(self, page_id_or_slug: str) -> bool:
        page = self.get(page_id_or_slug)
        if page is None:
            return False
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM live_page_revisions WHERE page_id = ?", (page.page_id,))
            cur = conn.execute("DELETE FROM live_pages WHERE page_id = ?", (page.page_id,))
        return cur.rowcount > 0

    @staticmethod
    def safe_render_headers() -> dict[str, str]:
        """Strict CSP sandbox headers so HTML dashboards never access parent origin or cookies."""
        return {
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:;",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        }
