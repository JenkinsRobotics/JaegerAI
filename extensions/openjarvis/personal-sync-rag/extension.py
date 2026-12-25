"""Personal Incremental Sync & Hybrid RAG extension for JaegerAI.

Adapted from OpenJarvis (Apache-2.0) by OpenJarvis Contributors
(Stanford Hazy Research / Scaling Intelligence Lab).
Pure Python stdlib (sqlite3 WAL + FTS5 + RRF) implementation.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
from typing import Any, Callable, Iterable, Mapping

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS sync_state (
    connector_id TEXT PRIMARY KEY,
    items_synced INTEGER NOT NULL DEFAULT 0,
    cursor TEXT,
    last_sync TEXT,
    error TEXT
);

CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY,
    connector_id TEXT NOT NULL,
    path TEXT NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]',
    updated_at TEXT NOT NULL,
    mtime REAL NOT NULL,
    content_hash TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
    doc_id UNINDEXED,
    title,
    content,
    tags
);
"""

_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_HASHTAG_RE = re.compile(r"(?:^|\s)#([a-zA-Z][a-zA-Z0-9_-]{1,31})")
_HEADING_RE = re.compile(r"^#\s+(.+)$", re.MULTILINE)
_MARKDOWN_EXTS = frozenset({".md", ".markdown", ".txt"})


def rrf_fuse(rankings: list[list[tuple[str, float]]], *, k: int = 60) -> list[tuple[str, float]]:
    """Fuse multiple ranked (doc_id, raw_score) lists using Reciprocal Rank Fusion."""
    scores: dict[str, float] = {}
    for ranked in rankings:
        for rank_idx, (doc_id, _raw) in enumerate(ranked, start=1):
            scores[doc_id] = scores.get(doc_id, 0.0) + (1.0 / (k + rank_idx))
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


def _quote_fts_query(query: str) -> str:
    tokens = _TOKEN_RE.findall((query or "").lower())
    if not tokens:
        return ""
    return " OR ".join(f'"{tok}"' for tok in tokens)


def _extract_title_and_tags(path: Path, content: str) -> tuple[str, list[str]]:
    heading = _HEADING_RE.search(content)
    title = heading.group(1).strip() if heading else path.stem
    tags = sorted({m.group(1).lower() for m in _HASHTAG_RE.finditer(content)})
    return title, tags


def _make_snippet(content: str, max_chars: int = 240) -> str:
    flat = " ".join((content or "").split())
    if len(flat) <= max_chars:
        return flat
    return flat[:max_chars].rstrip() + "..."


