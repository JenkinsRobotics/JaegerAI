"""Channel user authorization and DM pairing store (SQLite WAL).

Implements per-channel inbound sender authorization policies:
- open: allow any sender (default for backward compatibility).
- pairing: unknown senders receive a short-lived cryptographic pairing code
  that the owner approves locally before inbound messages are accepted.
- allowlist: only explicitly approved senders are accepted; unknown senders
  are rejected without issuing a pairing code.
"""

from __future__ import annotations

import secrets
import sqlite3
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

try:
    from jaeger_authority.redact import redact_text
except ImportError:  # pragma: no cover - standalone fallback
    def redact_text(text: str) -> str:
        return text


PAIRING_POLICIES = ("open", "pairing", "allowlist")
PAIRING_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PAIRING_CODE_LEN = 8
DEFAULT_TTL_SECONDS = 900.0
MIN_TTL_SECONDS = 60.0
MAX_TTL_SECONDS = 86_400.0
DEFAULT_MAX_PENDING_PER_CHANNEL = 20
DEFAULT_MAX_PENDING_TOTAL = 100

VALID_CHANNELS = frozenset({"local_log", "imessage", "telegram", "discord", "slack", "matrix", "webhook", "email"})


class PairingConflict(ValueError):
    """Raised when a pairing code is expired, already decided, or queue capacity is full."""


@dataclass(slots=True)
class PairingRequest:
    code: str
    channel: str
    sender_id: str
    display_name: str
    created_at: float
    expires_at: float
    status: str  # pending | approved | denied | expired

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ApprovedSender:
    channel: str
    sender_id: str
    label: str
    approved_at: float
    approved_via: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _normalize_channel(channel: str) -> str:
    ch = (channel or "").strip().lower()
    if ch not in VALID_CHANNELS:
        raise ValueError(f"unsupported channel: {channel!r}")
    return ch


def _normalize_sender(sender_id: str) -> str:
    if not isinstance(sender_id, str) or not sender_id.strip():
        raise ValueError("sender_id must be a non-empty string")
    clean = sender_id.strip()
    if len(clean) > 256:
        raise ValueError("sender_id must be at most 256 characters")
    return clean


def _normalize_code(code: str) -> str:
    if not isinstance(code, str) or not code.strip():
        raise ValueError("code must be a non-empty string")
    clean = code.strip().upper().replace("-", "").replace(" ", "")
    if len(clean) > 32:
        raise ValueError("invalid pairing code")
    return clean


def _clean_text(value: str, *, max_len: int = 160) -> str:
    if not isinstance(value, str):
        return ""
    stripped = value.strip()
    if not stripped:
        return ""
    return redact_text(stripped)[:max_len]


