"""External channel thread ingestion and agent-to-agent messaging bus repository."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from typing import Any

from jaeger_authority import redact_object, redact_text

from .store_db import (
    _CHANNEL_BODY_MAX,
    _CHANNEL_ID_MAX,
    _EXTERNAL_ID_MAX,
    _SENDER_MAX,
    RequestConflictError,
    StoreDatabase,
)
import logging
logger = logging.getLogger(__name__)


class ChannelAgentRepository:
    """SQLite WAL repository for external channel threads and peer-agent messaging."""

    def __init__(self, db: StoreDatabase) -> None:
        self._db = db

    @staticmethod
    def bounded_channel_string(value: Any, field: str, max_len: int) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must be a non-empty string")
        if len(value) > max_len:
            raise ValueError(f"{field} exceeds maximum length of {max_len} characters")
        return value

    def external_channel_destination(self, session_id: str) -> tuple[str, str] | None:
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute(
                "SELECT channel, external_thread_id FROM external_channel_threads WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return (row["channel"], row["external_thread_id"]) if row is not None else None

    def ingest_channel_message(
        self,
        channel: str,
        external_thread_id: str,
        external_message_id: str,
        sender: str,
        body: str,
        *,
        auto_reply_requested: bool = False,
    ) -> dict[str, Any]:
        """Attribute one inbound external-channel message to a dedicated Gateway session."""
        channel = self.bounded_channel_string(channel, "channel", _CHANNEL_ID_MAX)
        external_thread_id = self.bounded_channel_string(
            external_thread_id, "external_thread_id", _EXTERNAL_ID_MAX
        )
        external_message_id = self.bounded_channel_string(
            external_message_id, "external_message_id", _EXTERNAL_ID_MAX
        )
        sender = self.bounded_channel_string(sender, "sender", _SENDER_MAX)
        if not isinstance(body, str) or not body.strip():
            raise ValueError("body must be a non-empty string")
        if len(body) > _CHANNEL_BODY_MAX:
            raise ValueError(f"body exceeds maximum length of {_CHANNEL_BODY_MAX} characters")

        digest = hashlib.sha256(
            json.dumps(
                {
                    "channel": channel,
                    "external_thread_id": external_thread_id,
                    "external_message_id": external_message_id,
                    "sender": sender,
                    "body": body,
                },
                sort_keys=True,
                ensure_ascii=False,
            ).encode("utf-8")
        ).hexdigest()

        now = time.time()
        with self._db._lock, self._db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute(
                    """SELECT receipt.session_id, receipt.message_row_id, receipt.sender, receipt.content_digest,
                              json_extract(message.metadata_json, '$.auto_reply_requested') AS auto_reply_requested
                       FROM external_channel_messages AS receipt LEFT JOIN messages AS message ON message.id = receipt.message_row_id
                       WHERE receipt.channel = ? AND receipt.external_thread_id = ? AND receipt.external_message_id = ?""",
                    (channel, external_thread_id, external_message_id),
                ).fetchone()
                if existing is not None:
                    if (
                        existing["content_digest"] != digest
                        or existing["sender"] != redact_text(sender)[:_SENDER_MAX]
                    ):
                        conn.rollback()
                        raise RequestConflictError(
                            f"external message {external_message_id!r} on channel {channel!r} "
                            f"thread {external_thread_id!r} already ingested with a different payload"
                        )
                    conn.rollback()
                    return {
                        "session_id": existing["session_id"],
                        "message_id": external_message_id,
                        "message_row_id": int(existing["message_row_id"]),
                        "replayed": True,
                        **({"auto_reply_requested": bool(existing["auto_reply_requested"])} if auto_reply_requested else {}),
                    }

                thread = conn.execute(
                    """SELECT session_id FROM external_channel_threads
                       WHERE channel = ? AND external_thread_id = ?""",
                    (channel, external_thread_id),
                ).fetchone()
                if thread is not None:
                    session_id = thread["session_id"]
                else:
                    session_id = f"sess_{uuid.uuid4().hex[:12]}"
                    conn.execute(
                        """INSERT INTO sessions(session_id, title, workspace, status, metadata_json, created_at, updated_at)
                           VALUES (?, ?, '', 'idle', ?, ?, ?)""",
                        (
                            session_id,
                            f"External {channel} thread",
                            json.dumps(
                                redact_object(
                                    {
                                        "source": "external_channel",
                                        "channel": channel,
                                        "external_thread_id": external_thread_id,
                                        "trust": "untrusted",
                                    }
                                ),
                                default=str,
                            ),
                            now,
                            now,
                        ),
                    )
                    conn.execute(
                        """INSERT INTO external_channel_threads(channel, external_thread_id, session_id, created_at)
                           VALUES (?, ?, ?, ?)""",
                        (channel, external_thread_id, session_id, now),
                    )

                provenance = redact_object(
                    {
                        "source": "external_channel",
                        "channel": channel,
                        "external_thread_id": external_thread_id,
                        "external_message_id": external_message_id,
                        "sender": sender,
                        "untrusted": True,
                        "trust": "untrusted",
                        **({"auto_reply_requested": True} if auto_reply_requested else {}),
                    }
                )
                cur = conn.execute(
                    "INSERT INTO messages(session_id, role, content, metadata_json, created_at) VALUES (?, 'external', ?, ?, ?)",
                    (
                        session_id,
                        redact_text(body)[:_CHANNEL_BODY_MAX],
                        json.dumps(provenance, default=str),
                        now,
                    ),
                )
                message_row_id = int(cur.lastrowid or 0)
                conn.execute(
                    """INSERT INTO external_channel_messages(
                           channel, external_thread_id, external_message_id, session_id,
                           message_row_id, sender, content_digest, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        channel,
                        external_thread_id,
                        external_message_id,
                        session_id,
                        message_row_id,
                        redact_text(sender)[:_SENDER_MAX],
                        digest,
                        now,
                    ),
                )
                conn.execute("UPDATE sessions SET updated_at = ? WHERE session_id = ?", (now, session_id))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return {
            "session_id": session_id,
            "message_id": external_message_id,
            "message_row_id": message_row_id,
            "replayed": False,
        }

    def send_agent_message(
        self,
        *,
        from_agent: str,
        to_agent: str,
        body: str,
        kind: str = "notice",
        subject: str = "",
        metadata: dict[str, Any] | None = None,
        reply_to: str | None = None,
    ) -> dict[str, Any]:
        """Persist a direct peer-agent message (never touches the owner's master chat log)."""
        clean_from = (from_agent or "peer").strip().lstrip("@")[:64] or "peer"
        clean_to = (to_agent or "jaeger").strip().lstrip("@")[:64] or "jaeger"
        clean_kind = (kind or "notice").strip()[:32]
        clean_subject = (subject or "").strip()[:160]
        clean_body = (body or "").strip()
        if not clean_body:
            raise ValueError("Agent message body is required.")
        msg_id = f"amsg_{uuid.uuid4().hex[:12]}"
        now = time.time()
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        with self._db._lock, self._db.connect() as conn:
            conn.execute(
                """
                INSERT INTO agent_messages(
                    message_id, from_agent, to_agent, kind, subject, body,
                    metadata_json, status, reply_to, reply_body, acked_by, created_at, acked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'unread', ?, '', '', ?, NULL)
                """,
                (msg_id, clean_from, clean_to, clean_kind, clean_subject, clean_body, meta_json, reply_to, now),
            )
        return {
            "message_id": msg_id,
            "from_agent": clean_from,
            "to_agent": clean_to,
            "kind": clean_kind,
            "subject": clean_subject,
            "body": clean_body,
            "metadata": metadata or {},
            "status": "unread",
            "reply_to": reply_to,
            "reply_body": "",
            "acked_by": "",
            "created_at": now,
            "acked_at": None,
        }

    def list_agent_messages(
        self,
        *,
        to_agent: str | None = None,
        from_agent: str | None = None,
        status: str | None = None,
        kind: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if to_agent:
            clean_target = to_agent.strip().lstrip("@")
            if clean_target.lower() in ("jaeger", "ares", "chief", "primary"):
                clauses.append("(LOWER(to_agent) IN ('jaeger', 'ares', 'chief', 'primary', 'all'))")
            else:
                clauses.append("(to_agent = ? OR to_agent = 'all')")
                params.append(clean_target)
        if from_agent:
            clauses.append("from_agent = ?")
            params.append(from_agent.strip().lstrip("@"))
        if status:
            clauses.append("status = ?")
            params.append(status.strip())
        if kind:
            clauses.append("kind = ?")
            params.append(kind.strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        lim = max(1, min(int(limit), 200))
        with self._db._lock, self._db.connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM agent_messages {where} ORDER BY created_at DESC LIMIT ?",
                (*params, lim),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            try:
                item["metadata"] = json.loads(item.pop("metadata_json", "{}") or "{}")
            except Exception:  # noqa: BLE001
                logger.debug("Handled exception", exc_info=True)
                item["metadata"] = {}
            out.append(item)
        return out

    def count_unread_agent_messages(self, to_agent: str = "jaeger") -> int:
        clean_target = (to_agent or "jaeger").strip().lstrip("@")
        with self._db._lock, self._db.connect() as conn:
            if clean_target.lower() in ("jaeger", "ares", "chief", "primary"):
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM agent_messages WHERE LOWER(to_agent) IN ('jaeger', 'ares', 'chief', 'primary', 'all') AND status = 'unread'"
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM agent_messages WHERE (to_agent = ? OR to_agent = 'all') AND status = 'unread'",
                    (clean_target,),
                ).fetchone()
        return int(row["n"]) if row else 0

    def office_message_presence(self, roster_ids: set[str], now: float) -> dict[str, Any]:
        """Read inbox counts and corroborated handoffs without exposing message bodies."""
        if not roster_ids:
            return {"unread": {}, "handoffs": []}
        with self._db._lock, self._db.connect() as conn:
            unread = conn.execute(
                "SELECT to_agent, COUNT(*) AS count FROM agent_messages WHERE status = 'unread' GROUP BY to_agent"
            ).fetchall()
            rows = conn.execute(
                """SELECT m.message_id, m.from_agent, m.to_agent, m.created_at AS at
                   FROM agent_messages m JOIN agent_messages origin ON origin.message_id = m.reply_to
                   WHERE m.created_at >= ? AND origin.from_agent = m.to_agent AND origin.to_agent = m.from_agent
                   UNION ALL
                   SELECT message_id, from_agent, to_agent, acked_at AS at FROM agent_messages
                   WHERE acked_at >= ? AND acked_by = to_agent AND reply_body <> ''
                   ORDER BY at DESC LIMIT 40""",
                (now - 40, now - 40),
            ).fetchall()
        seen = set()
        handoffs = []
        for row in rows:
            pair = tuple(sorted((row["from_agent"], row["to_agent"])))
            if pair[0] == pair[1] or pair in seen or not roster_ids.issuperset(pair):
                continue
            seen.add(pair)
            handoffs.append({"id": row["message_id"], "participants": list(pair), "expiresAt": row["at"] + 40})
        return {"unread": {row["to_agent"]: row["count"] for row in unread if row["to_agent"] in roster_ids}, "handoffs": handoffs}

    def ack_agent_message(
        self,
        message_id: str,
        *,
        acked_by: str = "jaeger",
        reply_body: str = "",
    ) -> dict[str, Any] | None:
        now = time.time()
        with self._db._lock, self._db.connect() as conn:
            row = conn.execute(
                "SELECT * FROM agent_messages WHERE message_id = ?",
                (message_id,),
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                """
                UPDATE agent_messages
                   SET status = 'acked', acked_by = ?, reply_body = ?, acked_at = ?
                 WHERE message_id = ?
                """,
                ((acked_by or "jaeger").strip()[:64], (reply_body or "").strip(), now, message_id),
            )
            updated = dict(row) | {
                "status": "acked",
                "acked_by": (acked_by or "jaeger").strip()[:64],
                "reply_body": (reply_body or "").strip(),
                "acked_at": now,
            }
            try:
                updated["metadata"] = json.loads(updated.pop("metadata_json", "{}") or "{}")
            except Exception:  # noqa: BLE001
                logger.debug("Handled exception", exc_info=True)
                updated["metadata"] = {}
            return updated
