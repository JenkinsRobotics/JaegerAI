"""Embedded SQLite WAL history log for conversational & UI settings revisions."""

from __future__ import annotations

import contextlib
import json
import logging
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from ..store import MAIN_CHAT_SESSION_ID

logger = logging.getLogger(__name__)


class SettingsHistoryStore:
    """Embedded SQLite WAL history log for conversational & UI settings revisions."""

    def __init__(self, state_dir: Path) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db_path = self._dir / "settings_history.sqlite3"
        self._lock = threading.RLock()
        self._init_db()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self._db_path), timeout=10.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS settings_revisions (
                    revision_id TEXT PRIMARY KEY,
                    created_at REAL NOT NULL,
                    actor TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    changed_keys_json TEXT NOT NULL,
                    before_json TEXT NOT NULL,
                    after_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_settings_revisions_ts ON settings_revisions(created_at DESC)"
            )

    def record(
        self,
        *,
        actor: str,
        reason: str,
        changed_keys: list[str],
        before: Mapping[str, Any],
        after: Mapping[str, Any],
    ) -> dict[str, Any]:
        rev_id = f"cfg_{uuid.uuid4().hex[:10]}"
        ts = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO settings_revisions (
                    revision_id, created_at, actor, reason, changed_keys_json, before_json, after_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rev_id,
                    ts,
                    str(actor or "agent_tool")[:60],
                    str(reason or "")[:240],
                    json.dumps(changed_keys),
                    json.dumps(before, default=str),
                    json.dumps(after, default=str),
                ),
            )
        return {
            "revision_id": rev_id,
            "created_at": ts,
            "actor": actor,
            "reason": reason,
            "changed_keys": changed_keys,
        }

    def list_revisions(self, *, limit: int = 15) -> list[dict[str, Any]]:
        cap = max(1, min(100, int(limit)))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT revision_id, created_at, actor, reason, changed_keys_json
                FROM settings_revisions
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (cap,),
            ).fetchall()
        return [
            {
                "revision_id": r[0],
                "created_at": float(r[1]),
                "actor": r[2],
                "reason": r[3],
                "changed_keys": json.loads(r[4]),
            }
            for r in rows
        ]

    def get_revision(self, revision_id: str | None = None) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            if revision_id:
                row = conn.execute(
                    """
                    SELECT revision_id, created_at, actor, reason, changed_keys_json, before_json, after_json
                    FROM settings_revisions
                    WHERE revision_id = ?
                    """,
                    (str(revision_id).strip(),),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT revision_id, created_at, actor, reason, changed_keys_json, before_json, after_json
                    FROM settings_revisions
                    ORDER BY created_at DESC
                    LIMIT 1
                    """
                ).fetchone()
        if row is None:
            return None
        return {
            "revision_id": row[0],
            "created_at": float(row[1]),
            "actor": row[2],
            "reason": row[3],
            "changed_keys": json.loads(row[4]),
            "before": json.loads(row[5]),
            "after": json.loads(row[6]),
        }


def publish_hub_settings_sync(
    hub: Any,
    *,
    changed_keys: list[str],
    revision_id: str,
    session_id: str = "",
    actor: str = "agent_tool",
) -> None:
    """Fan out `settings.updated` to active subscribed WebSocket sessions on `SessionEventHub`."""
    if hub is None or not hasattr(hub, "publish"):
        return
    active = hub.active_sessions() if hasattr(hub, "active_sessions") else set()
    targets = ({session_id, MAIN_CHAT_SESSION_ID} | set(active)) - {""}
    base_payload = {
        "changed_keys": list(changed_keys),
        "revision_id": revision_id,
        "actor": actor,
        "ts": time.time(),
    }
    for target_sid in targets:
        try:
            hub.publish(target_sid, "settings.updated", {**base_payload, "session_id": target_sid})
        except (RuntimeError, ValueError, TypeError, AttributeError):
            logger.debug("Could not publish settings.updated on hub for %s", target_sid, exc_info=True)


def record_ui_settings_revision(
    state_dir: Path | None,
    *,
    actor: str = "ui_rest",
    reason: str,
    changed_keys: list[str],
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    hub: Any = None,
    session_id: str = "",
) -> dict[str, Any] | None:
    """Record a UI-originated settings mutation into the unified SQLite WAL history log."""
    if state_dir is None or not changed_keys:
        return None
    populated = [
        dom for dom in ("session_model", "routing", "preferences", "extended")
        if dom in before or dom in after
    ]
    try:
        hist = SettingsHistoryStore(state_dir)
        norm_before = {
            "session_id": session_id or MAIN_CHAT_SESSION_ID,
            "_populated_domains": populated,
            "session_model": str(before.get("session_model") or ""),
            "routing": dict(before.get("routing") or {}),
            "preferences": dict(before.get("preferences") or {}),
            "extended": dict(before.get("extended") or {}),
        }
        norm_after = {
            "session_id": session_id or MAIN_CHAT_SESSION_ID,
            "_populated_domains": populated,
            "session_model": str(after.get("session_model") or ""),
            "routing": dict(after.get("routing") or {}),
            "preferences": dict(after.get("preferences") or {}),
            "extended": dict(after.get("extended") or {}),
        }
        rev = hist.record(
            actor=actor,
            reason=reason,
            changed_keys=sorted(set(changed_keys)),
            before=norm_before,
            after=norm_after,
        )
        publish_hub_settings_sync(
            hub,
            changed_keys=rev["changed_keys"],
            revision_id=rev["revision_id"],
            session_id=session_id or MAIN_CHAT_SESSION_ID,
            actor=actor,
        )
        return rev
    except (OSError, sqlite3.Error, ValueError):
        logger.debug("Could not record UI settings revision", exc_info=True)
        return None


__all__ = [
    "SettingsHistoryStore",
    "publish_hub_settings_sync",
    "record_ui_settings_revision",
]
