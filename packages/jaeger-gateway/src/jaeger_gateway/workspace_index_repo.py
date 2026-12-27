"""Workspace FTS5 file indexing and retrieval repository."""

from __future__ import annotations

import os
import sqlite3
import time
from typing import Any

from .store_db import _FTS_TOKEN_RE, StoreDatabase

_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".idea", ".vscode", "dist", "build"}


class WorkspaceIndexRepository:
    """Bounded FTS5 workspace directory indexer and searcher."""

    def __init__(self, db: StoreDatabase) -> None:
        self._db = db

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
        root_abs = os.path.abspath(root)
        if not os.path.isdir(root_abs):
            raise FileNotFoundError(f"not a directory: {root_abs}")
        cap_files = max(1, min(int(max_files), 20000))
        cap_bytes = max(1024, int(max_file_bytes))
        now = time.time()
        indexed = 0
        skipped = 0
        seen: set[str] = set()
        # Walk & read files OUTSIDE self._db._lock so indexing never stalls the Gateway event loop.
        with self._db._lock, self._db.connect() as conn:
            existing_meta: dict[str, tuple[int, float]] = {
                row[0]: (int(row[1]), float(row[2]))
                for row in conn.execute(
                    "SELECT path, size, mtime FROM indexed_files WHERE root = ?", (root_abs,)
                ).fetchall()
            }

        pending: list[tuple[str, str, int, float, float, str]] = []
        unchanged = 0
        truncated = False
        for dirpath, dirnames, filenames in os.walk(root_abs):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIRS]
            for name in filenames:
                path = os.path.join(dirpath, name)
                try:
                    st = os.stat(path)
                except OSError:
                    skipped += 1
                    continue
                if not os.path.isfile(path) or st.st_size > cap_bytes:
                    skipped += 1
                    continue
                if indexed + unchanged >= cap_files:
                    truncated = True
                    break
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
                    with self._db._lock, self._db.connect() as conn:
                        conn.executemany(
                            """INSERT OR REPLACE INTO indexed_files
                               (path, root, size, mtime, indexed_at, content)
                               VALUES (?, ?, ?, ?, ?, ?)""",
                            pending,
                        )
                    pending.clear()
            if truncated:
                break

        # A capped walk cannot establish that unvisited paths were deleted.
        stale_paths = [] if truncated else [p for p in existing_meta if p not in seen]
        if pending or stale_paths:
            with self._db._lock, self._db.connect() as conn:
                if pending:
                    conn.executemany(
                        """INSERT OR REPLACE INTO indexed_files
                           (path, root, size, mtime, indexed_at, content)
                           VALUES (?, ?, ?, ?, ?, ?)""",
                        pending,
                    )
                if stale_paths:
                    conn.executemany("DELETE FROM indexed_files WHERE path = ?", [(p,) for p in stale_paths])
        return {"root": root_abs, "indexed": indexed + unchanged, "updated": indexed, "unchanged": unchanged, "skipped": skipped, "truncated": truncated}

    def search_indexed_files(
        self,
        query: str,
        *,
        root: str | None = None,
        limit: int = 10,
    ) -> list[dict[str, Any]]:
        """Full-text search (SQLite FTS5) across indexed workspace files."""
        cleaned = (query or "").strip()
        if not cleaned:
            return []
        cap = max(1, min(int(limit), 50))
        tokens = _FTS_TOKEN_RE.findall(cleaned)
        with self._db._lock, self._db.connect() as conn:
            rows: list[sqlite3.Row] = []
            if getattr(self._db, "_files_fts_ready", False) and tokens:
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
