"""Owner Dispatch selection. Promotion is an owner-local administrative operation."""

from typing import Any
import json
import re

from .store_db import MAIN_CHAT_SESSION_ID


def resolve_dispatch_session_id(target: Any = None) -> str:
    """Resolve the active owner dispatch session ID across promoted or default stores."""
    if target is None:
        return MAIN_CHAT_SESSION_ID
    store = getattr(target, "store", target)
    sid = str(getattr(store, "dispatch_id", "") or "").strip()
    return sid or MAIN_CHAT_SESSION_ID


def current(conn):
    row = conn.execute(
        "SELECT session_id FROM dispatch_home WHERE singleton=1"
    ).fetchone()
    return row[0] if row else MAIN_CHAT_SESSION_ID


def promote(store, target, *, expected):
    """Compare-and-switch both records in one transaction, never move messages."""
    if target != MAIN_CHAT_SESSION_ID and not re.fullmatch("sess_[0-9a-f]{12}", target):
        raise ValueError("not an owner chat")
    with store._lock, store._connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        old = current(conn)
        if old != expected or old == target:
            raise ValueError("Dispatch changed or already selected")
        for sid in (old, target):
            row = conn.execute(
                "SELECT status, metadata_json FROM sessions WHERE session_id=?", (sid,)
            ).fetchone()
            if not row or row["status"] not in ("idle", "archived"):
                raise ValueError("missing or busy chat")
            md = json.loads(row["metadata_json"])
            if row["status"] == "archived" and not md.get("former_dispatch"):
                raise ValueError("archived chat")
            if (
                md.get("kind") not in (None, "", "chat")
                or md.get("source") not in (None, "local", "mobile")
                or any(
                    md.get(k)
                    for k in (
                        "private",
                        "hidden",
                        "internal",
                        "bot_id",
                        "group_id",
                        "room_id",
                    )
                )
            ):
                raise ValueError("not an owner chat")
            for table in ("external_channel_threads", "external_channel_messages"):
                if conn.execute(
                    f"SELECT 1 FROM {table} WHERE session_id=? LIMIT 1", (sid,)
                ).fetchone():
                    raise ValueError("external chat")
            if sid == old:
                md.update(archived=True, former_dispatch=True)
            else:
                md.pop("archived", None)
                md.pop("former_dispatch", None)
            conn.execute(
                "UPDATE sessions SET status=?, metadata_json=? WHERE session_id=?",
                ("archived" if sid == old else "idle", json.dumps(md), sid),
            )
        conn.execute(
            "INSERT OR REPLACE INTO dispatch_home(singleton, session_id) VALUES (1, ?)",
            (target,),
        )
