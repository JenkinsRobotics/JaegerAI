"""Standalone multi-channel notification & messaging relay (SQLite WAL outbox).

Promoted from JaegerAI's archived `features/channels/relay/` architecture:
- Durable SQLite WAL outbox with idempotent receipt tracking.
- Automatic credential redaction (`jaeger_authority.redact_text`) before any
  outbound message is persisted or sent.
- Safe-by-default: outbound messages to external channels (`imessage`,
  `telegram`, `webhook`) default to `queued_for_approval` unless explicitly
  approved or sent to `local_log` / `dry_run`.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Callable

import logging
logger = logging.getLogger(__name__)

try:
    from jaeger_authority.redact import redact_object, redact_text
except ImportError:  # pragma: no cover - standalone fallback
    def redact_text(text: str) -> str:
        return text

    def redact_object(value: Any, *, _depth: int = 0) -> Any:
        return value


from .pairing import ChannelPairingStore

_OPTIONAL_CHANNEL_NAMES = (
    "whatsapp", "signal", "teams", "sms", "google_chat", "mattermost", "zulip",
    "line", "feishu", "dingtalk", "bluebubbles", "ntfy", "pushover", "gotify",
    "rocketchat", "webex", "synology_chat", "wechat_work", "viber", "groupme",
    "nextcloud_talk", "irc", "nostr", "a2a", "simplex", "twitch", "discourse", "gitter",
)
SUPPORTED_CHANNELS = (
    "local_log", "imessage", "telegram", "discord", "slack", "matrix", "webhook", "email",
    *_OPTIONAL_CHANNEL_NAMES,
)

_OUTBOX_COLS = (
    "message_id, channel, recipient, body, status, dry_run, approved, receipt_json, created_at"
)


class DeliveryNotStarted(RuntimeError):
    """Trusted adapter signal that it failed before attempting the message send."""


class DeliveryConflict(ValueError):
    """An idempotency key or reconciliation conflicts with the saved delivery."""


@dataclass(slots=True)
class OutboxMessage:
    message_id: str
    channel: str
    recipient: str
    body: str
    status: str  # queued_for_approval | sending | sent | delivery_unknown | dry_run | discarded
    dry_run: bool
    approved: bool
    receipt: dict[str, Any]
    created_at: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ChannelHub:
    """SQLite WAL outbox + pluggable channel adapters with secret scrubbing."""

    def __init__(self, state_dir: Path) -> None:
        self._dir = Path(state_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._db = self._dir / "channels.sqlite3"
        self._lock = threading.RLock()
        self._adapters: dict[str, Callable[[str, str], dict[str, Any]]] = {
            "local_log": lambda recipient, body: {"delivered": True, "recipient": recipient, "bytes": len(body)},
        }
        self._init_db()
        self.pairing = ChannelPairingStore(self._dir)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db), timeout=10.0)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS outbox (
                    message_id TEXT PRIMARY KEY,
                    channel TEXT NOT NULL,
                    recipient TEXT NOT NULL,
                    body TEXT NOT NULL,
                    status TEXT NOT NULL,
                    dry_run INTEGER NOT NULL,
                    approved INTEGER NOT NULL,
                    receipt_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )

    def register_adapter(self, channel: str, fn: Callable[[str, str], dict[str, Any]]) -> None:
        self._adapters[channel] = fn

    @staticmethod
    def _row_to_message(r: tuple) -> OutboxMessage:
        return OutboxMessage(
            message_id=r[0],
            channel=r[1],
            recipient=r[2],
            body=r[3],
            status=r[4],
            dry_run=bool(r[5]),
            approved=bool(r[6]),
            receipt=json.loads(r[7] or "{}"),
            created_at=float(r[8]),
        )

    def get_message(self, message_id: str) -> OutboxMessage | None:
        """Return the persisted outbox row for ``message_id`` (or None)."""
        with self._lock, self._connect() as conn:
            row = conn.execute(
                f"SELECT {_OUTBOX_COLS} FROM outbox WHERE message_id = ?", (message_id,)
            ).fetchone()
        return self._row_to_message(row) if row else None

    def _persist(self, conn: sqlite3.Connection, msg: OutboxMessage, *, expected: str) -> bool:
        return conn.execute(
            """
            UPDATE outbox SET status = ?, approved = ?, receipt_json = ?
            WHERE message_id = ? AND status = ?
            """,
            (msg.status, 1 if msg.approved else 0, json.dumps(msg.receipt), msg.message_id, expected),
        ).rowcount == 1

    @staticmethod
    def _confirmed_delivery(receipt: Any) -> bool:
        """True only for an explicit boolean delivered/ok confirmation.

        ``sent`` requires a dict receipt with ``delivered: true`` or legacy
        ``ok: true``; an explicit ``false`` on either key, a missing key, or
        any non-dict outcome is ambiguous and must never be treated as sent.
        """
        if not isinstance(receipt, dict):
            return False
        delivered = receipt.get("delivered")
        ok = receipt.get("ok")
        if delivered is False or ok is False:
            return False
        return delivered is True or ok is True

    def _deliver(self, msg: OutboxMessage, *, retry: bool = False) -> OutboxMessage:
        """Persist-before-delivery for an approved, adapter-backed message.

        Claims the row exactly once (sending/approved) under BEGIN IMMEDIATE,
        invokes the adapter outside the lock, then persists the terminal
        status: ``sent`` + scrubbed receipt only on an explicit confirmed
        delivery, ``delivery_unknown`` on exception or any ambiguous outcome
        (never auto-retried).
        """
        adapter = self._adapters.get(msg.channel)
        if adapter is None:
            # No adapter: leave queued_for_approval with no side effect.
            return msg
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                f"SELECT {_OUTBOX_COLS} FROM outbox WHERE message_id = ?", (msg.message_id,)
            ).fetchone()
            if row is None:
                conn.rollback()
                raise KeyError(f"unknown message_id: {msg.message_id}")
            current = self._row_to_message(row)
            expected = "not_sent" if retry else "queued_for_approval"
            attempts = int(current.receipt.get("attempts") or 0)
            if current.status != expected or attempts >= 2:
                # Already claimed/finished (repeated or concurrent approval,
                # including reopening while in flight): no second adapter call.
                conn.rollback()
                return current
            claimed = OutboxMessage(
                message_id=current.message_id,
                channel=current.channel,
                recipient=current.recipient,
                body=current.body,
                status="sending",
                dry_run=current.dry_run,
                approved=True,
                receipt={"attempts": attempts + 1},
                created_at=current.created_at,
            )
            self._persist(conn, claimed, expected=expected)
            conn.commit()
        try:
            receipt = adapter(msg.recipient, msg.body)
            if self._confirmed_delivery(receipt):
                final = OutboxMessage(
                    message_id=msg.message_id,
                    channel=msg.channel,
                    recipient=msg.recipient,
                    body=msg.body,
                    status="sent",
                    dry_run=msg.dry_run,
                    approved=True,
                    receipt=redact_object(receipt),
                    created_at=msg.created_at,
                )
            else:
                # Ambiguous outcome (non-dict, missing key, or explicit false):
                # fail closed, never auto-retry this message_id.
                final = OutboxMessage(
                    message_id=msg.message_id,
                    channel=msg.channel,
                    recipient=msg.recipient,
                    body=msg.body,
                    status="delivery_unknown",
                    dry_run=msg.dry_run,
                    approved=True,
                    receipt={"error": "ambiguous adapter outcome"},
                    created_at=msg.created_at,
                )
        except DeliveryNotStarted:
            final = OutboxMessage(
                message_id=msg.message_id, channel=msg.channel, recipient=msg.recipient, body=msg.body,
                status="not_sent", dry_run=msg.dry_run, approved=True,
                receipt={"error": "Delivery did not start", "attempts": attempts + 1, "retryable": attempts == 0},
                created_at=msg.created_at,
            )
        except Exception as exc:  # noqa: BLE001 - ambiguous outcomes fail closed
            # Never persist raw exception strings: they may embed secrets.
            logger.debug("_deliver: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            final = OutboxMessage(
                message_id=msg.message_id,
                channel=msg.channel,
                recipient=msg.recipient,
                body=msg.body,
                status="delivery_unknown",
                dry_run=msg.dry_run,
                approved=True,
                receipt={"error": "adapter raised an exception"},
                created_at=msg.created_at,
            )
        final.receipt["attempts"] = attempts + 1
        with self._lock, self._connect() as conn:
            if self._persist(conn, final, expected="sending"):
                return final
        return self.get_message(msg.message_id) or final

    def approve_delivery(self, message_id: str, *, retry: bool = False) -> OutboxMessage:
        """Trusted Gateway owner callback: deliver a queued_for_approval row.

        Atomically claims the row exactly once; repeated or concurrent calls
        return the existing record without a second adapter invocation.
        """
        msg = self.get_message(message_id)
        if msg is None:
            raise KeyError(f"unknown message_id: {message_id}")
        if msg.status != ("not_sent" if retry else "queued_for_approval"):
            return msg
        if msg.dry_run:
            return msg
        return self._deliver(msg, retry=retry)

    def status(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            counts = dict(conn.execute("SELECT status, COUNT(*) FROM outbox GROUP BY status"))
        return {
            "supported_channels": list(SUPPORTED_CHANNELS),
            "configured_adapters": sorted(self._adapters.keys()),
            "pairing": self.pairing.status(),
            "pending_approval": counts.get("queued_for_approval", 0),
            "sent_count": counts.get("sent", 0),
            "delivery_unknown": counts.get("delivery_unknown", 0),
            "discarded_count": counts.get("discarded", 0),
        }

    def recover_interrupted_deliveries(self) -> int:
        """Settle every interrupted send at Gateway startup without replay."""
        with self._lock, self._connect() as conn:
            result = conn.execute(
                "UPDATE outbox SET status = 'delivery_unknown', "
                "receipt_json = json_set(receipt_json, '$.reason', 'interrupted_at_startup') WHERE status = 'sending'",
            )
            return result.rowcount

    def reconcile_delivery(self, message_id: str, *, delivered: bool) -> OutboxMessage:
        """Record the owner's verification of an ambiguous send without dispatching it."""
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(f"SELECT {_OUTBOX_COLS} FROM outbox WHERE message_id = ?", (message_id,)).fetchone()
            if row is None:
                raise KeyError(message_id)
            msg = self._row_to_message(row)
            previous_review = msg.receipt.get("owner_confirmed_delivery")
            if previous_review is delivered:
                return msg
            if msg.status != "delivery_unknown":
                raise DeliveryConflict("Only an unknown delivery can be reconciled.")
            final = replace(msg, status="sent" if delivered else "reviewed_not_sent",
                            receipt={**msg.receipt, "owner_confirmed_delivery": delivered})
            self._persist(conn, final, expected="delivery_unknown")
            return final

    def enqueue(
        self,
        *,
        channel: str,
        recipient: str,
        body: str,
        approved: bool = False,
        dry_run: bool = False,
        delivery_key: str | None = None,
    ) -> OutboxMessage:
        ch = channel if channel in SUPPORTED_CHANNELS else "local_log"
        safe_body = redact_text(body or "")
        if delivery_key is not None and (not delivery_key.strip() or len(delivery_key) > 512):
            raise ValueError("Invalid delivery key.")
        mid = "delivery_" + hashlib.sha256(delivery_key.encode()).hexdigest() if delivery_key else f"msg_{uuid.uuid4().hex[:10]}"
        now = time.time()
        receipt: dict[str, Any] = {}

        if dry_run:
            status = "dry_run"
            receipt = {"simulated": True, "channel": ch}
        elif ch != "local_log" and not approved:
            status = "queued_for_approval"
            receipt = {"reason": "external_channel_requires_owner_approval"}
        else:
            status = "queued_for_approval"
            receipt = {"reason": f"adapter_not_configured:{ch}"}

        msg = OutboxMessage(
            message_id=mid,
            channel=ch,
            recipient=recipient,
            body=safe_body,
            status=status,
            dry_run=bool(dry_run),
            approved=bool(approved),
            receipt=receipt,
            created_at=now,
        )
        with self._lock, self._connect() as conn:
            inserted = conn.execute(
                """
                INSERT INTO outbox (
                    message_id, channel, recipient, body, status, dry_run, approved, receipt_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(message_id) DO NOTHING
                """,
                (
                    msg.message_id,
                    msg.channel,
                    msg.recipient,
                    msg.body,
                    msg.status,
                    1 if msg.dry_run else 0,
                    1 if msg.approved else 0,
                    json.dumps(msg.receipt),
                    msg.created_at,
                ),
            ).rowcount
            if not inserted:
                row = conn.execute(f"SELECT {_OUTBOX_COLS} FROM outbox WHERE message_id = ?", (mid,)).fetchone()
                saved = self._row_to_message(row)
                if (saved.channel, saved.recipient, saved.body, saved.dry_run) != (ch, recipient, safe_body, dry_run):
                    raise DeliveryConflict("Delivery key is already bound to a different message.")
                return saved
        if not dry_run and status == "queued_for_approval" and (ch == "local_log" or approved):
            # Approved direct enqueue and local_log go through the same
            # persist-before-delivery path (claim -> adapter -> terminal status).
            msg = self._deliver(msg)
        return msg

    def stage_notification(self, event: str, recipient: str, label: str) -> None:
        message_id = "notification_" + hashlib.sha256(event.encode()).hexdigest()
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO outbox (message_id, channel, recipient, body, status, dry_run, approved, receipt_json, created_at) "
                "VALUES (?, 'email', ?, ?, 'queued_for_approval', 0, 0, '{}', ?)",
                (message_id, recipient, label, time.time()),
            )

    def update_draft(
        self,
        message_id: str,
        *,
        recipient: str | None = None,
        body: str | None = None,
    ) -> OutboxMessage:
        """Edit an unapproved outbox draft before sending (with secret redaction)."""
        if recipient is None and body is None:
            raise ValueError("At least one of recipient or body must be provided.")
        new_recipient: str | None = None
        if recipient is not None:
            if not isinstance(recipient, str) or not recipient.strip():
                raise ValueError("recipient must be a non-empty string.")
            new_recipient = recipient.strip()
        new_body: str | None = None
        if body is not None:
            if not isinstance(body, str) or not body.strip():
                raise ValueError("body must be a non-empty string.")
            new_body = redact_text(body)
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(f"SELECT {_OUTBOX_COLS} FROM outbox WHERE message_id = ?", (message_id,)).fetchone()
            if row is None:
                raise KeyError(f"unknown message_id: {message_id}")
            msg = self._row_to_message(row)
            if msg.status != "queued_for_approval" or msg.approved:
                raise DeliveryConflict("Only an unapproved draft can be edited.")
            final = replace(
                msg,
                recipient=new_recipient if new_recipient is not None else msg.recipient,
                body=new_body if new_body is not None else msg.body,
                receipt={**msg.receipt, "edited_at": time.time()},
            )
            updated = conn.execute(
                """
                UPDATE outbox SET recipient = ?, body = ?, receipt_json = ?
                WHERE message_id = ? AND status = 'queued_for_approval' AND approved = 0
                """,
                (final.recipient, final.body, json.dumps(final.receipt), final.message_id),
            ).rowcount
            if updated != 1:
                raise DeliveryConflict("Only an unapproved draft can be edited.")
            conn.commit()
            return final

    def discard_draft(self, message_id: str, *, reason: str = "") -> OutboxMessage:
        """Discard an unapproved outbox draft so it cannot be approved or sent."""
        with self._lock, self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(f"SELECT {_OUTBOX_COLS} FROM outbox WHERE message_id = ?", (message_id,)).fetchone()
            if row is None:
                raise KeyError(f"unknown message_id: {message_id}")
            msg = self._row_to_message(row)
            if msg.status == "discarded":
                return msg
            if msg.status != "queued_for_approval" or msg.approved:
                raise DeliveryConflict("Only an unapproved draft can be discarded.")
            receipt = {**msg.receipt, "discarded_at": time.time()}
            clean_reason = redact_text(reason.strip()) if isinstance(reason, str) and reason.strip() else ""
            if clean_reason:
                receipt["discard_reason"] = clean_reason
            final = replace(msg, status="discarded", approved=False, receipt=receipt)
            if not self._persist(conn, final, expected="queued_for_approval"):
                raise DeliveryConflict("Only an unapproved draft can be discarded.")
            conn.commit()
            return final

    def list_outbox(self, *, limit: int = 50, status: str | None = None) -> list[OutboxMessage]:
        with self._lock, self._connect() as conn:
            if status is None:
                rows = conn.execute(
                    f"SELECT {_OUTBOX_COLS} FROM outbox ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    f"SELECT {_OUTBOX_COLS} FROM outbox WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
        return [self._row_to_message(r) for r in rows]


__all__ = ["ChannelHub", "DeliveryConflict", "OutboxMessage", "SUPPORTED_CHANNELS"]