class IncrementalSyncEngine:
    """SQLite WAL sync engine with pre-fetch watermark cursors and FTS5+RRF search."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._db_path = str(db_path)
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.executescript(_SCHEMA_SQL)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def get_checkpoint(self, connector_id: str) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT connector_id, items_synced, cursor, last_sync, error FROM sync_state WHERE connector_id = ?",
            (connector_id,),
        ).fetchone()
        if row is None:
            return None
        return dict(row)

    def _save_checkpoint(
        self,
        connector_id: str,
        items_synced: int,
        *,
        cursor: str | None = None,
        last_sync: str | None = None,
        error: str | None = None,
    ) -> None:
        prior = self.get_checkpoint(connector_id)
        effective_last_sync = last_sync if last_sync is not None else (prior["last_sync"] if prior else None)
        self._conn.execute(
            """
            INSERT INTO sync_state (connector_id, items_synced, cursor, last_sync, error)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(connector_id) DO UPDATE SET
                items_synced = excluded.items_synced,
                cursor = excluded.cursor,
                last_sync = excluded.last_sync,
                error = excluded.error
            """,
            (connector_id, items_synced, cursor, effective_last_sync, error),
        )
        self._conn.commit()

    def upsert_document(
        self,
        *,
        doc_id: str,
        connector_id: str,
        path: str,
        title: str,
        content: str,
        tags: list[str],
        updated_at: str,
        mtime: float,
    ) -> bool:
        """Insert or update a document if its content hash changed. Returns True if written."""
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        existing = self._conn.execute(
            "SELECT content_hash FROM documents WHERE doc_id = ?",
            (doc_id,),
        ).fetchone()
        if existing is not None and existing["content_hash"] == content_hash:
            return False

        tags_json = json.dumps(tags)
        self._conn.execute(
            """
            INSERT INTO documents (doc_id, connector_id, path, title, content, tags_json, updated_at, mtime, content_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(doc_id) DO UPDATE SET
                connector_id = excluded.connector_id,
                path = excluded.path,
                title = excluded.title,
                content = excluded.content,
                tags_json = excluded.tags_json,
                updated_at = excluded.updated_at,
                mtime = excluded.mtime,
                content_hash = excluded.content_hash
            """,
            (doc_id, connector_id, path, title, content, tags_json, updated_at, mtime, content_hash),
        )
        self._conn.execute("DELETE FROM documents_fts WHERE doc_id = ?", (doc_id,))
        self._conn.execute(
            "INSERT INTO documents_fts (doc_id, title, content, tags) VALUES (?, ?, ?, ?)",
            (doc_id, title, content, " ".join(tags)),
        )
        return True

    def sync_markdown_folder(
        self,
        folder_path: str | Path,
        *,
        connector_id: str | None = None,
        now_fn: Callable[[], datetime] | None = None,
        on_before_commit: Callable[[], None] | None = None,
    ) -> dict[str, Any]:
        """Incrementally sync a local Markdown/Obsidian folder.

        Captures `sync_started_at` BEFORE scanning files so concurrent edits
        occurring mid-sync are guaranteed to be picked up on the next sync.
        """
        root = Path(folder_path).resolve()
        if not root.exists() or not root.is_dir():
            raise FileNotFoundError(f"Folder not found: {root}")

        cid = connector_id or f"markdown:{root.name}"
        clock = now_fn or (lambda: datetime.now(timezone.utc))
        prior = self.get_checkpoint(cid)
        prior_items = int(prior["items_synced"]) if prior else 0
        since_ts: float | None = None
        if prior and prior.get("last_sync"):
            since_ts = datetime.fromisoformat(prior["last_sync"]).timestamp()

        # Critical invariant: capture watermark BEFORE reading/fetching source items.
        sync_started_dt = clock()
        sync_started_at = sync_started_dt.isoformat()

        scanned = 0
        ingested = 0
        skipped = 0
        last_cursor: str | None = prior["cursor"] if prior else None

        try:
            for file_path in self._iter_markdown_files(root):
                scanned += 1
                stat = file_path.stat()
                rel = file_path.relative_to(root).as_posix()
                last_cursor = rel
                if since_ts is not None and stat.st_mtime < since_ts:
                    skipped += 1
                    continue

                content = file_path.read_text(encoding="utf-8", errors="replace")
                title, tags = _extract_title_and_tags(file_path, content)
                updated_at = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat()
                doc_id = f"{cid}:{rel}"
                wrote = self.upsert_document(
                    doc_id=doc_id,
                    connector_id=cid,
                    path=str(file_path),
                    title=title,
                    content=content,
                    tags=tags,
                    updated_at=updated_at,
                    mtime=stat.st_mtime,
                )
                if wrote:
                    ingested += 1
                else:
                    skipped += 1

            if on_before_commit is not None:
                on_before_commit()
            self._conn.commit()
        except Exception as exc:
            self._conn.rollback()
            self._save_checkpoint(
                cid,
                prior_items + ingested,
                cursor=last_cursor,
                error=str(exc),
            )
            raise

        self._save_checkpoint(
            cid,
            prior_items + ingested,
            cursor=last_cursor,
            last_sync=sync_started_at,
            error=None,
        )
        return {
            "connector_id": cid,
            "folder": str(root),
            "scanned": scanned,
            "ingested": ingested,
            "skipped": skipped,
            "watermark": sync_started_at,
        }

    def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        connector_id: str | None = None,
    ) -> dict[str, Any]:
        """Hybrid search combining FTS5 BM25 with metadata/recency/token-overlap via RRF."""
        limit = max(1, min(int(top_k or 5), 50))
        fts_query = _quote_fts_query(query)
        q_tokens = set(_TOKEN_RE.findall((query or "").lower()))

        bm25_ranked: list[tuple[str, float]] = []
        if fts_query:
            sql = (
                "SELECT d.doc_id, bm25(documents_fts) AS rank_score "
                "FROM documents_fts "
                "JOIN documents d ON d.doc_id = documents_fts.doc_id "
                "WHERE documents_fts MATCH ? "
            )
            params: list[Any] = [fts_query]
            if connector_id:
                sql += "AND d.connector_id = ? "
                params.append(connector_id)
            sql += "ORDER BY rank_score ASC LIMIT ?"
            params.append(limit * 4)
            for row in self._conn.execute(sql, params).fetchall():
                bm25_ranked.append((row["doc_id"], float(-row["rank_score"])))

        docs_sql = "SELECT doc_id, title, content, path, tags_json, updated_at, mtime FROM documents"
        docs_params: list[Any] = []
        if connector_id:
            docs_sql += " WHERE connector_id = ?"
            docs_params.append(connector_id)
        doc_rows = self._conn.execute(docs_sql, docs_params).fetchall()
        docs_by_id = {row["doc_id"]: dict(row) for row in doc_rows}

        now_ts = datetime.now(timezone.utc).timestamp()
        meta_scored: list[tuple[str, float]] = []
        for doc_id, doc in docs_by_id.items():
            title_tokens = set(_TOKEN_RE.findall(doc["title"].lower()))
            tags = json.loads(doc["tags_json"] or "[]")
            tag_tokens = set(tags)
            body_tokens = set(_TOKEN_RE.findall(doc["content"].lower()))
            overlap = 0.0
            if q_tokens:
                overlap += 2.0 * (len(q_tokens & title_tokens) / len(q_tokens))
                overlap += 1.5 * (len(q_tokens & tag_tokens) / len(q_tokens))
                overlap += 1.0 * (len(q_tokens & body_tokens) / len(q_tokens))
            age_days = max(0.0, (now_ts - float(doc["mtime"])) / 86400.0)
            recency = math.exp(-age_days / 30.0)
            score = overlap + (0.25 * recency)
            if overlap > 0.0 or not q_tokens:
                meta_scored.append((doc_id, score))

        meta_ranked = sorted(meta_scored, key=lambda item: (-item[1], item[0]))
        fused = rrf_fuse([bm25_ranked, meta_ranked])[:limit]

        bm25_pos = {doc_id: idx for idx, (doc_id, _) in enumerate(bm25_ranked, start=1)}
        meta_pos = {doc_id: idx for idx, (doc_id, _) in enumerate(meta_ranked, start=1)}

        hits: list[dict[str, Any]] = []
        for doc_id, rrf_score in fused:
            doc = docs_by_id.get(doc_id)
            if doc is None:
                continue
            hits.append(
                {
                    "doc_id": doc_id,
                    "title": doc["title"],
                    "path": doc["path"],
                    "snippet": _make_snippet(doc["content"]),
                    "tags": json.loads(doc["tags_json"] or "[]"),
                    "updated_at": doc["updated_at"],
                    "score": round(rrf_score, 6),
                    "bm25_rank": bm25_pos.get(doc_id),
                    "metadata_rank": meta_pos.get(doc_id),
                }
            )
        return {"query": query, "count": len(hits), "hits": hits}

    @staticmethod
    def _iter_markdown_files(root: Path) -> Iterable[Path]:
        for path in sorted(root.rglob("*")):
            if path.is_file() and not path.is_symlink() and path.suffix.lower() in _MARKDOWN_EXTS:
                if any(part.startswith(".") for part in path.relative_to(root).parts):
                    continue
                yield path


_ENGINES: dict[str, IncrementalSyncEngine] = {}
_DEFAULT_DB_KEY = ":memory:"


def _get_engine(db_path: str | None = None) -> IncrementalSyncEngine:
    key = str(db_path) if db_path else _DEFAULT_DB_KEY
    engine = _ENGINES.get(key)
    if engine is None:
        engine = IncrementalSyncEngine(key)
        _ENGINES[key] = engine
    return engine


def _handle_sync_folder(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    args = arguments or {}
    folder = str(args.get("folder_path") or "").strip()
    if not folder:
        raise ValueError("folder_path is required")
    engine = _get_engine(args.get("db_path"))
    return engine.sync_markdown_folder(folder, connector_id=args.get("connector_id"))


def _handle_search(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    args = arguments or {}
    query = str(args.get("query") or "")
    top_k = int(args.get("top_k") or 5)
    engine = _get_engine(args.get("db_path"))
    return engine.search(query, top_k=top_k, connector_id=args.get("connector_id"))


def register(ctx: Any) -> None:
    """Register personal sync & hybrid RAG tools and connector slot."""
    cfg = dict(getattr(ctx, "config", {}) or {})
    default_db = cfg.get("db_path")
    engine = _get_engine(default_db)
    ctx.register_tool(
        "sync_personal_folder",
        _handle_sync_folder,
        description="Incrementally sync a local Markdown or Obsidian folder into the SQLite WAL FTS5 knowledge store.",
        parameters={
            "type": "object",
            "properties": {
                "folder_path": {"type": "string", "description": "Path to a local folder of Markdown files."},
                "connector_id": {"type": "string", "description": "Optional connector identifier."},
                "db_path": {"type": "string", "description": "Optional SQLite database path."},
            },
            "required": ["folder_path"],
        },
        read_only=False,
    )
    ctx.register_tool(
        "search_personal_knowledge",
        _handle_search,
        description="Search synced personal notes using FTS5 BM25 + metadata/recency Reciprocal Rank Fusion.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Natural language search query."},
                "top_k": {"type": "integer", "description": "Maximum results to return (default 5)."},
                "connector_id": {"type": "string", "description": "Optional connector filter."},
                "db_path": {"type": "string", "description": "Optional SQLite database path."},
            },
            "required": ["query"],
        },
        read_only=True,
    )
    if hasattr(ctx, "register_slot"):
        ctx.register_slot("connector", engine)


def teardown() -> None:
    """Close all open SQLite sync engines cleanly."""
    for engine in list(_ENGINES.values()):
        engine.close()
    _ENGINES.clear()
