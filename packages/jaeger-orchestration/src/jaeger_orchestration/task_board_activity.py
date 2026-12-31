"""Comments, attachments, audit events, and owner notifications mixin for TaskBoard."""

from __future__ import annotations

import json
import logging
import sqlite3
import time
import uuid
from typing import Any, Mapping, Sequence

from .task_board_models import (
    BOARD_COMMENT_KINDS,
    BOARD_NOTIFY_STATES,
    BoardError,
    TaskBoardItem,
    _row_to_item,
)

logger = logging.getLogger(__name__)


class TaskBoardActivityMixin:
    """Mixin providing item comments, attachments, activity events, and notifications."""

    def _require_item_unlocked(self, conn: sqlite3.Connection, item_id: str) -> TaskBoardItem:
        row = conn.execute("SELECT * FROM board_items WHERE item_id = ?", (item_id,)).fetchone()
        if row is None:
            raise BoardError("board_not_found", f"Unknown board item: {item_id}", status=404)
        return _row_to_item(row)

    def _record_event_locked(
        self,
        conn: sqlite3.Connection,
        *,
        item_id: str,
        event_type: str,
        actor: str = "owner",
        summary: str = "",
        payload: Mapping[str, Any] | None = None,
        now: float | None = None,
        notify_title: str = "",
        notify_body: str = "",
        notify_recipient: str = "owner",
    ) -> dict[str, Any]:
        ts = float(now if now is not None else time.time())
        event_id = f"evt_{uuid.uuid4().hex[:10]}"
        clean_actor = str(actor or "owner").strip()[:80] or "owner"
        clean_type = str(event_type or "updated").strip()[:60] or "updated"
        clean_summary = str(summary or "").strip()[:300]
        clean_payload = dict(payload or {})
        conn.execute(
            """INSERT INTO board_events(event_id, item_id, event_type, actor, summary, payload_json, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (event_id, item_id, clean_type, clean_actor, clean_summary, json.dumps(clean_payload), ts),
        )
        if notify_title:
            notif_id = f"ntf_{uuid.uuid4().hex[:10]}"
            recip = str(notify_recipient or "owner").strip()[:80] or "owner"
            conn.execute(
                """INSERT INTO board_notifications(
                       notification_id, item_id, event_id, recipient, event_type, title, body, read_at, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)""",
                (
                    notif_id,
                    item_id,
                    event_id,
                    recip,
                    clean_type,
                    str(notify_title).strip()[:200],
                    str(notify_body or "").strip()[:500],
                    ts,
                ),
            )
        return {
            "event_id": event_id,
            "item_id": item_id,
            "event_type": clean_type,
            "actor": clean_actor,
            "summary": clean_summary,
            "payload": clean_payload,
            "created_at": ts,
        }

    def add_comment(
        self,
        item_id: str,
        body: str,
        *,
        author: str = "owner",
        kind: str = "comment",
    ) -> dict[str, Any]:
        clean_body = str(body or "").strip()
        if not clean_body:
            raise BoardError("board_bad_input", "Comment body is required.", status=400)
        clean_kind = str(kind or "comment").strip().lower()
        if clean_kind not in BOARD_COMMENT_KINDS:
            raise BoardError(
                "board_bad_input",
                f"Invalid comment kind {clean_kind!r}; expected one of {sorted(BOARD_COMMENT_KINDS)}.",
                status=400,
            )
        clean_author = str(author or "owner").strip()[:80] or "owner"
        now = time.time()
        comment_id = f"cmt_{uuid.uuid4().hex[:10]}"
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            item = self._require_item_unlocked(conn, item_id)
            conn.execute(
                """INSERT INTO board_comments(comment_id, item_id, author, body, kind, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (comment_id, item_id, clean_author, clean_body[:4000], clean_kind, now),
            )
            conn.execute("UPDATE board_items SET updated_at = ? WHERE item_id = ?", (now, item_id))
            notify_title = ""
            notify_body = ""
            if clean_author != "owner" or clean_kind == "review":
                notify_title = f"New {clean_kind} on {item.title}"[:200]
                notify_body = f"{clean_author}: {clean_body}"[:400]
            self._record_event_locked(
                conn,
                item_id=item_id,
                event_type="comment_added",
                actor=clean_author,
                summary=f"{clean_author} added {clean_kind}"[:240],
                payload={"comment_id": comment_id, "kind": clean_kind, "excerpt": clean_body[:200]},
                now=now,
                notify_title=notify_title,
                notify_body=notify_body,
            )
        self._emit_change()
        return {
            "comment_id": comment_id,
            "item_id": item_id,
            "author": clean_author,
            "body": clean_body[:4000],
            "kind": clean_kind,
            "created_at": now,
        }

    def list_comments(self, item_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 500))
        with self._lock, self._connect() as conn:
            self._require_item_unlocked(conn, item_id)
            rows = conn.execute(
                """SELECT comment_id, item_id, author, body, kind, created_at
                   FROM board_comments
                   WHERE item_id = ?
                   ORDER BY created_at ASC
                   LIMIT ?""",
                (item_id, lim),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_attachment(
        self,
        item_id: str,
        *,
        name: str,
        url: str = "",
        path: str = "",
        mime_type: str = "application/octet-stream",
        size_bytes: int = 0,
        note: str = "",
        added_by: str = "owner",
    ) -> dict[str, Any]:
        clean_name = str(name or "").strip()[:200]
        clean_url = str(url or "").strip()[:1000]
        clean_path = str(path or "").strip()[:1000]
        if not clean_name:
            raise BoardError("board_bad_input", "Attachment name is required.", status=400)
        if not clean_url and not clean_path:
            raise BoardError("board_bad_input", "Attachment requires a url or path.", status=400)
        if clean_url and not (clean_url.startswith("https://") or clean_url.startswith("http://")):
            raise BoardError("board_bad_input", "Attachment url must use http:// or https://.", status=400)
        if any(ord(ch) < 32 for ch in clean_path):
            raise BoardError("board_bad_input", "Attachment path contains invalid control characters.", status=400)
        clean_mime = str(mime_type or "application/octet-stream").strip()[:120] or "application/octet-stream"
        clean_note = str(note or "").strip()[:500]
        clean_actor = str(added_by or "owner").strip()[:80] or "owner"
        try:
            clean_size = max(0, int(size_bytes or 0))
        except (TypeError, ValueError) as exc:
            raise BoardError("board_bad_input", "Attachment size_bytes must be an integer.", status=400) from exc
        now = time.time()
        attachment_id = f"att_{uuid.uuid4().hex[:10]}"
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_item_unlocked(conn, item_id)
            conn.execute(
                """INSERT INTO board_attachments(
                       attachment_id, item_id, name, mime_type, url, path, size_bytes, note, added_by, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (attachment_id, item_id, clean_name, clean_mime, clean_url, clean_path, clean_size, clean_note, clean_actor, now),
            )
            conn.execute("UPDATE board_items SET updated_at = ? WHERE item_id = ?", (now, item_id))
            self._record_event_locked(
                conn,
                item_id=item_id,
                event_type="attachment_added",
                actor=clean_actor,
                summary=f"Attached {clean_name}"[:240],
                payload={"attachment_id": attachment_id, "name": clean_name, "mime_type": clean_mime},
                now=now,
            )
        self._emit_change()
        return {
            "attachment_id": attachment_id,
            "item_id": item_id,
            "name": clean_name,
            "mime_type": clean_mime,
            "url": clean_url,
            "path": clean_path,
            "size_bytes": clean_size,
            "note": clean_note,
            "added_by": clean_actor,
            "created_at": now,
        }

    def list_attachments(self, item_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 500))
        with self._lock, self._connect() as conn:
            self._require_item_unlocked(conn, item_id)
            rows = conn.execute(
                """SELECT attachment_id, item_id, name, mime_type, url, path, size_bytes, note, added_by, created_at
                   FROM board_attachments
                   WHERE item_id = ?
                   ORDER BY created_at ASC
                   LIMIT ?""",
                (item_id, lim),
            ).fetchall()
        return [dict(r) for r in rows]

    def delete_attachment(self, item_id: str, attachment_id: str, *, actor: str = "owner") -> dict[str, Any]:
        clean_actor = str(actor or "owner").strip()[:80] or "owner"
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._require_item_unlocked(conn, item_id)
            row = conn.execute(
                "SELECT attachment_id, name FROM board_attachments WHERE item_id = ? AND attachment_id = ?",
                (item_id, attachment_id),
            ).fetchone()
            if row is None:
                raise BoardError("board_not_found", f"Unknown attachment: {attachment_id}", status=404)
            conn.execute(
                "DELETE FROM board_attachments WHERE item_id = ? AND attachment_id = ?",
                (item_id, attachment_id),
            )
            conn.execute("UPDATE board_items SET updated_at = ? WHERE item_id = ?", (now, item_id))
            self._record_event_locked(
                conn,
                item_id=item_id,
                event_type="attachment_deleted",
                actor=clean_actor,
                summary=f"Removed attachment {row['name']}"[:240],
                payload={"attachment_id": attachment_id, "name": row["name"]},
                now=now,
            )
        self._emit_change()
        return {"attachment_id": attachment_id, "item_id": item_id, "deleted": True}

    def list_events(
        self,
        *,
        item_id: str | None = None,
        event_type: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 500))
        clauses: list[str] = []
        params: list[Any] = []
        with self._lock, self._connect() as conn:
            if item_id:
                self._require_item_unlocked(conn, item_id)
                clauses.append("item_id = ?")
                params.append(item_id)
            if event_type:
                clauses.append("event_type = ?")
                params.append(str(event_type).strip())
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = conn.execute(
                f"""SELECT event_id, item_id, event_type, actor, summary, payload_json, created_at
                    FROM board_events
                    {where}
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT ?""",
                (*params, lim),
            ).fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                payload = json.loads(r["payload_json"] or "{}")
            except (json.JSONDecodeError, TypeError, ValueError) as exc:
                logger.debug("task board payload_json unreadable; using empty payload: %s", exc)
                payload = {}
            out.append(
                {
                    "event_id": r["event_id"],
                    "item_id": r["item_id"],
                    "event_type": r["event_type"],
                    "actor": r["actor"],
                    "summary": r["summary"],
                    "payload": payload if isinstance(payload, dict) else {},
                    "created_at": r["created_at"],
                }
            )
        return out

    def list_notifications(
        self,
        *,
        recipient: str | None = None,
        unread_only: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 500))
        clauses: list[str] = []
        params: list[Any] = []
        if recipient:
            clauses.append("recipient = ?")
            params.append(str(recipient).strip())
        if unread_only:
            clauses.append("read_at IS NULL")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"""SELECT notification_id, item_id, event_id, recipient, event_type, title, body, read_at, created_at
                    FROM board_notifications
                    {where}
                    ORDER BY created_at DESC, rowid DESC
                    LIMIT ?""",
                (*params, lim),
            ).fetchall()
        return [
            {
                "notification_id": r["notification_id"],
                "item_id": r["item_id"],
                "event_id": r["event_id"],
                "recipient": r["recipient"],
                "event_type": r["event_type"],
                "title": r["title"],
                "body": r["body"],
                "read": r["read_at"] is not None,
                "read_at": r["read_at"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def ack_notification(self, notification_id: str) -> dict[str, Any]:
        nid = str(notification_id or "").strip()
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM board_notifications WHERE notification_id = ?",
                (nid,),
            ).fetchone()
            if row is None:
                raise BoardError("board_not_found", f"Unknown notification: {nid}", status=404)
            read_at = row["read_at"] if row["read_at"] is not None else now
            if row["read_at"] is None:
                conn.execute(
                    "UPDATE board_notifications SET read_at = ? WHERE notification_id = ?",
                    (read_at, nid),
                )
        return {
            "notification_id": row["notification_id"],
            "item_id": row["item_id"],
            "event_id": row["event_id"],
            "recipient": row["recipient"],
            "event_type": row["event_type"],
            "title": row["title"],
            "body": row["body"],
            "read": True,
            "read_at": read_at,
            "created_at": row["created_at"],
        }

    def ack_all_notifications(self, *, recipient: str | None = None) -> int:
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if recipient:
                cur = conn.execute(
                    "UPDATE board_notifications SET read_at = ? WHERE read_at IS NULL AND recipient = ?",
                    (now, str(recipient).strip()),
                )
            else:
                cur = conn.execute(
                    "UPDATE board_notifications SET read_at = ? WHERE read_at IS NULL",
                    (now,),
                )
            return int(cur.rowcount or 0)



    def record_finding(self, item_id: str, finding: str, *, actor: str = "jaeger") -> TaskBoardItem:
        """Append a durable finding to a TaskBoardItem."""
        clean = str(finding or "").strip()[:2000]
        if not clean:
            raise BoardError("board_bad_input", "Finding text is required.", status=400)
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            item = self._require_item_unlocked(conn, item_id)
            findings = list(item.findings)
            findings.append(clean)
            conn.execute(
                "UPDATE board_items SET findings_json = ?, updated_at = ? WHERE item_id = ?",
                (json.dumps(findings[-50:]), now, item_id),
            )
            self._record_event_locked(
                conn,
                item_id=item_id,
                event_type="finding_recorded",
                actor=str(actor or "jaeger")[:80],
                summary=clean[:200],
                payload={"finding": clean},
                now=now,
            )
            updated = self._require_item_unlocked(conn, item_id)
        self._emit_change()
        return updated

    def set_waiting_on(self, item_id: str, waiting_on: str, *, actor: str = "jaeger") -> TaskBoardItem:
        """Record an external party being waited on; keeps the task queued while waiting."""
        clean = str(waiting_on or "").strip()[:300]
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            item = self._require_item_unlocked(conn, item_id)
            next_state = "waiting" if clean and item.state not in ("done", "failed", "cancelled") else item.state
            conn.execute(
                "UPDATE board_items SET waiting_on = ?, state = ?, holder = '', holder_since = 0.0, updated_at = ? WHERE item_id = ?",
                (clean, next_state, now, item_id),
            )
            self._record_event_locked(
                conn,
                item_id=item_id,
                event_type="waiting_on_updated",
                actor=str(actor or "jaeger")[:80],
                summary=f"Waiting on: {clean}" if clean else "Cleared waiting_on",
                payload={"waiting_on": clean, "state": next_state},
                now=now,
            )
            updated = self._require_item_unlocked(conn, item_id)
        self._emit_change()
        return updated

    def auto_close_on_delivery(
        self,
        item_id: str,
        *,
        result: str,
        evidence: Mapping[str, Any],
        actor: str = "jaeger",
    ) -> TaskBoardItem:
        """Automatically close a task to done when verified delivery evidence is recorded."""
        from .assignment_states import has_completion_evidence

        clean_result = str(result or "").strip()
        if not clean_result or not has_completion_evidence(evidence, clean_result):
            raise BoardError(
                "board_evidence_required",
                "Auto-close on delivery requires non-empty result and concrete evidence.",
                status=400,
            )
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            item = self._require_item_unlocked(conn, item_id)
            self._require_dependencies(conn, item)
            conn.execute(
                """UPDATE board_items
                   SET state = 'done', waiting_on = '', holder = '', holder_since = 0.0,
                       result = ?, verification_json = ?, updated_at = ?
                   WHERE item_id = ?""",
                (clean_result[:4000], json.dumps(dict(evidence)), now, item_id),
            )
            self._record_event_locked(
                conn,
                item_id=item_id,
                event_type="delivered_auto_closed",
                actor=str(actor or "jaeger")[:80],
                summary=clean_result[:200],
                payload={"evidence": dict(evidence)},
                now=now,
            )
            updated = self._require_item_unlocked(conn, item_id)
        self._emit_change()
        return updated
