"""Synthetic source fixtures for knowledge-intake tests.

Everything here is fabricated in the test's ``tmp_path``: fake ``.emlx`` mail files, a fake
``chat.db``-shaped SQLite database (optionally live in WAL mode), fake notes and fake
calendar files. No fixture touches real Mail, Messages, Notes, Calendar or AI chat history,
and no fixture contains a real credential — the only secrets are deliberately planted
fakes used to prove masking.
"""

from __future__ import annotations

import base64
import plistlib
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Mapping


def write_fake_emlx(path: Path, *, subject: str, sender: str, body: str, date: float) -> Path:
    """Write a structurally plausible ``.emlx`` (plist envelope + base64 message plist)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    message = plistlib.dumps({"subject": subject, "from": sender, "date-sent": date, "body": body})
    envelope = {
        "date-sent": date,
        "subject": subject,
        "message-length": len(message),
        "data": base64.b64encode(message).decode("ascii"),
    }
    path.write_bytes(plistlib.dumps(envelope))
    return path


def read_fake_emlx(path: Path) -> dict[str, Any]:
    """Decode a fixture ``.emlx`` back into fields (the fixture reader's parser)."""
    envelope = plistlib.loads(path.read_bytes())
    message = plistlib.loads(base64.b64decode(envelope["data"]))
    return {
        "subject": message["subject"],
        "sender": message["from"],
        "body": message["body"],
        "date": message["date-sent"],
    }


def build_fake_mail_dir(root: Path, messages: Iterable[Mapping[str, Any]]) -> Path:
    """A fake Mail account directory: one ``.emlx`` per message, named by a stable id."""
    root.mkdir(parents=True, exist_ok=True)
    for message in messages:
        write_fake_emlx(
            root / f"{message['id']}.emlx",
            subject=message["subject"],
            sender=message["sender"],
            body=message["body"],
            date=message["date"],
        )
    return root


_CHAT_SCHEMA = """
CREATE TABLE handle (ROWID INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL,
                     service TEXT DEFAULT 'iMessage');
CREATE TABLE chat (ROWID INTEGER PRIMARY KEY AUTOINCREMENT, guid TEXT,
                   chat_identifier TEXT, service_name TEXT DEFAULT('iMessage'));
CREATE TABLE message (ROWID INTEGER PRIMARY KEY AUTOINCREMENT, guid TEXT,
                      text TEXT, attributedBody BLOB, date INTEGER, handle_id INTEGER,
                      is_from_me INTEGER DEFAULT 0, service TEXT DEFAULT('iMessage'));
CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
"""


def _insert_messages(conn: sqlite3.Connection, messages: Iterable[Mapping[str, Any]]) -> None:
    for message in messages:
        cur = conn.execute(
            "INSERT INTO message(guid, text, attributedBody, date, handle_id, is_from_me)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                f"fake-{message['id']}",
                message.get("text"),
                None,
                int(message["date"]),
                None,
                1 if message.get("from_me") else 0,
            ),
        )
        conn.execute("INSERT INTO chat_message_join(chat_id, message_id) VALUES (1, ?)", (cur.lastrowid,))


def build_fake_chat_db(path: Path, messages: Iterable[Mapping[str, Any]]) -> Path:
    """A fake ``chat.db`` in rollback-journal mode (no sidecars once the writer closes)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(str(path))
    try:
        conn.executescript(_CHAT_SCHEMA)
        _insert_messages(conn, messages)
        conn.commit()
    finally:
        conn.close()
    return path


def build_fake_chat_db_in_wal(path: Path, messages: Iterable[Mapping[str, Any]]) -> sqlite3.Connection:
    """A fake ``chat.db`` *live in WAL mode*: the schema is checkpointed into the main
    file but the rows live only in ``<db>-wal`` until the returned writer closes.

    The caller must close the returned connection (closing checkpoints and removes the
    ``-wal``), which is exactly the situation the real ``chat.db`` presents.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    for stale in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-shm")):
        if stale.exists():
            stale.unlink()
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA wal_autocheckpoint=0")
    conn.executescript(_CHAT_SCHEMA)
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")  # schema pages reach the main file
    _insert_messages(conn, messages)  # rows stay in -wal while the writer is open
    conn.commit()
    return conn


def write_fake_note(path: Path, text: str) -> Path:
    """A fake NoteStore note: plain text file with a synthetic title line."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# {path.stem}\n\n{text}\n", encoding="utf-8")
    return path


def write_fake_calendar_event(path: Path, *, uid: str, summary: str, start: str) -> Path:
    """A fake calendar store entry (RFC 5545-shaped, synthetic)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "BEGIN:VCALENDAR\nVERSION:2.0\nBEGIN:VEVENT\n"
        f"UID:{uid}\nDTSTART:{start}\nSUMMARY:{summary}\n"
        "END:VEVENT\nEND:VCALENDAR\n",
        encoding="utf-8",
    )
    return path
