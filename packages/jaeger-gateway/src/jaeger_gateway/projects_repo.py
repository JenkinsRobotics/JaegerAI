"""SQLite WAL repository for first-class JaegerAI Projects and project-session links."""

from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Iterator, Mapping, Sequence
import uuid

VALID_MEMORY_SCOPES: frozenset[str] = frozenset({"shared", "project_only", "off"})
PROJECT_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$")
_MAX_NAME_LEN = 160
_MAX_ROOT_PATH_LEN = 1024
_MAX_INSTRUCTIONS_LEN = 32_000
_MAX_PINNED_FILES = 200
_MAX_PINNED_FILE_LEN = 512

PROJECTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    project_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    root_path TEXT NOT NULL DEFAULT '',
    instructions TEXT NOT NULL DEFAULT '',
    pinned_files_json TEXT NOT NULL DEFAULT '[]',
    memory_scope TEXT NOT NULL DEFAULT 'shared',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS project_sessions (
    project_id TEXT NOT NULL REFERENCES projects(project_id) ON DELETE CASCADE,
    session_id TEXT NOT NULL,
    linked_at REAL NOT NULL,
    PRIMARY KEY (project_id, session_id)
);
CREATE INDEX IF NOT EXISTS idx_project_sessions_session
    ON project_sessions(session_id);
