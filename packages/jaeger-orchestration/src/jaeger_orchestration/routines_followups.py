"""SQLite WAL one-shot bot self-reminders with (pass) suppression and chain brakes."""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .bot_exchange import RoutineError
from .routines_validation import is_silent_pass, validate_kept_note

@dataclass
class FollowUpItem:
    follow_up_id: str
    bot_id: str
    room_id: str
    note: str
    due_at: float
    chain: int = 0
    status: str = "pending"  # pending | fired | cancelled | passed | completed | failed
    created_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class FollowUpStore:
    """SQLite WAL one-shot bot self-reminders with `(pass)` suppression and chain brakes."""

    def __init__(self, state_dir: Path | str) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = self._dir / "bot_routines.sqlite3"
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS bot_follow_ups (
                    follow_up_id TEXT PRIMARY KEY,
                    bot_id TEXT NOT NULL,
                    room_id TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL,
                    due_at REAL NOT NULL,
                    chain INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_follow_ups_due ON bot_follow_ups(status, due_at);
                """
            )

    def schedule(
        self,
        *,
        bot_id: str,
        minutes: float,
        note: str,
        room_id: str = "",
        chain: int = 0,
        max_chain: int = 24,
        max_waiting: int = 10,
    ) -> FollowUpItem:
        bid = str(bot_id or "").strip().lower()
        if not bid:
            raise RoutineError("bad_input", "bot_id is required.")
        mins = float(minutes)
        if not (1.0 <= mins <= 43200.0):
            raise RoutineError("bad_delay", "minutes must be between 1 and 43200 (30 days).")
        if chain >= max_chain:
            raise RoutineError(
                "chain_limit",
                f"Follow-up chain limit ({max_chain}) reached; report status and ask the owner instead of polling.",
            )
        clean_note = validate_kept_note(note, max_tokens=500)
        if not clean_note:
            raise RoutineError("bad_input", "Follow-up note is required.")

        now = time.time()
        due_at = now + mins * 60.0
        fid = f"fu_{uuid.uuid4().hex[:10]}"
        with self._lock, self._connect() as conn:
            waiting = conn.execute(
                "SELECT COUNT(*) FROM bot_follow_ups WHERE bot_id = ? AND status = 'pending'",
                (bid,),
            ).fetchone()[0]
            if int(waiting) >= max_waiting:
                raise RoutineError("waiting_limit", f"Bot @{bid} already has {waiting} pending follow-ups (limit {max_waiting}).")
            conn.execute(
                """INSERT INTO bot_follow_ups(follow_up_id, bot_id, room_id, note, due_at, chain, status, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'pending', ?)""",
                (fid, bid, str(room_id or "").strip(), clean_note, due_at, int(chain), now),
            )
        return FollowUpItem(fid, bid, str(room_id or "").strip(), clean_note, due_at, int(chain), "pending", now)

    def cancel(self, follow_up_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE bot_follow_ups SET status = 'cancelled' WHERE follow_up_id = ? AND status = 'pending'",
                (str(follow_up_id),),
            )
        return cur.rowcount > 0

    def list_pending(self, *, bot_id: str | None = None) -> list[FollowUpItem]:
        with self._lock, self._connect() as conn:
            if bot_id:
                rows = conn.execute(
                    "SELECT * FROM bot_follow_ups WHERE status = 'pending' AND bot_id = ? ORDER BY due_at ASC",
                    (str(bot_id).strip().lower(),),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM bot_follow_ups WHERE status = 'pending' ORDER BY due_at ASC"
                ).fetchall()
        return [
            FollowUpItem(
                str(r["follow_up_id"]), str(r["bot_id"]), str(r["room_id"]),
                str(r["note"]), float(r["due_at"]), int(r["chain"]), str(r["status"]), float(r["created_at"]),
            )
            for r in rows
        ]

    def claim_due(self, *, now: float | None = None, limit: int = 4) -> list[FollowUpItem]:
        ts = time.time() if now is None else float(now)
        out: list[FollowUpItem] = []
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT * FROM bot_follow_ups WHERE status = 'pending' AND due_at <= ? ORDER BY due_at ASC LIMIT ?",
                (ts, max(1, int(limit))),
            ).fetchall()
            for r in rows:
                conn.execute("UPDATE bot_follow_ups SET status = 'fired' WHERE follow_up_id = ?", (r["follow_up_id"],))
                out.append(
                    FollowUpItem(
                        str(r["follow_up_id"]), str(r["bot_id"]), str(r["room_id"]),
                        str(r["note"]), float(r["due_at"]), int(r["chain"]), "fired", float(r["created_at"]),
                    )
                )
        return out

    def mark_passed(self, follow_up_id: str) -> None:
        self.settle(follow_up_id, "passed")

    def settle(self, follow_up_id: str, status: str) -> bool:
        """Only a claimed follow-up may produce one outcome."""
        if status not in {"failed", "cancelled", "passed", "completed"}:
            raise ValueError("Invalid follow-up settlement")
        with self._lock, self._connect() as conn:
            return conn.execute(
                "UPDATE bot_follow_ups SET status = ? WHERE follow_up_id = ? AND status = 'fired'",
                (status, str(follow_up_id)),
            ).rowcount == 1
