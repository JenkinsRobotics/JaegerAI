"""SQLite WAL ledger for asynchronous bot-to-bot `message_bot` exchanges & pair sheets."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from pathlib import Path

logger = logging.getLogger(__name__)
from typing import Any, Mapping, Sequence

__all__ = [
    "BotExchangeStore",
    "RoutineError",
    "collapse_consecutive_exchanges",
    "normalize_exchange_priority",
]


def normalize_exchange_priority(priority: Any) -> tuple[str, bool]:
    """Normalize priority input into (label, wake_on_reply)."""
    if priority is False:
        return "low", False
    if priority is True or priority is None:
        return "normal", True
    raw = str(priority).strip().lower()
    if not raw or raw in ("normal", "true", "1", "default"):
        return "normal", True
    if raw == "high":
        return "high", True
    if raw in ("low", "false", "0", "none", "fyi", "no_wake"):
        return "low", False
    return "normal", True


class RoutineError(ValueError):
    def __init__(self, code: str, message: str, *, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


class BotExchangeStore:
    """SQLite WAL ledger for asynchronous bot-to-bot `message_bot` exchanges & pair sheets."""

    def __init__(self, state_dir: Path | str) -> None:
        self._dir = Path(state_dir).expanduser().resolve()
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = self._dir / "bot_routines.sqlite3"
        self._lock = threading.RLock()
        self._settle_listeners: list[Any] = []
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
                CREATE TABLE IF NOT EXISTS bot_exchanges (
                    exchange_id TEXT PRIMARY KEY,
                    source_bot_id TEXT NOT NULL,
                    target_bot_id TEXT NOT NULL,
                    request_text TEXT NOT NULL,
                    reply_text TEXT NOT NULL DEFAULT '',
                    detail TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'queued',
                    hops INTEGER NOT NULL DEFAULT 0,
                    hop_chain TEXT NOT NULL DEFAULT '[]',
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_bot_exchanges_pair
                    ON bot_exchanges(source_bot_id, target_bot_id, created_at DESC);
                """
            )
            cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(bot_exchanges)").fetchall()}
            if "assignment_key" not in cols:
                conn.execute("ALTER TABLE bot_exchanges ADD COLUMN assignment_key TEXT NOT NULL DEFAULT ''")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_exchange_assignment "
                "ON bot_exchanges(source_bot_id, target_bot_id, assignment_key, created_at DESC)"
            )
            if "reply_to_exchange_id" not in cols:
                conn.execute("ALTER TABLE bot_exchanges ADD COLUMN reply_to_exchange_id TEXT NOT NULL DEFAULT ''")
            if "hop_chain" not in cols:
                conn.execute("ALTER TABLE bot_exchanges ADD COLUMN hop_chain TEXT NOT NULL DEFAULT '[]'")
            if "origin_session" not in cols:
                conn.execute("ALTER TABLE bot_exchanges ADD COLUMN origin_session TEXT NOT NULL DEFAULT ''")
            if "chain_id" not in cols:
                conn.execute("ALTER TABLE bot_exchanges ADD COLUMN chain_id TEXT NOT NULL DEFAULT ''")
            if "priority" not in cols:
                conn.execute("ALTER TABLE bot_exchanges ADD COLUMN priority TEXT NOT NULL DEFAULT 'normal'")
            if "wake_on_reply" not in cols:
                conn.execute("ALTER TABLE bot_exchanges ADD COLUMN wake_on_reply INTEGER NOT NULL DEFAULT 1")
            if "held_delivered" not in cols:
                conn.execute("ALTER TABLE bot_exchanges ADD COLUMN held_delivered INTEGER NOT NULL DEFAULT 0")

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        out = dict(row)
        raw_chain = out.get("hop_chain")
        if isinstance(raw_chain, str):
            try:
                parsed = json.loads(raw_chain)
                out["hop_chain"] = [str(x) for x in parsed] if isinstance(parsed, list) else []
            except ValueError:
                out["hop_chain"] = []
        elif not isinstance(raw_chain, list):
            out["hop_chain"] = []
        out["origin_session"] = str(out.get("origin_session") or "")
        out["chain_id"] = str(out.get("chain_id") or "")
        out["priority"] = str(out.get("priority") or "normal")
        out["wake_on_reply"] = bool(out.get("wake_on_reply", 1))
        out["ask_id"] = out.get("exchange_id", "")
        out["from_bot"] = out.get("source_bot_id", "")
        out["to_bot"] = out.get("target_bot_id", "")
        out["replying_to"] = out.get("reply_to_exchange_id", "")
        return out

    def enqueue(
        self,
        *,
        source_bot_id: str,
        target_bot_id: str,
        text: str,
        reply_to_exchange_id: str = "",
        assignment_key: str = "",
        hops: int = 0,
        hop_chain: Sequence[str] | None = None,
        agent_created_at: float | None = None,
        origin_session: str = "",
        chain_id: str = "",
        priority: bool | str = True,
    ) -> dict[str, Any]:
        src = str(source_bot_id or "").strip().lower()
        dst = str(target_bot_id or "").strip().lower()
        body = str(text or "").strip()
        if not src or not dst or not body:
            raise RoutineError("bad_input", "source_bot_id, target_bot_id, and text are required.")
        if src == dst:
            raise RoutineError("self_message", "A bot cannot message itself.")
        if len(body.encode("utf-8")) > 32000:
            raise RoutineError("too_large", "Bot message exceeds 32,000 byte limit.")
        chain = [str(item).strip().lower() for item in (hop_chain or (src, dst)) if str(item or "").strip()]
        if not chain:
            chain = [src, dst]
        eid = f"bx_{uuid.uuid4().hex[:10]}"
        born = float(agent_created_at or 0.0)
        now = max(time.time(), born)
        clean_origin = str(origin_session or "").strip()
        clean_chain_id = str(chain_id or "").strip()
        priority_label, wake_flag = normalize_exchange_priority(priority)
        with self._lock, self._connect() as conn:
            if assignment_key:
                conn.execute("BEGIN IMMEDIATE")
                if self.assignment_head(dst, assignment_key, born) != reply_to_exchange_id:
                    raise RoutineError("assignment_changed", "Assignment changed; retry.", status=409)
            conn.execute(
                """INSERT INTO bot_exchanges(
                       exchange_id, source_bot_id, target_bot_id, request_text, status, hops, hop_chain,
                       created_at, updated_at, reply_to_exchange_id, assignment_key,
                       origin_session, chain_id, priority, wake_on_reply
                   ) VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    eid, src, dst, body, int(hops), json.dumps(chain), now, now,
                    reply_to_exchange_id, assignment_key,
                    clean_origin, clean_chain_id, priority_label, 1 if wake_flag else 0,
                ),
            )
        return {
            "exchange_id": eid,
            "ask_id": eid,
            "reply_to_exchange_id": reply_to_exchange_id,
            "replying_to": reply_to_exchange_id,
            "assignment_key": assignment_key,
            "source_bot_id": src,
            "from_bot": src,
            "target_bot_id": dst,
            "to_bot": dst,
            "request_text": body,
            "reply_text": "",
            "detail": "",
            "status": "queued",
            "hops": int(hops),
            "hop_chain": chain,
            "origin_session": clean_origin,
            "chain_id": clean_chain_id,
            "priority": priority_label,
            "wake_on_reply": wake_flag,
            "created_at": now,
            "updated_at": now,
        }

    def count_outstanding(self, source_bot_id: str, *, origin_session: str = "") -> int:
        src = str(source_bot_id or "").strip().lower()
        clean_origin = str(origin_session or "").strip()
        with self._lock, self._connect() as conn:
            if clean_origin:
                row = conn.execute(
                    "SELECT COUNT(*) AS c FROM bot_exchanges "
                    "WHERE source_bot_id = ? AND origin_session = ? AND status IN ('queued', 'running')",
                    (src, clean_origin),
                ).fetchone()
            else:
                row = conn.execute(
                    "SELECT COUNT(*) AS c FROM bot_exchanges "
                    "WHERE source_bot_id = ? AND status IN ('queued', 'running')",
                    (src,),
                ).fetchone()
        return int(row["c"]) if row is not None else 0

    def assignment_head(self, target: str, key: str, born: float) -> str:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT exchange_id, status FROM bot_exchanges
                   WHERE source_bot_id = 'chief' AND target_bot_id = ? AND assignment_key = ?
                     AND created_at >= ? AND status IN ('completed', 'queued', 'running')
                   ORDER BY created_at DESC, rowid DESC LIMIT 1""",
                (target, key, born),
            ).fetchone()
        if row and row["status"] != "completed":
            raise RoutineError("assignment_busy", "Assignment is still active.", status=409)
        return str(row["exchange_id"]) if row else ""

    def get(self, exchange_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM bot_exchanges WHERE exchange_id = ?", (str(exchange_id),)).fetchone()
        return self._row_to_dict(row) if row is not None else None

    def settle(self, exchange_id: str, *, status: str, reply: str = "", detail: str = "") -> dict[str, Any]:
        return self.settle_once(exchange_id, status=status, reply=reply, detail=detail)[0]

    def settle_once(
        self,
        exchange_id: str,
        *,
        status: str,
        reply: str = "",
        detail: str = "",
    ) -> tuple[dict[str, Any], bool]:
        """Only the first terminal writer may publish a result or change assignment history."""
        st = str(status or "completed").strip().lower()
        if st not in ("completed", "failed", "cancelled"):
            raise RoutineError("bad_status", f"Unsupported exchange status: {st!r}")
        now = time.time()
        clean_reply = str(reply or "")
        clean_detail = str(detail or "")[:1000]
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE bot_exchanges SET status = ?, reply_text = ?, detail = ?, updated_at = ? "
                "WHERE exchange_id = ? AND status IN ('queued', 'running')",
                (st, clean_reply, clean_detail, now, str(exchange_id)),
            )
            row = conn.execute("SELECT * FROM bot_exchanges WHERE exchange_id = ?", (str(exchange_id),)).fetchone()
            if row is None:
                raise RoutineError("not_found", f"Exchange not found: {exchange_id}", status=404)
        settled = self._row_to_dict(row)
        changed = cur.rowcount == 1
        if changed:
            for fn in list(self._settle_listeners):
                try:
                    fn(settled)
                except (RuntimeError, ValueError, TypeError, OSError) as exc:
                    logger.warning("BotExchange settle listener failed: %s", exc)
        return settled, changed

    def agent_history(self, bot_id: str, *, limit: int = 100, since: float | None = None) -> list[dict[str, Any]]:
        """Recent incoming and outgoing handoffs, including late replies."""
        agent = bot_id.strip().lower()
        cap = max(1, min(limit, 200))
        min_ts = float(since) if since is not None else -1.0
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM bot_exchanges
                   WHERE (source_bot_id = ? OR target_bot_id = ?) AND created_at >= ?
                   ORDER BY updated_at DESC, rowid DESC LIMIT ?""",
                (agent, agent, min_ts, cap),
            ).fetchall()
        return [self._row_to_dict(row) for row in reversed(rows)]

    def pair_conversation(
        self,
        bot_a: str,
        bot_b: str,
        *,
        limit: int = 200,
        since: float | None = None,
    ) -> list[dict[str, Any]]:
        a = str(bot_a).strip().lower()
        b = str(bot_b).strip().lower()
        cap = max(1, min(int(limit), 200))
        min_ts = float(since) if since is not None else -1.0
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM bot_exchanges
                   WHERE ((source_bot_id = ? AND target_bot_id = ?) OR (source_bot_id = ? AND target_bot_id = ?))
                     AND created_at >= ?
                   ORDER BY created_at ASC LIMIT ?""",
                (a, b, b, a, min_ts, cap),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]