"""


def _normalize_project_id(raw: Any) -> str:
    if raw is None or raw == "":
        return f"proj_{uuid.uuid4().hex[:12]}"
    if not isinstance(raw, str):
        raise ValueError("project_id must be a string")
    pid = raw.strip()
    if not PROJECT_ID_RE.match(pid):
        raise ValueError("project_id must match ^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,95}$")
    return pid


def _normalize_name(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("name must be a non-empty string")
    name = raw.strip()
    if len(name) > _MAX_NAME_LEN:
        raise ValueError(f"name exceeds maximum length of {_MAX_NAME_LEN} characters")
    return name


def _normalize_root_path(raw: Any) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError("root_path must be a string")
    path = raw.strip()
    if len(path) > _MAX_ROOT_PATH_LEN:
        raise ValueError(f"root_path exceeds maximum length of {_MAX_ROOT_PATH_LEN} characters")
    return path


def _normalize_instructions(raw: Any) -> str:
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise ValueError("instructions must be a string")
    if len(raw) > _MAX_INSTRUCTIONS_LEN:
        raise ValueError(f"instructions exceeds maximum length of {_MAX_INSTRUCTIONS_LEN} characters")
    return raw


def _normalize_memory_scope(raw: Any) -> str:
    if raw is None or raw == "":
        return "shared"
    if not isinstance(raw, str):
        raise ValueError("memory_scope must be a string")
    scope = raw.strip().lower()
    if scope not in VALID_MEMORY_SCOPES:
        raise ValueError(f"memory_scope must be one of: {', '.join(sorted(VALID_MEMORY_SCOPES))}")
    return scope


def _normalize_pinned_files(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            raise ValueError("pinned_files_json must be valid JSON array of strings") from exc
    if not isinstance(raw, (list, tuple)):
        raise ValueError("pinned_files must be a list of strings")
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            raise ValueError("pinned_files entries must be strings")
        clean = item.strip()
        if not clean:
            continue
        if len(clean) > _MAX_PINNED_FILE_LEN:
            raise ValueError(f"pinned file path exceeds {_MAX_PINNED_FILE_LEN} characters")
        if clean not in seen:
            seen.add(clean)
            out.append(clean)
        if len(out) >= _MAX_PINNED_FILES:
            break
    return out


def _normalize_session_id(raw: Any) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("session_id must be a non-empty string")
    sid = raw.strip()
    if len(sid) > 256:
        raise ValueError("session_id exceeds maximum length of 256 characters")
    return sid


class ProjectsRepository:
    """Durable SQLite WAL store for JaegerAI Projects and their linked sessions."""

    def __init__(self, store_or_path: Any) -> None:
        if hasattr(store_or_path, "_connect"):
            self._store = store_or_path
            self._db_path = Path(store_or_path.db_path)
        else:
            self._store = None
            self._db_path = Path(store_or_path).expanduser().resolve()
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    @property
    def db_path(self) -> Path:
        return self._db_path

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        if self._store is not None:
            with self._store._connect() as conn:  # noqa: SLF001
                yield conn
            return
        with self._lock:
            conn = sqlite3.connect(str(self._db_path), timeout=15.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.execute("PRAGMA busy_timeout=5000;")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(PROJECTS_SCHEMA)

    def _row_to_project(self, conn: sqlite3.Connection, row: sqlite3.Row) -> dict[str, Any]:
        pid = str(row["project_id"])
        raw_pinned = str(row["pinned_files_json"] or "[]")
        try:
            pinned = json.loads(raw_pinned)
            if not isinstance(pinned, list):
                pinned = []
        except ValueError:
            pinned = []
        sess_rows = conn.execute(
            "SELECT session_id FROM project_sessions WHERE project_id = ? ORDER BY linked_at ASC, session_id ASC",
            (pid,),
        ).fetchall()
        session_ids = [str(r["session_id"]) for r in sess_rows]
        return {
            "project_id": pid,
            "name": str(row["name"]),
            "root_path": str(row["root_path"] or ""),
            "instructions": str(row["instructions"] or ""),
            "pinned_files": pinned,
            "pinned_files_json": json.dumps(pinned),
            "memory_scope": str(row["memory_scope"] or "shared"),
            "session_ids": session_ids,
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
        }

    def list_projects(self, *, limit: int = 200) -> list[dict[str, Any]]:
        cap = max(1, min(int(limit), 500))
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM projects ORDER BY updated_at DESC, project_id ASC LIMIT ?",
                (cap,),
            ).fetchall()
            return [self._row_to_project(conn, row) for row in rows]

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        pid = str(project_id or "").strip()
        if not pid:
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (pid,)).fetchone()
            if row is None:
                return None
            return self._row_to_project(conn, row)

    def create_project(
        self,
        *,
        name: str,
        root_path: str = "",
        instructions: str = "",
        pinned_files: Sequence[str] | str | None = None,
        memory_scope: str = "shared",
        project_id: str | None = None,
        session_ids: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        pid = _normalize_project_id(project_id)
        clean_name = _normalize_name(name)
        clean_root = _normalize_root_path(root_path)
        clean_instr = _normalize_instructions(instructions)
        clean_pinned = _normalize_pinned_files(pinned_files)
        clean_scope = _normalize_memory_scope(memory_scope)
        clean_sids = [_normalize_session_id(s) for s in (session_ids or ())]
        now = time.time()
        with self._connect() as conn:
            existing = conn.execute("SELECT 1 FROM projects WHERE project_id = ?", (pid,)).fetchone()
            if existing is not None:
                raise FileExistsError(f"Project {pid!r} already exists")
            conn.execute(
                """
                INSERT INTO projects (
                    project_id, name, root_path, instructions,
                    pinned_files_json, memory_scope, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (pid, clean_name, clean_root, clean_instr, json.dumps(clean_pinned), clean_scope, now, now),
            )
            for sid in dict.fromkeys(clean_sids):
                conn.execute(
                    "INSERT OR IGNORE INTO project_sessions (project_id, session_id, linked_at) VALUES (?, ?, ?)",
                    (pid, sid, now),
                )
            row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (pid,)).fetchone()
            assert row is not None
            return self._row_to_project(conn, row)

    def update_project(self, project_id: str, patch: Mapping[str, Any]) -> dict[str, Any] | None:
        if not isinstance(patch, Mapping):
            raise ValueError("patch must be an object")
        pid = str(project_id or "").strip()
        if not pid:
            return None
        allowed = {"name", "root_path", "instructions", "pinned_files", "pinned_files_json", "memory_scope"}
        unknown = set(patch.keys()) - allowed
        if unknown:
            raise ValueError(f"Unsupported project fields: {', '.join(sorted(unknown))}")
        updates: dict[str, Any] = {}
        if "name" in patch:
            updates["name"] = _normalize_name(patch["name"])
        if "root_path" in patch:
            updates["root_path"] = _normalize_root_path(patch["root_path"])
        if "instructions" in patch:
            updates["instructions"] = _normalize_instructions(patch["instructions"])
        if "pinned_files" in patch:
            updates["pinned_files_json"] = json.dumps(_normalize_pinned_files(patch["pinned_files"]))
        elif "pinned_files_json" in patch:
            updates["pinned_files_json"] = json.dumps(_normalize_pinned_files(patch["pinned_files_json"]))
        if "memory_scope" in patch:
            updates["memory_scope"] = _normalize_memory_scope(patch["memory_scope"])
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (pid,)).fetchone()
            if row is None:
                return None
            if updates:
                updates["updated_at"] = time.time()
                cols = ", ".join(f"{k} = ?" for k in updates)
                conn.execute(
                    f"UPDATE projects SET {cols} WHERE project_id = ?",
                    [*updates.values(), pid],
                )
                row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (pid,)).fetchone()
                assert row is not None
            return self._row_to_project(conn, row)

    def delete_project(self, project_id: str) -> bool:
        pid = str(project_id or "").strip()
        if not pid:
            return False
        with self._connect() as conn:
            conn.execute("DELETE FROM project_sessions WHERE project_id = ?", (pid,))
            cur = conn.execute("DELETE FROM projects WHERE project_id = ?", (pid,))
            return cur.rowcount > 0

    def link_session(self, project_id: str, session_id: str) -> dict[str, Any] | None:
        pid = str(project_id or "").strip()
        sid = _normalize_session_id(session_id)
        now = time.time()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (pid,)).fetchone()
            if row is None:
                return None
            conn.execute(
                "INSERT OR IGNORE INTO project_sessions (project_id, session_id, linked_at) VALUES (?, ?, ?)",
                (pid, sid, now),
            )
            conn.execute("UPDATE projects SET updated_at = ? WHERE project_id = ?", (now, pid))
            row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (pid,)).fetchone()
            assert row is not None
            return self._row_to_project(conn, row)

    def unlink_session(self, project_id: str, session_id: str) -> dict[str, Any] | None:
        pid = str(project_id or "").strip()
        sid = _normalize_session_id(session_id)
        now = time.time()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (pid,)).fetchone()
            if row is None:
                return None
            conn.execute(
                "DELETE FROM project_sessions WHERE project_id = ? AND session_id = ?",
                (pid, sid),
            )
            conn.execute("UPDATE projects SET updated_at = ? WHERE project_id = ?", (now, pid))
            row = conn.execute("SELECT * FROM projects WHERE project_id = ?", (pid,)).fetchone()
            assert row is not None
            return self._row_to_project(conn, row)

    def projects_for_session(self, session_id: str) -> list[dict[str, Any]]:
        sid = str(session_id or "").strip()
        if not sid:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT p.* FROM projects p
                JOIN project_sessions ps ON ps.project_id = p.project_id
                WHERE ps.session_id = ?
                ORDER BY p.updated_at DESC, p.project_id ASC
                """,
                (sid,),
            ).fetchall()
            return [self._row_to_project(conn, row) for row in rows]
