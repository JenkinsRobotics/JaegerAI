"""Session lifecycle, transcript messages, and FTS5 transcript search repository."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from collections.abc import Mapping
from typing import Any

from .dispatch import current
from .session_visibility import FULL_JOURNAL, SessionVisibility
from .store_db import (
    _FTS_TOKEN_RE,
    AGENT_SESSION_ID,
    TEST_LOG_SESSION_ID,
    StoreDatabase,
)
from .stream import restore_saved_presentation

VALID_LIFECYCLES: frozenset[str] = frozenset({"active", "ended", "retired", "archived"})
_UNSET = object()


def _normalize_lifecycle(status: str, meta: Mapping[str, Any]) -> str:
    raw = str(meta.get("lifecycle") or "").strip().lower()
    if raw in VALID_LIFECYCLES:
        return raw
    if bool(meta.get("archived")) or str(status or "").strip().lower() == "archived":
        return "archived"
    return "active"


def _project_session_row(
    row: Any,
    dispatch_sid: str,
    *,
    message_count: int | None = None,
) -> dict[str, Any]:
    """Project a SQLite session row with lifecycle metadata (reuses JROS + jaeger-chat mapping)."""
    meta = json.loads(row["metadata_json"] or "{}")
    lifecycle = _normalize_lifecycle(row["status"], meta)
    raw_gen = meta.get("generation")
    generation = raw_gen if (type(raw_gen) is int and raw_gen >= 1) else 1
    parent_sid = str(meta.get("parent_session_id") or "").strip() or None
    successor_sid = str(meta.get("successor_session_id") or "").strip() or None
    out: dict[str, Any] = {
        "session_id": row["session_id"],
        "title": row["title"],
        "workspace": row["workspace"],
        "status": row["status"],
        "is_dispatch": row["session_id"] == dispatch_sid,
        "lifecycle": lifecycle,
        "parent_session_id": parent_sid,
        "successor_session_id": successor_sid,
        "generation": generation,
        "metadata": meta,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if message_count is not None:
        out["message_count"] = int(message_count)
    return out


class SessionRepository:
    """SQLite WAL repository for Gateway sessions and transcript messages."""

    def __init__(self, db: StoreDatabase) -> None:
        self._db = db

    def create_session(
        self,
        *,
        title: str = "New Session",
        workspace: str = "",
        metadata: Mapping[str, Any] | None = None,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        sid = session_id or f"sess_{uuid.uuid4().hex[:12]}"
        now = time.time()
        with self._db._lock, self._db.connect() as conn:
            conn.execute(
                """INSERT INTO sessions(session_id, title, workspace, status, metadata_json, created_at, updated_at)
                   VALUES (?, ?, ?, 'idle', ?, ?, ?)""",
                (sid, title, workspace, json.dumps(dict(metadata or {})), now, now),
            )
        return self.get_session(sid) or {}

    def main_chat_session(self) -> dict[str, Any]:
        with self._db._lock, self._db.connect() as conn:
            sid = current(conn)
            now = time.time()
            conn.execute(
                """INSERT OR IGNORE INTO sessions(
                    session_id, title, workspace, status, metadata_json, created_at, updated_at
                ) VALUES (?, 'Jaeger Chat', '', 'idle', '{}', ?, ?)""",
                (sid, now, now),
            )
        session = self.get_session(sid) or {}
        if (session.get("metadata") or {}).get("lifecycle") in ("ended", "retired", "archived"):
            return self.select_startup_session()
        return session

    def test_log_session(self) -> dict[str, Any]:
        """Single dedicated testing & diagnostics log, kept strictly separate from the master chat."""
        with self._db._lock, self._db.connect() as conn:
            now = time.time()
            conn.execute(
                """INSERT OR IGNORE INTO sessions(
                    session_id, title, workspace, status, metadata_json, created_at, updated_at
                ) VALUES (?, 'Jaeger Test & Diagnostics Log', '', 'idle', '{"kind":"test_log"}', ?, ?)""",
                (TEST_LOG_SESSION_ID, now, now),
            )
        return self.get_session(TEST_LOG_SESSION_ID) or {}

    def agent_session(self) -> dict[str, Any]:
        """Dedicated internal Agent-to-Agent session for subagent handoffs, status updates, and completions.

        Kept strictly separate from `sess_jaeger_chat` so the owner's Main Chat stays a clean dispatcher.
        """
        with self._db._lock, self._db.connect() as conn:
            now = time.time()
            conn.execute(
                """INSERT OR IGNORE INTO sessions(
                    session_id, title, workspace, status, metadata_json, created_at, updated_at
                ) VALUES (?, 'Internal Agent-to-Agent Session', '', 'idle', '{"kind":"agent_to_agent","internal":true}', ?, ?)""",
                (AGENT_SESSION_ID, now, now),
            )
        return self.get_session(AGENT_SESSION_ID) or {}

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self._db._lock, self._db.connect() as conn:
            dispatch_sid = current(conn)
            row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if row is None:
            return None
        return _project_session_row(row, dispatch_sid)

    def rename_session(self, session_id: str, title: str) -> dict[str, Any] | None:
        with self._db._lock, self._db.connect() as conn:
            conn.execute(
                "UPDATE sessions SET title = ?, updated_at = ? WHERE session_id = ?",
                (title, time.time(), session_id),
            )
        return self.get_session(session_id)

    def inactive_session_ids(self, ids: list[str]) -> set[str]:
        """Check linked rooms in one query. A legacy room may have no session yet."""
        with self._db._lock, self._db.connect() as conn:
            rows = conn.execute(
                "SELECT session_id, status, metadata_json FROM sessions WHERE session_id IN (SELECT value FROM json_each(?))",
                (json.dumps(ids),),
            )
            return {r["session_id"] for r in rows
                    if _normalize_lifecycle(r["status"], json.loads(r["metadata_json"] or "{}")) != "active"}

    def list_sessions(self, *, limit: int = 50, visibility: SessionVisibility = FULL_JOURNAL) -> list[dict[str, Any]]:
        with self._db._lock, self._db.connect() as conn:
            dispatch_sid = current(conn)
            rows = conn.execute(
                f"SELECT s.* FROM sessions s WHERE {visibility.sql('s')} ORDER BY updated_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
        return [_project_session_row(r, dispatch_sid) for r in rows]

    def list_sessions_with_counts(
        self, *, limit: int = 200, offset: int = 0, search: str = "",
        include_archived: bool = True, include_external: bool = True, visibility: SessionVisibility = FULL_JOURNAL,
    ) -> list[dict[str, Any]]:
        with self._db._lock, self._db.connect() as conn:
            dispatch_sid = current(conn)
            rows = conn.execute(
                f"""SELECT s.session_id, s.title, s.workspace, s.status, s.metadata_json,
                          s.created_at, s.updated_at, COUNT(m.id) AS message_count
                   FROM sessions s
                   LEFT JOIN messages m ON m.session_id = s.session_id
                     AND {visibility.sql('m')}
                   WHERE {visibility.sql('s')}
                     AND (? OR NOT coalesce(json_extract(s.metadata_json, '$.archived'), s.status = 'archived'))
                     AND (? OR json_extract(s.metadata_json, '$.source') IS NOT 'external_channel')
                     AND (? = '' OR instr(lower(s.title), lower(?)) > 0 OR EXISTS (
                        SELECT 1 FROM messages hit WHERE hit.session_id = s.session_id
                        AND {visibility.sql('hit')}
                        AND hit.role IN ('user', 'assistant') AND instr(lower(hit.content), lower(?)) > 0))
                   GROUP BY s.session_id
                   ORDER BY s.updated_at DESC, s.session_id DESC
                   LIMIT ? OFFSET ?""",
                (include_archived, include_external, search, search, search, max(1, min(501, int(limit))), offset),
            ).fetchall()
        return [_project_session_row(r, dispatch_sid, message_count=int(r["message_count"] or 0)) for r in rows]

    def history_page(
        self, session_id: str, *, limit: int, offset: int, order: str,
        before_id: int | None, around_id: int | None, visibility: SessionVisibility = FULL_JOURNAL,
    ) -> dict[str, Any]:
        """Use the same visible rows for offsets, anchors, cursors and export."""
        with self._db._lock, self._db.connect() as conn:
            where = f"session_id = ? AND role != 'tool' AND {visibility.sql('messages')}"
            total = conn.execute(f"SELECT count(*) FROM messages WHERE {where}", (session_id,)).fetchone()[0]
            anchor = before_id if before_id is not None else around_id
            if anchor is not None:
                index = conn.execute(
                    f"SELECT count(*) FROM messages WHERE {where} AND id < ?", (session_id, anchor)
                ).fetchone()[0]
                if around_id is not None:
                    if not conn.execute(
                        f"SELECT 1 FROM messages WHERE {where} AND id = ?", (session_id, anchor)
                    ).fetchone():
                        raise KeyError(anchor)
                    offset = min(max(0, index - limit // 2), max(0, total - limit))
                else:
                    limit = min(limit, index)
                    offset = index - limit
            elif order == "latest":
                end = max(0, total - offset)
                limit = min(limit, end)
                offset = end - limit
            rows = conn.execute(
                f"SELECT * FROM messages WHERE {where} ORDER BY id LIMIT ? OFFSET ?",
                (session_id, limit, offset),
            ).fetchall()
        messages = [dict(row, metadata=json.loads(row["metadata_json"] or "{}")) for row in rows]
        return {
            "session_id": session_id, "messages": messages, "total": total, "offset": offset,
            "has_older": offset > 0, "has_newer": offset + len(messages) < total,
        }

    def delete_session(self, session_id: str) -> bool:
        sid = (session_id or "").strip()
        if not sid:
            return False
        with self._db._lock, self._db.connect() as conn:
            if sid == current(conn):
                return False
            # The external-content FTS index has no session_id. Its messages_fts_ad trigger
            # removes each indexed row in the same transaction as the source message.
            conn.execute("DELETE FROM messages WHERE session_id = ?", (sid,))
            cur = conn.execute("DELETE FROM sessions WHERE session_id = ?", (sid,))
            return cur.rowcount > 0

    def prune_abandoned_sessions(
        self,
        *,
        max_empty_age_s: float = 3600.0,
        max_oneshot_job_age_s: float = 7 * 86400.0,
    ) -> list[str]:
        """Automatically prune abandoned empty drafts and week-old one-shot job logs (never touches primary/real chats)."""
        now = time.time()
        with self._db._lock, self._db.connect() as conn:
            dispatch_sid = current(conn)
        protected = {"sess_jaeger_chat", "sess_jaeger_agents", "sess_jaeger_test", dispatch_sid}
        generic_titles = {"", "new session", "new chat", "new conversation"}
        pruned: list[str] = []
        rows = self.list_sessions_with_counts(limit=500)
        for r in rows:
            sid = str(r["session_id"] or "")
            if sid in protected or sid.startswith(("sess_bot_", "sess_job_series_")):
                continue
            if str(r.get("status") or "") == "running":
                continue
            age = now - float(r.get("updated_at") or now)
            cnt = int(r.get("message_count") or 0)
            title_low = str(r.get("title") or "").strip().lower()
            is_abandoned_empty = cnt == 0 and title_low in generic_titles and age >= max_empty_age_s
            is_old_oneshot_job = sid.startswith("sess_job_job_") and age >= max_oneshot_job_age_s
            if (is_abandoned_empty or is_old_oneshot_job) and self.delete_session(sid):
                pruned.append(sid)
        return pruned

    def set_session_status(self, session_id: str, status: str) -> None:
        with self._db._lock, self._db.connect() as conn:
            conn.execute(
                """UPDATE sessions SET status = CASE
                       WHEN ? = 'idle' AND json_extract(metadata_json, '$.archived') THEN 'archived'
                       ELSE ? END, updated_at = ? WHERE session_id = ?""",
                (status, status, time.time(), session_id),
            )

    @staticmethod
    def _is_transient_sqlite_error(exc: sqlite3.OperationalError) -> bool:
        msg = str(exc).lower()
        return any(tok in msg for tok in ("vtable constructor failed", "database is locked", "database table is locked", "busy"))

    def append_message(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        metadata: Mapping[str, Any] | None = None,
        handoff_target: tuple[float, str] | None = None,
    ) -> int:
        last_exc: sqlite3.OperationalError | None = None
        for attempt in range(3):
            try:
                return self._append_message_once(
                    session_id, role, content, metadata=metadata, handoff_target=handoff_target,
                )
            except sqlite3.OperationalError as exc:
                if not self._is_transient_sqlite_error(exc) or attempt >= 2:
                    raise
                last_exc = exc
                time.sleep(0.025 * (attempt + 1))
        raise last_exc  # pragma: no cover

    def _append_message_once(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        metadata: Mapping[str, Any] | None = None,
        handoff_target: tuple[float, str] | None = None,
    ) -> int:
        now = time.time()
        with self._db._lock, self._db.connect() as conn:
            if handoff_target is not None:
                # Serialize the owner check, receipt lookup and insert across connections.
                delivery_id = (metadata or {}).get("handoff_id")
                if not delivery_id or role != "assistant" or (metadata or {}).get("source") != "subagent_handoff":
                    raise ValueError("Invalid worker handoff.")
                conn.execute("BEGIN IMMEDIATE")
                if not conn.execute(
                    "SELECT 1 FROM sessions WHERE session_id=? AND created_at=? AND workspace=?",
                    (session_id, *handoff_target),
                ).fetchone():
                    raise ValueError("The worker's original conversation or project changed.")
                prior = conn.execute(
                    """SELECT id FROM messages WHERE session_id=? AND role='assistant'
                       AND json_extract(metadata_json, '$.source')='subagent_handoff'
                       AND json_extract(metadata_json, '$.handoff_id')=? LIMIT 1""",
                    (session_id, delivery_id),
                ).fetchone()
                if prior:
                    return int(prior["id"])
            cur = conn.execute(
                "INSERT INTO messages(session_id, role, content, metadata_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (session_id, role, content, json.dumps(dict(metadata or {}), default=str), now),
            )
            conn.execute("UPDATE sessions SET updated_at = ? WHERE session_id = ?", (now, session_id))
            dispatch_sid = current(conn)
            # Auto-title generic focus sessions from the first real user prompt and restore auto-archived chats on resume
            if role == "user" and session_id not in {"sess_jaeger_chat", "sess_jaeger_agents", "sess_jaeger_test", dispatch_sid} and not session_id.startswith(("sess_bot_", "sess_job_")):
                srow = conn.execute("SELECT title, status, metadata_json FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
                if srow is not None:
                    cur_title = str(srow["title"] or "").strip().lower()
                    if cur_title in {"", "new session", "new chat", "new conversation"}:
                        clean_line = " ".join(str(content or "").strip().split())
                        if clean_line.startswith("[In character:") and "]" in clean_line:
                            clean_line = clean_line.split("]", 1)[1].strip()
                        auto_title = clean_line[:52].rstrip(" ,;:-")
                        if auto_title:
                            conn.execute("UPDATE sessions SET title = ? WHERE session_id = ?", (auto_title, session_id))
                    smeta = json.loads(srow["metadata_json"] or "{}")
                    if str(srow["status"] or "") == "archived" and smeta.get("auto_archived") is True:
                        smeta.pop("archived", None)
                        smeta.pop("auto_archived", None)
                        smeta.pop("auto_archive_reason", None)
                        conn.execute(
                            "UPDATE sessions SET status = 'idle', metadata_json = ? WHERE session_id = ?",
                            (json.dumps(smeta), session_id),
                        )
            return int(cur.lastrowid or 0)

    def list_chat_topics(
        self, query: str = "", *, limit: int = 100, include_external: bool = True, visibility: SessionVisibility = FULL_JOURNAL,
    ) -> list[dict[str, Any]]:
        """Index user turns by their transcript position, without generating topics."""
        with self._db._lock, self._db.connect() as conn:
            rows = conn.execute(
                f"""SELECT m.id, m.created_at, substr(m.content, 1, 300) AS excerpt
                   FROM messages m JOIN sessions s ON s.session_id = m.session_id
                   WHERE m.role = 'user' AND (? = '' OR instr(lower(m.content), lower(?)) > 0)
                   AND (? OR json_extract(s.metadata_json, '$.source') IS NOT 'external_channel')
                   AND {visibility.sql('m')}
                   ORDER BY m.id DESC LIMIT ?""",
                (query, query, include_external, limit),
            ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def search_messages(
        self,
        query: str,
        *,
        session_id: str | None = None,
        limit: int = 15,
        include_external: bool = False,
        include_archived: bool = True,
        visibility: SessionVisibility = FULL_JOURNAL,
    ) -> list[dict[str, Any]]:
        """Full-text search (SQLite FTS5) across past session transcripts (including archived chats by default)."""
        from .owner_recall import OWNER_FILTER, SEARCH_SCOPE

        scope = SEARCH_SCOPE.get()
        if scope:
            if scope[0] != session_id:
                return []
            session_id = scope[1] or None
        cleaned = (query or "").strip()
        if not cleaned:
            return []
        cap = max(1, min(int(limit), 50))
        tokens = _FTS_TOKEN_RE.findall(cleaned)
        with self._db._lock, self._db.connect() as conn:
            # Reject explicit out-of-scope targets without disclosing whether they exist.
            # OWNER_FILTER also enforces workspace equality on every returned row.
            if scope and session_id and not conn.execute(
                """SELECT 1 FROM sessions origin JOIN sessions target
                   ON target.workspace = origin.workspace
                   WHERE origin.session_id = ? AND target.session_id = ?""",
                (scope[0], session_id),
            ).fetchone():
                raise PermissionError("Conversation unavailable in this workspace.")
            rows: list[sqlite3.Row] = []
            if self._db._fts_ready and tokens:
                fts_query = " AND ".join(f'"{tok}"' for tok in tokens[:8])
                params: list[Any] = [fts_query]
                filters = ["m.role IN ('user', 'assistant')"]
                if session_id:
                    filters.append("m.session_id = ?")
                    params.append(session_id)
                if not include_external:
                    filters.append("json_extract(s.metadata_json, '$.source') IS NOT 'external_channel'")
                if not include_archived:
                    filters.append("COALESCE(s.status, 'idle') != 'archived'")
                filters.append(visibility.sql("m"))
                if scope:
                    filters.append(OWNER_FILTER)
                    params.append(scope[0])
                where = " AND ".join(filters)
                try:
                    rows = conn.execute(
                        f"""SELECT m.id, m.session_id, s.title AS session_title,
                                   COALESCE(s.status, 'idle') AS session_status, m.role,
                                   snippet(messages_fts, 0, '[', ']', '...', 24) AS excerpt,
                                   substr(m.content, 1, 500) AS content,
                                   m.created_at
                            FROM messages_fts
                            JOIN messages m ON m.id = messages_fts.rowid
                            JOIN sessions s ON s.session_id = m.session_id
                            WHERE messages_fts MATCH ? AND {where}
                            ORDER BY bm25(messages_fts), m.id DESC
                            LIMIT ?""",
                        (*params, cap),
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []
            if not rows:
                params2: list[Any] = [cleaned]
                filters2 = ["m.role IN ('user', 'assistant')", "instr(lower(m.content), lower(?)) > 0"]
                if session_id:
                    filters2.append("m.session_id = ?")
                    params2.append(session_id)
                if not include_external:
                    filters2.append("json_extract(s.metadata_json, '$.source') IS NOT 'external_channel'")
                if not include_archived:
                    filters2.append("COALESCE(s.status, 'idle') != 'archived'")
                filters2.append(visibility.sql("m"))
                if scope:
                    filters2.append(OWNER_FILTER)
                    params2.append(scope[0])
                rows = conn.execute(
                    f"""SELECT m.id, m.session_id, s.title AS session_title,
                               COALESCE(s.status, 'idle') AS session_status, m.role,
                               substr(m.content, 1, 300) AS excerpt,
                               substr(m.content, 1, 500) AS content,
                               m.created_at
                        FROM messages m
                        JOIN sessions s ON s.session_id = m.session_id
                        WHERE {' AND '.join(filters2)}
                        ORDER BY m.id DESC LIMIT ?""",
                    (*params2, cap),
                ).fetchall()
        return [
            {
                "id": int(r["id"]),
                "session_id": r["session_id"],
                "session_title": r["session_title"],
                "session_status": r["session_status"],
                "role": r["role"],
                "excerpt": r["excerpt"],
                "content": r["content"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def list_messages(
        self,
        session_id: str | None,
        *,
        limit: int = 200,
        latest: bool = False,
        before_id: int | None = None,
        after_id: int | None = None,
        include_presentation: bool = False,
        exclude_internal: bool = False,
        visibility: SessionVisibility = FULL_JOURNAL,
    ) -> list[dict[str, Any]]:
        with self._db._lock, self._db.connect() as conn:
            params: list[int | str] = []
            conditions = [visibility.sql("m")]
            if session_id is not None:
                conditions.append("m.session_id = ?")
                params.append(session_id)
            elif exclude_internal:
                # Master chat history preserves user workspace conversations while strictly excluding
                # isolated test/diagnostic logs, internal agent-to-agent sessions, and subagent runners.
                conditions.append("m.session_id != ?")
                params.append(TEST_LOG_SESSION_ID)
                conditions.append("m.session_id != ?")
                params.append(AGENT_SESSION_ID)
                conditions.append("m.session_id NOT LIKE 'sess_job_%'")
                conditions.append("m.session_id NOT LIKE 'sess_subagent_%'")
                conditions.append("m.session_id NOT LIKE 'sess_auto_%'")
                conditions.append("m.session_id NOT LIKE 'sess_agent_%'")
                conditions.append("m.session_id NOT LIKE 'sess_bot_%'")
                conditions.append("COALESCE(json_extract(m.metadata_json, '$.source'), '') NOT IN ('autonomous_briefing', 'agent_to_agent', 'bot_dm')")
            if before_id is not None:
                conditions.append("m.id < ?")
                params.append(before_id)
            if after_id is not None:
                conditions.append("m.id > ?")
                params.append(after_id)
            where = f" WHERE {' AND '.join(conditions)}" if conditions else ""
            reverse = after_id is None and (latest or before_id is not None)
            order = "DESC" if reverse else "ASC"
            rows = conn.execute(
                f"SELECT m.* FROM messages m{where} ORDER BY m.id {order} LIMIT ?",
                (*params, max(1, int(limit))),
            ).fetchall()
            if reverse:
                rows.reverse()
            items = [
                {
                    "id": row["id"],
                    "session_id": row["session_id"],
                    "role": row["role"],
                    "content": row["content"],
                    "metadata": json.loads(row["metadata_json"] or "{}"),
                    "created_at": row["created_at"],
                }
                for row in rows
            ]
            if include_presentation:
                for item in items:
                    metadata = item["metadata"]
                    request_id = metadata.get("request_id")
                    if item["role"] != "assistant" or metadata.get("presentation") is not None or not request_id:
                        continue
                    receipt = conn.execute(
                        "SELECT result_json FROM requests WHERE request_id = ? AND session_id = ? AND status = 'completed'",
                        (request_id, item["session_id"]),
                    ).fetchone()
                    if receipt:
                        parts = restore_saved_presentation(json.loads(receipt["result_json"]), item["content"])
                        if parts:
                            metadata["presentation"] = parts
            return items

    def update_session_lifecycle(
        self,
        session_id: str,
        *,
        lifecycle: str | None = None,
        parent_session_id: Any = _UNSET,
        successor_session_id: Any = _UNSET,
        increment_generation: bool = False,
        clear_context: bool = False,
        reason: str | None = None,
        extra_metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Atomically update lifecycle fields and optionally clear prompt context boundary."""
        if lifecycle is not None and lifecycle not in VALID_LIFECYCLES:
            raise ValueError(f"invalid lifecycle: {lifecycle}")
        now = time.time()
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"session not found: {session_id}")
            meta = json.loads(row["metadata_json"] or "{}")
            cur_lc = _normalize_lifecycle(row["status"], meta)
            next_lc = lifecycle or cur_lc
            raw_gen = meta.get("generation")
            gen = raw_gen if (type(raw_gen) is int and raw_gen >= 1) else 1
            if increment_generation:
                gen += 1
            meta["lifecycle"] = next_lc
            meta["generation"] = gen
            meta["archived"] = next_lc == "archived"
            if parent_session_id is not _UNSET:
                if parent_session_id:
                    meta["parent_session_id"] = str(parent_session_id)
                else:
                    meta.pop("parent_session_id", None)
            if successor_session_id is not _UNSET:
                if successor_session_id:
                    meta["successor_session_id"] = str(successor_session_id)
                else:
                    meta.pop("successor_session_id", None)
            if extra_metadata:
                meta.update(dict(extra_metadata))
            reset_after_id = int(meta.get("context_reset_after_id") or 0)
            if clear_context:
                max_row = conn.execute(
                    "SELECT COALESCE(MAX(id), 0) AS max_id FROM messages WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
                reset_after_id = int(max_row["max_id"] or 0)
                meta["context_reset_after_id"] = reset_after_id
                meta["context_reset_at"] = now
                meta["context_reset_reason"] = str(reason or "reset_context")[:120]
                meta["context_reset_count"] = int(meta.get("context_reset_count") or 0) + 1
                meta["rolling_digest"] = []
                meta.pop("compaction_handoff", None)
                meta.pop("preserved_invariants", None)
                meta.pop("active_task", None)
            next_status = "archived" if next_lc in ("archived", "retired") else "idle"
            conn.execute(
                "UPDATE sessions SET status = ?, metadata_json = ?, updated_at = ? WHERE session_id = ?",
                (next_status, json.dumps(meta, default=str), now, session_id),
            )
            dispatch_sid = current(conn)
            if dispatch_sid == session_id and next_lc in ("ended", "retired", "archived"):
                dispatch_sid = self._select_startup_session(conn)["session_id"]
            updated = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        projected = _project_session_row(updated, dispatch_sid)
        if clear_context:
            projected["context_reset_after_id"] = reset_after_id
        return projected

    def create_successor_session(
        self,
        parent_session_id: str,
        *,
        title: str | None = None,
        workspace: str | None = None,
        agent_id: str | None = None,
        move_dispatch_home: bool = True,
    ) -> dict[str, Any]:
        """Atomically end parent_session_id and create a fresh successor session."""
        now = time.time()
        new_sid = f"sess_{uuid.uuid4().hex[:12]}"
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            parent = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (parent_session_id,),
            ).fetchone()
            if parent is None:
                raise KeyError(f"session not found: {parent_session_id}")
            parent_meta = json.loads(parent["metadata_json"] or "{}")
            parent_gen = parent_meta.get("generation")
            next_parent_gen = (parent_gen if (type(parent_gen) is int and parent_gen >= 1) else 1) + 1
            resolved_agent = str(
                agent_id or parent_meta.get("agent_id") or parent_meta.get("bot_id") or "jaeger"
            ).strip() or "jaeger"
            resolved_title = (title or "").strip() or "New Conversation"
            resolved_ws = parent["workspace"] if workspace is None else workspace
            new_meta: dict[str, Any] = {
                "lifecycle": "active",
                "parent_session_id": parent_session_id,
                "generation": 1,
                "agent_id": resolved_agent,
                "fresh": True,
                "rolling_digest": [],
            }
            if parent_meta.get("bot_id"):
                new_meta["bot_id"] = parent_meta["bot_id"]
            conn.execute(
                """INSERT INTO sessions(session_id, title, workspace, status, metadata_json, created_at, updated_at)
                   VALUES (?, ?, ?, 'idle', ?, ?, ?)""",
                (new_sid, resolved_title, resolved_ws, json.dumps(new_meta), now, now),
            )
            parent_meta["lifecycle"] = "ended"
            parent_meta["successor_session_id"] = new_sid
            parent_meta["generation"] = next_parent_gen
            conn.execute(
                "UPDATE sessions SET status = 'idle', metadata_json = ?, updated_at = ? WHERE session_id = ?",
                (json.dumps(parent_meta, default=str), now, parent_session_id),
            )
            dispatch_sid = current(conn)
            if move_dispatch_home and dispatch_sid == parent_session_id:
                conn.execute(
                    "INSERT OR REPLACE INTO dispatch_home(singleton, session_id) VALUES (1, ?)",
                    (new_sid,),
                )
                dispatch_sid = new_sid
            created_row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (new_sid,)).fetchone()
        projected = _project_session_row(created_row, dispatch_sid)
        projected["agent_id"] = resolved_agent
        projected["parent_generation"] = next_parent_gen
        return projected

    def branch_session(
        self,
        source_session_id: str,
        *,
        message_id: int | None = None,
        title: str | None = None,
    ) -> dict[str, Any]:
        """Branch a session at message_id (or latest) while keeping the source active."""
        now = time.time()
        new_sid = f"sess_{uuid.uuid4().hex[:12]}"
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            src = conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (source_session_id,),
            ).fetchone()
            if src is None:
                raise KeyError(f"session not found: {source_session_id}")
            if message_id is not None:
                rows = conn.execute(
                    "SELECT id, role, content, metadata_json, created_at FROM messages WHERE session_id = ? AND id <= ? ORDER BY id ASC",
                    (source_session_id, int(message_id)),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, role, content, metadata_json, created_at FROM messages WHERE session_id = ? ORDER BY id ASC",
                    (source_session_id,),
                ).fetchall()
            branch_point = int(rows[-1]["id"]) if rows else 0
            src_meta = json.loads(src["metadata_json"] or "{}")
            new_title = (title or "").strip() or f"{src['title']} (Branch)"
            new_meta: dict[str, Any] = {
                "lifecycle": "active",
                "parent_session_id": source_session_id,
                "branch_point_message_id": branch_point,
                "generation": 1,
                "rolling_digest": [],
            }
            if src_meta.get("agent_id"):
                new_meta["agent_id"] = src_meta["agent_id"]
            conn.execute(
                """INSERT INTO sessions(session_id, title, workspace, status, metadata_json, created_at, updated_at)
                   VALUES (?, ?, ?, 'idle', ?, ?, ?)""",
                (new_sid, new_title, src["workspace"], json.dumps(new_meta), now, now),
            )
            for msg in rows:
                conn.execute(
                    "INSERT INTO messages(session_id, role, content, metadata_json, created_at) VALUES (?, ?, ?, ?, ?)",
                    (new_sid, msg["role"], msg["content"], msg["metadata_json"], msg["created_at"]),
                )
            dispatch_sid = current(conn)
            created_row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (new_sid,)).fetchone()
        projected = _project_session_row(created_row, dispatch_sid)
        projected["branch_point_message_id"] = branch_point
        return projected

    def select_startup_session(self, *, visibility: SessionVisibility = FULL_JOURNAL) -> dict[str, Any]:
        """Deterministically pick and persist an active owner session when the home is inactive."""
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            return self._select_startup_session(conn, visibility)

    def _select_startup_session(
        self, conn: sqlite3.Connection, visibility: SessionVisibility = FULL_JOURNAL,
    ) -> dict[str, Any]:
        dispatch_sid = current(conn)
        home = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (dispatch_sid,)).fetchone()
        if home is not None:
            projected = _project_session_row(home, dispatch_sid)
            if projected["lifecycle"] == "active":
                return projected
        rows = conn.execute(
            f"SELECT s.* FROM sessions s WHERE {visibility.sql('s')} ORDER BY s.updated_at DESC, s.session_id DESC"
        ).fetchall()
        chosen = None
        for r in rows:
            proj = _project_session_row(r, dispatch_sid)
            md = proj["metadata"]
            if (
                proj["lifecycle"] == "active"
                and SessionVisibility().permits(proj["session_id"])
                and md.get("kind") in (None, "", "chat")
                and md.get("source") in (None, "local", "mobile")
                and not any(md.get(k) for k in ("private", "hidden", "bot_id", "group_id", "room_id", "internal"))
            ):
                chosen = proj["session_id"]
                break
        if chosen is None:
            chosen = f"sess_{uuid.uuid4().hex[:12]}"
            now = time.time()
            conn.execute(
                """INSERT INTO sessions(session_id, title, workspace, status, metadata_json, created_at, updated_at)
                   VALUES (?, 'Jaeger Chat', '', 'idle', ?, ?, ?)""",
                (chosen, json.dumps({"lifecycle": "active", "generation": 1}), now, now),
            )
        home_meta = json.loads(home["metadata_json"] or "{}") if home is not None else {}
        if home_meta.get("lifecycle") in ("ended", "retired", "archived"):
            conn.execute("INSERT OR REPLACE INTO dispatch_home(singleton, session_id) VALUES (1, ?)", (chosen,))
            dispatch_sid = chosen
        row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (chosen,)).fetchone()
        return _project_session_row(row, dispatch_sid)