class ChannelPairingStore:
    """Durable SQLite WAL store for channel authorization policies, approved senders, and DM pairing codes."""

    def __init__(
        self,
        state_dir: Path,
        *,
        default_ttl_s: float = DEFAULT_TTL_SECONDS,
        max_pending_per_channel: int = DEFAULT_MAX_PENDING_PER_CHANNEL,
        max_pending_total: int = DEFAULT_MAX_PENDING_TOTAL,
    ) -> None:
        self._dir = Path(state_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = self._dir / "channel_pairing.sqlite3"
        self._lock = threading.RLock()
        self._default_ttl_s = max(MIN_TTL_SECONDS, min(float(default_ttl_s), MAX_TTL_SECONDS))
        self._max_pending_per_channel = max(1, int(max_pending_per_channel))
        self._max_pending_total = max(self._max_pending_per_channel, int(max_pending_total))
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db), timeout=10.0)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS channel_policies (
                    channel TEXT PRIMARY KEY,
                    policy TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS approved_senders (
                    channel TEXT NOT NULL,
                    sender_id TEXT NOT NULL,
                    label TEXT NOT NULL,
                    approved_at REAL NOT NULL,
                    approved_via TEXT NOT NULL,
                    PRIMARY KEY (channel, sender_id)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS pairing_requests (
                    code TEXT PRIMARY KEY,
                    channel TEXT NOT NULL,
                    sender_id TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    status TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_pairing_channel_sender
                ON pairing_requests (channel, sender_id, status)
                """
            )

    @staticmethod
    def _expire_stale(conn: sqlite3.Connection, now: float) -> None:
        conn.execute(
            "UPDATE pairing_requests SET status = 'expired' WHERE status = 'pending' AND expires_at <= ?",
            (now,),
        )

    @staticmethod
    def _row_to_request(row: tuple) -> PairingRequest:
        return PairingRequest(
            code=row[0],
            channel=row[1],
            sender_id=row[2],
            display_name=row[3],
            created_at=float(row[4]),
            expires_at=float(row[5]),
            status=row[6],
        )

    @staticmethod
    def _row_to_approved(row: tuple) -> ApprovedSender:
        return ApprovedSender(
            channel=row[0],
            sender_id=row[1],
            label=row[2],
            approved_at=float(row[3]),
            approved_via=row[4],
        )

    def _generate_code(self, conn: sqlite3.Connection) -> str:
        for _ in range(16):
            code = "".join(secrets.choice(PAIRING_CODE_ALPHABET) for _ in range(PAIRING_CODE_LEN))
            exists = conn.execute("SELECT 1 FROM pairing_requests WHERE code = ?", (code,)).fetchone()
            if exists is None:
                return code
        raise RuntimeError("unable to allocate unique pairing code")

    def get_policy(self, channel: str) -> str:
        ch = _normalize_channel(channel)
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT policy FROM channel_policies WHERE channel = ?", (ch,)).fetchone()
        return str(row[0]) if row else "open"

    def set_policy(self, channel: str, policy: str) -> dict[str, Any]:
        ch = _normalize_channel(channel)
        pol = (policy or "").strip().lower()
        if pol not in PAIRING_POLICIES:
            raise ValueError(f"policy must be one of {PAIRING_POLICIES}")
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO channel_policies (channel, policy, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(channel) DO UPDATE SET policy = excluded.policy, updated_at = excluded.updated_at
                """,
                (ch, pol, now),
            )
            conn.commit()
        return {"channel": ch, "policy": pol, "updated_at": now}

    def list_policies(self) -> dict[str, str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT channel, policy FROM channel_policies ORDER BY channel ASC").fetchall()
        return {str(r[0]): str(r[1]) for r in rows}

    def is_authorized(self, channel: str, sender_id: str) -> bool:
        ch = _normalize_channel(channel)
        sender = _normalize_sender(sender_id)
        with self._lock, self._connect() as conn:
            pol_row = conn.execute("SELECT policy FROM channel_policies WHERE channel = ?", (ch,)).fetchone()
            policy = str(pol_row[0]) if pol_row else "open"
            if policy == "open":
                return True
            approved = conn.execute(
                "SELECT 1 FROM approved_senders WHERE channel = ? AND sender_id = ?",
                (ch, sender),
            ).fetchone()
            return approved is not None

    def check_inbound(self, channel: str, sender_id: str, *, display_name: str = "") -> dict[str, Any]:
        ch = _normalize_channel(channel)
        sender = _normalize_sender(sender_id)
        policy = self.get_policy(ch)
        if policy == "open":
            return {"authorized": True, "policy": policy}
        if self.is_authorized(ch, sender):
            return {"authorized": True, "policy": policy}
        if policy == "pairing":
            req = self.request_pairing(ch, sender, display_name=display_name)
            return {
                "authorized": False,
                "policy": policy,
                "pairing_required": True,
                "code": req.code,
                "expires_at": req.expires_at,
            }
        return {
            "authorized": False,
            "policy": policy,
            "pairing_required": False,
        }

    def request_pairing(
        self,
        channel: str,
        sender_id: str,
        *,
        display_name: str = "",
        ttl_seconds: float | None = None,
    ) -> PairingRequest:
        ch = _normalize_channel(channel)
        sender = _normalize_sender(sender_id)
        safe_name = _clean_text(display_name)
        ttl = self._default_ttl_s if ttl_seconds is None else max(MIN_TTL_SECONDS, min(float(ttl_seconds), MAX_TTL_SECONDS))
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._expire_stale(conn, now)
            existing = conn.execute(
                """
                SELECT code, channel, sender_id, display_name, created_at, expires_at, status
                FROM pairing_requests
                WHERE channel = ? AND sender_id = ? AND status = 'pending' AND expires_at > ?
                ORDER BY created_at DESC LIMIT 1
                """,
                (ch, sender, now),
            ).fetchone()
            if existing is not None:
                conn.commit()
                return self._row_to_request(existing)
            ch_count = conn.execute(
                "SELECT COUNT(*) FROM pairing_requests WHERE channel = ? AND status = 'pending'",
                (ch,),
            ).fetchone()[0]
            if ch_count >= self._max_pending_per_channel:
                conn.rollback()
                raise PairingConflict(f"pending pairing queue full for channel {ch}")
            total_count = conn.execute(
                "SELECT COUNT(*) FROM pairing_requests WHERE status = 'pending'",
            ).fetchone()[0]
            if total_count >= self._max_pending_total:
                conn.rollback()
                raise PairingConflict("global pending pairing queue is full")
            code = self._generate_code(conn)
            req = PairingRequest(
                code=code,
                channel=ch,
                sender_id=sender,
                display_name=safe_name,
                created_at=now,
                expires_at=now + ttl,
                status="pending",
            )
            conn.execute(
                """
                INSERT INTO pairing_requests (code, channel, sender_id, display_name, created_at, expires_at, status)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (req.code, req.channel, req.sender_id, req.display_name, req.created_at, req.expires_at, req.status),
            )
            conn.commit()
            return req

    def approve_code(self, code: str, *, label: str = "") -> dict[str, Any]:
        norm = _normalize_code(code)
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._expire_stale(conn, now)
            row = conn.execute(
                """
                SELECT code, channel, sender_id, display_name, created_at, expires_at, status
                FROM pairing_requests WHERE code = ?
                """,
                (norm,),
            ).fetchone()
            if row is None:
                conn.rollback()
                raise KeyError(f"unknown pairing code: {norm}")
            req = self._row_to_request(row)
            if req.status == "expired":
                conn.commit()
                raise PairingConflict("pairing code has expired")
            if req.status != "pending":
                conn.commit()
                raise PairingConflict(f"pairing code is already {req.status}")
            final_label = _clean_text(label) or req.display_name
            conn.execute("UPDATE pairing_requests SET status = 'approved' WHERE code = ?", (norm,))
            conn.execute(
                """
                INSERT INTO approved_senders (channel, sender_id, label, approved_at, approved_via)
                VALUES (?, ?, ?, ?, 'pairing')
                ON CONFLICT(channel, sender_id) DO UPDATE SET
                    label = CASE WHEN excluded.label != '' THEN excluded.label ELSE approved_senders.label END,
                    approved_at = excluded.approved_at,
                    approved_via = excluded.approved_via
                """,
                (req.channel, req.sender_id, final_label, now),
            )
            conn.commit()
            approved = ApprovedSender(
                channel=req.channel,
                sender_id=req.sender_id,
                label=final_label,
                approved_at=now,
                approved_via="pairing",
            )
            req.status = "approved"
            return {"request": req.to_dict(), "approved": approved.to_dict()}

    def deny_code(self, code: str) -> dict[str, Any]:
        norm = _normalize_code(code)
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._expire_stale(conn, now)
            row = conn.execute(
                """
                SELECT code, channel, sender_id, display_name, created_at, expires_at, status
                FROM pairing_requests WHERE code = ?
                """,
                (norm,),
            ).fetchone()
            if row is None:
                conn.rollback()
                raise KeyError(f"unknown pairing code: {norm}")
            req = self._row_to_request(row)
            if req.status != "pending":
                conn.commit()
                raise PairingConflict(f"pairing code is already {req.status}")
            conn.execute("UPDATE pairing_requests SET status = 'denied' WHERE code = ?", (norm,))
            conn.commit()
            req.status = "denied"
            return req.to_dict()

    def add_approved(self, channel: str, sender_id: str, *, label: str = "", via: str = "manual") -> ApprovedSender:
        ch = _normalize_channel(channel)
        sender = _normalize_sender(sender_id)
        safe_label = _clean_text(label)
        safe_via = _clean_text(via, max_len=32) or "manual"
        now = time.time()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO approved_senders (channel, sender_id, label, approved_at, approved_via)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(channel, sender_id) DO UPDATE SET
                    label = CASE WHEN excluded.label != '' THEN excluded.label ELSE approved_senders.label END,
                    approved_at = excluded.approved_at,
                    approved_via = excluded.approved_via
                """,
                (ch, sender, safe_label, now, safe_via),
            )
            conn.commit()
        return ApprovedSender(channel=ch, sender_id=sender, label=safe_label, approved_at=now, approved_via=safe_via)

    def revoke_approved(self, channel: str, sender_id: str) -> bool:
        ch = _normalize_channel(channel)
        sender = _normalize_sender(sender_id)
        with self._lock, self._connect() as conn:
            deleted = conn.execute(
                "DELETE FROM approved_senders WHERE channel = ? AND sender_id = ?",
                (ch, sender),
            ).rowcount
            conn.commit()
        return deleted > 0

    def list_pending(self, *, channel: str | None = None) -> list[PairingRequest]:
        ch = _normalize_channel(channel) if channel else None
        now = time.time()
        with self._lock, self._connect() as conn:
            self._expire_stale(conn, now)
            conn.commit()
            if ch is None:
                rows = conn.execute(
                    """
                    SELECT code, channel, sender_id, display_name, created_at, expires_at, status
                    FROM pairing_requests WHERE status = 'pending'
                    ORDER BY created_at DESC
                    """
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT code, channel, sender_id, display_name, created_at, expires_at, status
                    FROM pairing_requests WHERE status = 'pending' AND channel = ?
                    ORDER BY created_at DESC
                    """,
                    (ch,),
                ).fetchall()
        return [self._row_to_request(r) for r in rows]

    def list_approved(self, *, channel: str | None = None) -> list[ApprovedSender]:
        ch = _normalize_channel(channel) if channel else None
        with self._lock, self._connect() as conn:
            if ch is None:
                rows = conn.execute(
                    """
                    SELECT channel, sender_id, label, approved_at, approved_via
                    FROM approved_senders ORDER BY approved_at DESC
                    """
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT channel, sender_id, label, approved_at, approved_via
                    FROM approved_senders WHERE channel = ?
                    ORDER BY approved_at DESC
                    """,
                    (ch,),
                ).fetchall()
        return [self._row_to_approved(r) for r in rows]

    def status(self) -> dict[str, Any]:
        return {
            "policies": self.list_policies(),
            "pending_count": len(self.list_pending()),
            "approved_count": len(self.list_approved()),
        }


__all__ = [
    "ApprovedSender",
    "ChannelPairingStore",
    "PAIRING_POLICIES",
    "PairingConflict",
    "PairingRequest",
]