def collapse_consecutive_exchanges(
    viewer_bot_id: str,
    exchanges: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Collapse consecutive exchanges with the same peer into compact rows ('3 messages with @ops')."""
    me = str(viewer_bot_id or "").strip().lower()
    groups: list[dict[str, Any]] = []
    for ex in exchanges:
        src = str(ex.get("source_bot_id") or "").lower()
        dst = str(ex.get("target_bot_id") or "").lower()
        peer = dst if src == me else src
        failed = str(ex.get("status") or "") == "failed"
        if groups and groups[-1]["peer_bot_id"] == peer:
            groups[-1]["count"] += 1
            groups[-1]["exchange_ids"].append(ex.get("exchange_id"))
            groups[-1]["has_failure"] = groups[-1]["has_failure"] or failed
            groups[-1]["label"] = f"{groups[-1]['count']} messages with @{peer}"
        else:
            verb = f"Messaged @{peer}" if src == me else f"Message from @{peer}"
            groups.append(
                {
                    "peer_bot_id": peer,
                    "count": 1,
                    "exchange_ids": [ex.get("exchange_id")],
                    "has_failure": failed,
                    "label": verb,
                }
            )
    return groups


    def add_settle_listener(self, fn: Any) -> None:
        """Register a callback invoked whenever an exchange transitions to a terminal status."""
        if fn not in self._settle_listeners:
            self._settle_listeners.append(fn)

    def pending_held(self, target_bot_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        """List queued FYI/low-priority messages held for target_bot_id until its next turn."""
        dst = str(target_bot_id or "").strip().lower()
        if not dst:
            return []
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """SELECT * FROM bot_exchanges
                   WHERE target_bot_id = ? AND wake_on_reply = 0 AND held_delivered = 0
                     AND status = 'queued'
                   ORDER BY created_at ASC LIMIT ?""",
                (dst, max(1, min(200, int(limit)))),
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def drain_held(self, target_bot_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
        """Atomically mark held FYI messages as delivered for target_bot_id's next turn."""
        dst = str(target_bot_id or "").strip().lower()
        if not dst:
            return []
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                """SELECT * FROM bot_exchanges
                   WHERE target_bot_id = ? AND wake_on_reply = 0 AND held_delivered = 0
                     AND status = 'queued'
                   ORDER BY created_at ASC LIMIT ?""",
                (dst, max(1, min(200, int(limit)))),
            ).fetchall()
            ids = [str(r["exchange_id"]) for r in rows]
            if ids:
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f"UPDATE bot_exchanges SET held_delivered = 1, updated_at = ? WHERE exchange_id IN ({placeholders})",
                    [now, *ids],
                )
        return [self._row_to_dict(r) for r in rows]
