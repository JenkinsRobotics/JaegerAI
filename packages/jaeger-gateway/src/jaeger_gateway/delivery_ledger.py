"""P1-2 / M4: durable delivery ledger for owed inbound/outbound channel messages.

Each obligation gets a deterministic `obligation_id` (SHA-256 of channel, target,
direction, dedupe key), so duplicate deliveries collapse onto one row. Claims are
atomic SQLite transactions; transient / flood-wait failures reschedule via
`retry_not_before`; exhausted obligations move to `dead_letter`; and
`recover_in_flight()` returns rows orphaned by a crash to `pending` so owed
replies are redelivered instead of dropped. Stdlib only.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

Direction = Literal["inbound", "outbound"]
Status = Literal["pending", "in_flight", "delivered", "dead_letter"]

DIRECTIONS = frozenset({"inbound", "outbound"})
STATUSES = ("pending", "in_flight", "delivered", "dead_letter")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS delivery_obligations (
    obligation_id TEXT PRIMARY KEY,
    channel TEXT NOT NULL,
    target TEXT NOT NULL,
    direction TEXT NOT NULL,
    dedupe_key TEXT NOT NULL,
    payload TEXT NOT NULL,
    status TEXT NOT NULL,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 5,
    retry_not_before REAL NOT NULL DEFAULT 0,
    last_error TEXT,
    claimed_by TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    delivered_at REAL
);
CREATE INDEX IF NOT EXISTS idx_delivery_obligations_due
    ON delivery_obligations (status, retry_not_before, created_at);
"""


def compute_obligation_id(channel: str, target: str, direction: str, dedupe_key: str) -> str:
    """Deterministic 32-hex-char obligation id for a delivery."""
    material = json.dumps([str(channel), str(target), str(direction), str(dedupe_key)], separators=(",", ":"))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


@dataclass
class DeliveryObligation:
    obligation_id: str
    channel: str
    target: str
    direction: str
    dedupe_key: str
    payload: dict[str, Any]
    status: str
    attempt_count: int
    max_attempts: int
    retry_not_before: float
    last_error: str | None
    claimed_by: str | None
    created_at: float
    updated_at: float
    delivered_at: float | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _row_to_obligation(row: sqlite3.Row) -> DeliveryObligation:
    try:
        payload = json.loads(row["payload"])
    except (TypeError, ValueError):
        payload = {}
    return DeliveryObligation(
        obligation_id=row["obligation_id"],
        channel=row["channel"],
        target=row["target"],
        direction=row["direction"],
        dedupe_key=row["dedupe_key"],
        payload=payload if isinstance(payload, dict) else {"value": payload},
        status=row["status"],
        attempt_count=int(row["attempt_count"]),
        max_attempts=int(row["max_attempts"]),
        retry_not_before=float(row["retry_not_before"]),
        last_error=row["last_error"],
        claimed_by=row["claimed_by"],
        created_at=float(row["created_at"]),
        updated_at=float(row["updated_at"]),
        delivered_at=None if row["delivered_at"] is None else float(row["delivered_at"]),
    )


