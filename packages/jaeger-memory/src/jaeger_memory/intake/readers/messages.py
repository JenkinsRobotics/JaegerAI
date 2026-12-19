"""Read-only Messages / iMessage reader over ``chat.db``.

Reuses ``jaeger_macos.imessage.decode_attributed_body`` (the typedstream
decoder) and **never** imports the send helper.  The database is copied
together with its WAL sidecars into a private temp dir and only the copy is
opened, read-only — the original ``chat.db`` is never opened, not even
read-only, because a read-only open of a WAL database can create ``-shm``.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path
from typing import Any

from jaeger_macos.imessage import decode_attributed_body

from .base import (
    Batch,
    SourceUnavailable,
    connect_readonly,
    copy_with_wal,
    make_item,
    probe_path,
)

APPLE_EPOCH_OFFSET_S = 978_307_200.0  # 2001-01-01T00:00:00Z
DEFAULT_ROOT = "~/Library/Messages"


def default_messages_root() -> Path:
    return Path(os.environ.get("JAEGER_MESSAGES_ROOT") or DEFAULT_ROOT).expanduser()


def _apple_ns_to_epoch(value: Any) -> float:
    """chat.db stores ``date`` as nanoseconds since the Core Data epoch."""
    try:
        num = int(value)
    except (TypeError, ValueError):  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return 0.0
    if num <= 0:
        return 0.0
    return num / 1_000_000_000 + APPLE_EPOCH_OFFSET_S


class MessagesReader:
    """Read-only reader over the Messages store.  One item per ``message`` row."""

    source = "messages"

    def __init__(self, root: Path | str | None = None, *, db_name: str = "chat.db") -> None:
        self._root = Path(root).expanduser() if root else default_messages_root()
        self._db = self._root / db_name
        self._db_name = db_name

    @property
    def root(self) -> Path:
        return self._root

    @property
    def db_path(self) -> Path:
        return self._db

    def probe(self) -> str:
        if not self._root.exists():
            return "unavailable"
        return probe_path(self._db)

    # ------------------------------------------------------------------ contract
    def init_cursor(self, lane: str) -> dict[str, Any]:
        if not self._db.exists():
            return {"after": 0, "count": 0}
        if lane == "live":
            rowid = self._max_rowid()
            return {"after": rowid, "count": 0}
        return {"after": 0, "count": 0}

    def total_estimate(self) -> int:
        copy, stack = copy_with_wal(self._db)
        try:
            with contextlib.closing(connect_readonly(copy)) as conn:
                row = conn.execute("SELECT COUNT(*) FROM message").fetchone()
                return int(row[0]) if row else 0
        except Exception:  # noqa: BLE001  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
            return 0
        finally:
            stack.close()

    def _max_rowid(self) -> int:
        copy, stack = copy_with_wal(self._db)
        try:
            with contextlib.closing(connect_readonly(copy)) as conn:
                row = conn.execute("SELECT MAX(ROWID) FROM message").fetchone()
                return int(row[0]) if row and row[0] else 0
        except Exception:  # noqa: BLE001  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
            return 0
        finally:
            stack.close()

    def read(self, *, cursor: Any = None, lane: str = "live", limit: int = 200) -> Batch:
        if not self._db.exists():
            return Batch(self.source, status="unavailable", note=f"missing {self._db}")
        cur = dict(cursor) if isinstance(cursor, dict) else (self.init_cursor(lane) if cursor is None else None)
        if cur is None:
            return Batch(self.source, status="error", note="bad messages cursor")
        after = int(cur.get("after") or 0)
        copy, stack = copy_with_wal(self._db)
        try:
            with contextlib.closing(connect_readonly(copy)) as conn:
                has_attachments = _has_table(conn, "attachment") and _has_table(conn, "message_attachment_join")
                rows = conn.execute(
                    """SELECT m.ROWID AS rowid, m.guid AS guid, m.text AS text,
                              m.attributedBody AS attributed_body, m.date AS date,
                              m.is_from_me AS is_from_me, m.subject AS subject,
                              m.handle_id AS handle_id,
                              h.id AS handle, h.service AS handle_service,
                              c.guid AS chat_guid, c.display_name AS chat_name,
                              c.chat_identifier AS chat_identifier
                       FROM message m
                       LEFT JOIN handle h ON h.ROWID = m.handle_id
                       LEFT JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
                       LEFT JOIN chat c ON c.ROWID = cmj.chat_id
                       WHERE m.ROWID > ?
                       ORDER BY m.ROWID
                       LIMIT ?""",
                    (after, int(limit) + 1),
                ).fetchall()
                batch = Batch(self.source, status="ok")
                has_more = len(rows) > int(limit)
                rows = rows[: int(limit)]
                for row in rows:
                    batch.items.append(self._item(row, conn if has_attachments else None))
                if rows:
                    batch.next_cursor = {"after": int(rows[-1]["rowid"]), "count": int(cur.get("count") or 0) + len(rows)}
                    batch.has_more = has_more
                else:
                    batch.next_cursor = cur
                return batch
        except Exception as exc:  # noqa: BLE001 - corrupt/foreign store must not crash intake  # health: allow JH003 -- boundary handler returns structured error without crashing caller
            return Batch(self.source, status="error", note=f"chat.db read failed: {type(exc).__name__}")
        finally:
            stack.close()

    # ------------------------------------------------------------------ item building
    def _item(self, row: Any, conn: Any) -> dict[str, Any]:
        raw_text = row["text"] or ""
        attributed = decode_attributed_body(bytes(row["attributed_body"]) if row["attributed_body"] else None)
        text = (attributed or "").strip() or str(raw_text or "")
        if not text:
            text = "(attachment or empty message)"
        handle = str(row["handle"] or "")
        chat_name = str(row["chat_name"] or "")
        display = chat_name or (handle.split("@")[0] if handle else "")
        from_me = bool(row["is_from_me"])
        people = [
            {"role": "from" if from_me else "to", "handle": "me", "display": "owner"},
            {"role": "to" if from_me else "from", "handle": handle, "display": display},
        ]
        if not handle:
            people = [{"role": "from" if from_me else "to", "handle": "me", "display": "owner"}]
        rowid = int(row["rowid"])
        guid = str(row["guid"] or "")
        chat_guid = str(row["chat_guid"] or "")
        link = f"chatdb://message/{rowid}" + (f"?chat={chat_guid}" if chat_guid else "")
        source_id = f"rowid:{rowid}" if not guid else f"rowid:{rowid}:{guid}"
        item = make_item(
            source=self.source,
            source_id=source_id,
            text=text,
            title=display or "Messages",
            ts=_apple_ns_to_epoch(row["date"]),
            thread_id=chat_guid or chat_identifier(row) or "",
            link=link,
            people=people,
            lane="live",
        )
        if str(row["subject"] or ""):
            item["title"] = f"{item['title']}: {str(row['subject'])[:120]}"
        if conn is not None:
            item["attachments"] = _attachment_meta(conn, rowid)
        return item


def chat_identifier(row: Any) -> str:
    return str(row["chat_identifier"] or "")


def _has_table(conn: Any, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return bool(row)


def _attachment_meta(conn: Any, message_rowid: int) -> list[dict[str, Any]]:
    """Attachment metadata only (name/type/size); no attachment text is extracted in KI-1."""
    try:
        rows = conn.execute(
            """SELECT a.filename AS filename, a.mime_type AS mime_type,
                      a.total_bytes AS total_bytes, a.transfer_state AS transfer_state
               FROM message_attachment_join j
               JOIN attachment a ON a.ROWID = j.attachment_id
               WHERE j.message_id = ?""",
            (message_rowid,),
        ).fetchall()
    except Exception:  # noqa: BLE001 - schema drift: metadata is optional  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return []
    out: list[dict[str, Any]] = []
    for row in rows[:16]:
        name = str(row["filename"] or "")
        out.append(
            {
                "name": name.rsplit("/", 1)[-1][:200],
                "type": str(row["mime_type"] or "")[:80],
                "size": int(row["total_bytes"] or 0),
            }
        )
    return out


__all__ = ["MessagesReader", "default_messages_root"]
