"""Private on-device Mail index. Stable key = account + RFC Message-ID.

Stores refs/flags only (no subject/sender/body). No daemon; apply is on-demand
in the Mail Steward add-on process. Live indexing is never auto-started.
"""
from __future__ import annotations

import logging
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .protection import normalize_message_id


def stable_index_key(account_id: str, rfc_message_id: str) -> str | None:
    acct = str(account_id or "").strip()
    mid = normalize_message_id(rfc_message_id)
    if not acct or mid is None:
        return None
    return f"{acct}\x1f{mid}"


class MailLocalIndex:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path))
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS mail_index (
                idx_key TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                rfc_message_id TEXT NOT NULL,
                mailbox TEXT NOT NULL,
                message_ref TEXT NOT NULL,
                flagged INTEGER NOT NULL,
                unread INTEGER NOT NULL,
                updated_at REAL NOT NULL
            )"""
        )
        self._conn.commit()
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            logging.getLogger(__name__).debug("Unable to chmod Mail Steward index to 0600", exc_info=True)

    def upsert(self, rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
        inserted = 0
        updated = 0
        skipped = 0
        now = time.time()
        for row in rows:
            key = stable_index_key(str(row.get("account_id") or ""), str(row.get("rfc_message_id") or ""))
            if key is None:
                skipped += 1
                continue
            cur = self._conn.execute("SELECT 1 FROM mail_index WHERE idx_key = ?", (key,))
            exists = cur.fetchone() is not None
            self._conn.execute(
                """INSERT INTO mail_index
                   (idx_key, account_id, rfc_message_id, mailbox, message_ref, flagged, unread, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(idx_key) DO UPDATE SET
                     mailbox=excluded.mailbox,
                     message_ref=excluded.message_ref,
                     flagged=excluded.flagged,
                     unread=excluded.unread,
                     updated_at=excluded.updated_at""",
                (
                    key,
                    str(row.get("account_id")),
                    str(row.get("rfc_message_id")),
                    str(row.get("mailbox") or ""),
                    str(row.get("message_ref") or ""),
                    1 if row.get("flagged") else 0,
                    1 if row.get("unread") else 0,
                    now,
                ),
            )
            if exists:
                updated += 1
            else:
                inserted += 1
        self._conn.commit()
        return {"inserted": inserted, "updated": updated, "skipped": skipped}

    def reconcile(self, account_id: str, mailbox: str, seen_keys: Iterable[str]) -> int:
        keep = {k for k in seen_keys if k}
        rows = self._conn.execute(
            "SELECT idx_key FROM mail_index WHERE account_id = ? AND mailbox = ?",
            (account_id, mailbox),
        ).fetchall()
        stale = [r[0] for r in rows if r[0] not in keep]
        if stale:
            self._conn.executemany("DELETE FROM mail_index WHERE idx_key = ?", [(k,) for k in stale])
            self._conn.commit()
        return len(stale)

    def search(self, query: str, *, limit: int = 25) -> list[dict[str, Any]]:
        needle = str(query or "").strip().lower()
        cap = max(1, min(int(limit), 100))
        if not needle:
            return []
        out = []
        for row in self._conn.execute(
            "SELECT idx_key, account_id, mailbox, message_ref, flagged, unread FROM mail_index"
        ):
            hay = f"{row[0]} {row[1]} {row[2]} {row[3]}".lower()
            if needle in hay:
                out.append({
                    "idx_key": row[0],
                    "account_id": row[1],
                    "mailbox": row[2],
                    "message_ref": row[3],
                    "flagged": bool(row[4]),
                    "unread": bool(row[5]),
                })
            if len(out) >= cap:
                break
        return out

    def stats(self) -> dict[str, Any]:
        n = self._conn.execute("SELECT COUNT(*) FROM mail_index").fetchone()[0]
        return {"entries": int(n), "path": str(self.path), "stores_content": False}