class DeliveryLedger:
    """SQLite WAL ledger of delivery obligations (thread-safe)."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = sqlite3.connect(
            self.db_path, timeout=30.0, isolation_level=None, check_same_thread=False
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute("PRAGMA busy_timeout=30000;")
        self._conn.executescript(_SCHEMA)

    # -- lifecycle ---------------------------------------------------------
    def _db(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("DeliveryLedger is closed")
        return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def __enter__(self) -> DeliveryLedger:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _fetch(self, obligation_id: str) -> DeliveryObligation | None:
        row = self._db().execute(
            "SELECT * FROM delivery_obligations WHERE obligation_id = ?", (obligation_id,)
        ).fetchone()
        return _row_to_obligation(row) if row is not None else None

    # -- writes ------------------------------------------------------------
    def enqueue(
        self,
        channel: str,
        target: str,
        payload: dict[str, Any],
        *,
        direction: str = "outbound",
        dedupe_key: str,
        max_attempts: int = 5,
        now: float | None = None,
    ) -> tuple[DeliveryObligation, bool]:
        """Idempotently record an obligation; returns (obligation, created)."""
        if direction not in DIRECTIONS:
            raise ValueError(f"direction must be one of {sorted(DIRECTIONS)}, got {direction!r}")
        if int(max_attempts) < 1:
            raise ValueError("max_attempts must be >= 1")
        ts = time.time() if now is None else float(now)
        oid = compute_obligation_id(channel, target, direction, dedupe_key)
        body = json.dumps(payload if isinstance(payload, dict) else {"value": payload}, sort_keys=True, default=str)
        with self._lock:
            db = self._db()
            db.execute("BEGIN IMMEDIATE")
            try:
                cur = db.execute(
                    """INSERT OR IGNORE INTO delivery_obligations
                       (obligation_id, channel, target, direction, dedupe_key, payload, status,
                        attempt_count, max_attempts, retry_not_before, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?, ?, ?)""",
                    (oid, channel, target, direction, dedupe_key, body, int(max_attempts), ts, ts, ts),
                )
                created = cur.rowcount == 1
                found = self._fetch(oid)
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        assert found is not None
        return found, created

    def claim_due(
        self, *, owner: str = "gateway", limit: int = 20, now: float | None = None
    ) -> list[DeliveryObligation]:
        """Atomically claim up to `limit` due pending obligations."""
        ts = time.time() if now is None else float(now)
        if limit <= 0:
            return []
        with self._lock:
            db = self._db()
            db.execute("BEGIN IMMEDIATE")
            try:
                rows = db.execute(
                    """SELECT obligation_id FROM delivery_obligations
                       WHERE status = 'pending' AND retry_not_before <= ?
                       ORDER BY created_at ASC, rowid ASC LIMIT ?""",
                    (ts, int(limit)),
                ).fetchall()
                ids = [r["obligation_id"] for r in rows]
                claimed: list[DeliveryObligation] = []
                for oid in ids:
                    db.execute(
                        """UPDATE delivery_obligations
                           SET status = 'in_flight', attempt_count = attempt_count + 1,
                               claimed_by = ?, updated_at = ?
                           WHERE obligation_id = ? AND status = 'pending'""",
                        (owner, ts, oid),
                    )
                    item = self._fetch(oid)
                    if item is not None:
                        claimed.append(item)
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return claimed

    def mark_delivered(self, obligation_id: str, *, now: float | None = None) -> DeliveryObligation | None:
        ts = time.time() if now is None else float(now)
        with self._lock:
            db = self._db()
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    """UPDATE delivery_obligations
                       SET status = 'delivered', delivered_at = ?, updated_at = ?, claimed_by = NULL
                       WHERE obligation_id = ? AND status != 'delivered'""",
                    (ts, ts, obligation_id),
                )
                item = self._fetch(obligation_id)
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return item

    def reschedule(
        self,
        obligation_id: str,
        *,
        retry_after_seconds: float = 0.0,
        error: str = "",
        now: float | None = None,
    ) -> DeliveryObligation | None:
        """Reschedule after a transient/flood-wait error, or dead-letter if exhausted."""
        ts = time.time() if now is None else float(now)
        delay = max(0.0, float(retry_after_seconds))
        with self._lock:
            db = self._db()
            db.execute("BEGIN IMMEDIATE")
            try:
                current = self._fetch(obligation_id)
                if current is None or current.status == "delivered":
                    db.execute("COMMIT")
                    return current
                if current.attempt_count >= current.max_attempts:
                    db.execute(
                        """UPDATE delivery_obligations
                           SET status = 'dead_letter', last_error = ?, claimed_by = NULL, updated_at = ?
                           WHERE obligation_id = ?""",
                        (error or None, ts, obligation_id),
                    )
                else:
                    db.execute(
                        """UPDATE delivery_obligations
                           SET status = 'pending', retry_not_before = ?, last_error = ?,
                               claimed_by = NULL, updated_at = ?
                           WHERE obligation_id = ?""",
                        (ts + delay, error or None, ts, obligation_id),
                    )
                item = self._fetch(obligation_id)
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return item

    def recover_in_flight(self, *, owner: str | None = None, now: float | None = None) -> int:
        """Crash-restart recovery: return orphaned in_flight rows to pending."""
        ts = time.time() if now is None else float(now)
        with self._lock:
            db = self._db()
            db.execute("BEGIN IMMEDIATE")
            try:
                sql = (
                    "UPDATE delivery_obligations SET status = 'pending', claimed_by = NULL, "
                    "retry_not_before = MIN(retry_not_before, ?), updated_at = ? WHERE status = 'in_flight'"
                )
                params: list[Any] = [ts, ts]
                if owner is not None:
                    sql += " AND claimed_by = ?"
                    params.append(owner)
                cur = db.execute(sql, params)
                count = cur.rowcount
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return int(count)

    # -- reads -------------------------------------------------------------
    def get(self, obligation_id: str) -> DeliveryObligation | None:
        with self._lock:
            return self._fetch(obligation_id)

    def list_obligations(
        self, status: str | None = None, channel: str | None = None, limit: int = 100
    ) -> list[DeliveryObligation]:
        clauses: list[str] = []
        params: list[Any] = []
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if channel is not None:
            clauses.append("channel = ?")
            params.append(channel)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(0, int(limit)))
        with self._lock:
            rows = self._db().execute(
                f"SELECT * FROM delivery_obligations {where} ORDER BY created_at ASC, rowid ASC LIMIT ?", params
            ).fetchall()
        return [_row_to_obligation(r) for r in rows]

    def stats(self) -> dict[str, int]:
        counts = {s: 0 for s in STATUSES}
        with self._lock:
            rows = self._db().execute(
                "SELECT status, COUNT(*) AS n FROM delivery_obligations GROUP BY status"
            ).fetchall()
        for r in rows:
            counts[r["status"]] = int(r["n"])
        counts["total"] = sum(counts[s] for s in STATUSES)
        return counts
