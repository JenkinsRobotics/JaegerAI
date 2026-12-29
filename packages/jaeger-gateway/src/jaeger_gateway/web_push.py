"""G13 Web Push (RFC 8291 aes128gcm + RFC 8292 VAPID ES256) and inbound wakes service."""
from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from .web_push_crypto import (
    DEFAULT_CATEGORIES,
    DEFAULT_VAPID_SUBJECT,
    PushSender,
    VALID_CATEGORIES,
    VALID_PRIORITIES,
    VALID_URGENCIES,
    _default_http_sender,
    _normalize_categories,
    build_vapid_headers,
    encrypt_web_push_payload,
    generate_vapid_keypair,
    validate_push_endpoint,
    validate_push_keys,
)

logger = logging.getLogger(__name__)


class WebPushService:
    """Durable SQLite-backed Web Push subscription, delivery, and inbound wake service."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        subject: str = DEFAULT_VAPID_SUBJECT,
        sender: PushSender | None = None,
    ) -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._subject = subject
        self._sender: PushSender = sender or _default_http_sender
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS web_push_vapid (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    public_key TEXT NOT NULL,
                    private_key_pem TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    created_at REAL NOT NULL
                );
                CREATE TABLE IF NOT EXISTS web_push_subscriptions (
                    subscription_id TEXT PRIMARY KEY,
                    endpoint TEXT NOT NULL UNIQUE,
                    endpoint_origin TEXT NOT NULL,
                    p256dh TEXT NOT NULL,
                    auth TEXT NOT NULL,
                    device_label TEXT NOT NULL DEFAULT '',
                    user_agent TEXT NOT NULL DEFAULT '',
                    categories_json TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    last_sent_at REAL,
                    last_error TEXT NOT NULL DEFAULT '',
                    failure_count INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS web_push_deliveries (
                    delivery_id TEXT PRIMARY KEY,
                    subscription_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    status TEXT NOT NULL,
                    http_status INTEGER,
                    error TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_web_push_deliveries_created
                    ON web_push_deliveries(created_at DESC);
                CREATE TABLE IF NOT EXISTS inbound_wakes (
                    wake_id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    title TEXT NOT NULL,
                    body TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'normal',
                    session_id TEXT,
                    run_id TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'received',
                    push_sent_count INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_inbound_wakes_created
                    ON inbound_wakes(created_at DESC);
                """
            )
            self._ensure_vapid_row(conn)

    def _ensure_vapid_row(self, conn: sqlite3.Connection) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM web_push_vapid WHERE id = 1").fetchone()
        if row is not None:
            return row
        pub, priv_pem = generate_vapid_keypair()
        now = time.time()
        conn.execute(
            "INSERT INTO web_push_vapid(id, public_key, private_key_pem, subject, created_at) VALUES (1, ?, ?, ?, ?)",
            (pub, priv_pem, self._subject, now),
        )
        return conn.execute("SELECT * FROM web_push_vapid WHERE id = 1").fetchone()

    def get_vapid_public_key(self) -> dict[str, Any]:
        with self._lock, self._connect() as conn:
            row = self._ensure_vapid_row(conn)
            return {
                "public_key": str(row["public_key"]),
                "subject": str(row["subject"]),
                "created_at": float(row["created_at"]),
            }

    def rotate_vapid_keys(self, *, subject: str | None = None) -> dict[str, Any]:
        pub, priv_pem = generate_vapid_keypair()
        now = time.time()
        with self._lock, self._connect() as conn:
            existing = self._ensure_vapid_row(conn)
            subj = (subject or str(existing["subject"]) or self._subject).strip()
            conn.execute(
                "UPDATE web_push_vapid SET public_key = ?, private_key_pem = ?, subject = ?, created_at = ? WHERE id = 1",
                (pub, priv_pem, subj, now),
            )
        return {"public_key": pub, "subject": subj, "created_at": now}

    @staticmethod
    def _serialize_subscription(row: sqlite3.Row) -> dict[str, Any]:
        try:
            cats = json.loads(row["categories_json"] or "[]")
        except ValueError:
            cats = list(DEFAULT_CATEGORIES)
        return {
            "subscription_id": str(row["subscription_id"]),
            "endpoint_origin": str(row["endpoint_origin"]),
            "device_label": str(row["device_label"] or ""),
            "user_agent": str(row["user_agent"] or ""),
            "categories": cats if isinstance(cats, list) else list(DEFAULT_CATEGORIES),
            "enabled": bool(row["enabled"]),
            "has_keys": bool(row["p256dh"] and row["auth"]),
            "created_at": float(row["created_at"]),
            "updated_at": float(row["updated_at"]),
            "last_sent_at": float(row["last_sent_at"]) if row["last_sent_at"] is not None else None,
            "last_error": str(row["last_error"] or ""),
            "failure_count": int(row["failure_count"] or 0),
        }

    def upsert_subscription(
        self,
        *,
        endpoint: str,
        p256dh: str,
        auth: str,
        device_label: str = "",
        user_agent: str = "",
        categories: Sequence[str] | None = None,
        enabled: bool = True,
    ) -> dict[str, Any]:
        ep, origin = validate_push_endpoint(endpoint)
        pub_b64, auth_b64 = validate_push_keys(p256dh, auth)
        cats = _normalize_categories(categories)
        label = (device_label or "").strip()[:120]
        ua = (user_agent or "").strip()[:240]
        now = time.time()
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT subscription_id FROM web_push_subscriptions WHERE endpoint = ?",
                (ep,),
            ).fetchone()
            if existing is not None:
                sub_id = str(existing["subscription_id"])
                conn.execute(
                    """
                    UPDATE web_push_subscriptions
                    SET endpoint_origin = ?, p256dh = ?, auth = ?, device_label = ?, user_agent = ?,
                        categories_json = ?, enabled = ?, updated_at = ?, last_error = '', failure_count = 0
                    WHERE subscription_id = ?
                    """,
                    (origin, pub_b64, auth_b64, label, ua, json.dumps(cats), 1 if enabled else 0, now, sub_id),
                )
            else:
                sub_id = f"psub_{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """
                    INSERT INTO web_push_subscriptions(
                        subscription_id, endpoint, endpoint_origin, p256dh, auth,
                        device_label, user_agent, categories_json, enabled, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (sub_id, ep, origin, pub_b64, auth_b64, label, ua, json.dumps(cats), 1 if enabled else 0, now, now),
                )
            row = conn.execute(
                "SELECT * FROM web_push_subscriptions WHERE subscription_id = ?",
                (sub_id,),
            ).fetchone()
            return self._serialize_subscription(row)

    def list_subscriptions(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM web_push_subscriptions ORDER BY updated_at DESC"
            ).fetchall()
            return [self._serialize_subscription(r) for r in rows]

    def update_subscription(
        self,
        subscription_id: str,
        *,
        device_label: str | None = None,
        categories: Sequence[str] | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM web_push_subscriptions WHERE subscription_id = ?",
                (subscription_id,),
            ).fetchone()
            if row is None:
                return None
            new_label = str(row["device_label"]) if device_label is None else device_label.strip()[:120]
            new_cats = (
                str(row["categories_json"])
                if categories is None
                else json.dumps(_normalize_categories(categories))
            )
            new_enabled = int(row["enabled"]) if enabled is None else (1 if enabled else 0)
            now = time.time()
            conn.execute(
                """
                UPDATE web_push_subscriptions
                SET device_label = ?, categories_json = ?, enabled = ?, updated_at = ?
                WHERE subscription_id = ?
                """,
                (new_label, new_cats, new_enabled, now, subscription_id),
            )
            updated = conn.execute(
                "SELECT * FROM web_push_subscriptions WHERE subscription_id = ?",
                (subscription_id,),
            ).fetchone()
            return self._serialize_subscription(updated)

    def delete_subscription(self, subscription_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM web_push_subscriptions WHERE subscription_id = ?",
                (subscription_id,),
            )
            return cur.rowcount > 0

    def list_deliveries(self, *, limit: int = 50) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 200))
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM web_push_deliveries ORDER BY created_at DESC LIMIT ?",
                (lim,),
            ).fetchall()
            return [
                {
                    "delivery_id": str(r["delivery_id"]),
                    "subscription_id": str(r["subscription_id"]),
                    "category": str(r["category"]),
                    "title": str(r["title"]),
                    "body": str(r["body"]),
                    "status": str(r["status"]),
                    "http_status": int(r["http_status"]) if r["http_status"] is not None else None,
                    "error": str(r["error"] or ""),
                    "created_at": float(r["created_at"]),
                }
                for r in rows
            ]

    async def send_notification(
        self,
        *,
        title: str,
        body: str,
        category: str = "system",
        url: str = "/",
        tag: str | None = None,
        urgency: str = "normal",
        ttl_seconds: int = 3600,
        subscription_id: str | None = None,
        dry_run: bool = False,
        data: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_title = (title or "").strip()[:160]
        clean_body = (body or "").strip()[:1000]
        if not clean_title:
            raise ValueError("Notification title is required.")
        cat = (category or "system").strip().lower()
        if cat not in VALID_CATEGORIES:
            cat = "system"
        urg = (urgency or "normal").strip().lower()
        if urg not in VALID_URGENCIES:
            urg = "normal"

        with self._lock, self._connect() as conn:
            vapid = self._ensure_vapid_row(conn)
            pub_b64 = str(vapid["public_key"])
            priv_pem = str(vapid["private_key_pem"])
            subject = str(vapid["subject"])
            if subscription_id:
                rows = conn.execute(
                    "SELECT * FROM web_push_subscriptions WHERE subscription_id = ?",
                    (subscription_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM web_push_subscriptions WHERE enabled = 1 ORDER BY updated_at DESC"
                ).fetchall()

        targets = []
        for r in rows:
            if not subscription_id:
                try:
                    cats = json.loads(r["categories_json"] or "[]")
                except ValueError:
                    cats = list(DEFAULT_CATEGORIES)
                if cats and cat not in cats:
                    continue
            targets.append(dict(r))

        payload_obj: dict[str, Any] = {
            "title": clean_title,
            "body": clean_body,
            "category": cat,
            "url": (url or "/")[:512],
            "timestamp": int(time.time() * 1000),
        }
        if tag:
            payload_obj["tag"] = str(tag)[:80]
        if data:
            payload_obj["data"] = dict(data)
        payload_bytes = json.dumps(payload_obj, separators=(",", ":")).encode("utf-8")

        results: list[dict[str, Any]] = []
        sent_count = 0
        failed_count = 0
        expired_count = 0

        for sub in targets:
            sub_id = str(sub["subscription_id"])
            delivery_id = f"pdel_{uuid.uuid4().hex[:12]}"
            now = time.time()
            try:
                encrypted = encrypt_web_push_payload(
                    payload_bytes,
                    p256dh_b64=str(sub["p256dh"]),
                    auth_b64=str(sub["auth"]),
                )
                vapid_headers = build_vapid_headers(
                    str(sub["endpoint"]),
                    public_key_b64=pub_b64,
                    private_key_pem=priv_pem,
                    subject=subject,
                )
                headers = {
                    **vapid_headers,
                    "Content-Encoding": "aes128gcm",
                    "Content-Type": "application/octet-stream",
                    "TTL": str(max(60, min(int(ttl_seconds), 86400 * 7))),
                    "Urgency": urg,
                }
            except Exception as exc:
                logger.debug("handled exception in web_push", exc_info=True)
                failed_count += 1
                err_msg = str(exc)[:300]
                self._record_delivery(
                    delivery_id=delivery_id,
                    subscription_id=sub_id,
                    category=cat,
                    title=clean_title,
                    body=clean_body,
                    status="failed",
                    http_status=None,
                    error=err_msg,
                    created_at=now,
                    disable_subscription=False,
                )
                results.append({"delivery_id": delivery_id, "subscription_id": sub_id, "status": "failed", "error": err_msg})
                continue

            if dry_run:
                sent_count += 1
                self._record_delivery(
                    delivery_id=delivery_id,
                    subscription_id=sub_id,
                    category=cat,
                    title=clean_title,
                    body=clean_body,
                    status="dry_run",
                    http_status=200,
                    error="",
                    created_at=now,
                    disable_subscription=False,
                )
                results.append(
                    {
                        "delivery_id": delivery_id,
                        "subscription_id": sub_id,
                        "status": "dry_run",
                        "encrypted_bytes": len(encrypted),
                    }
                )
                continue

            try:
                status_code, resp_text = await self._sender(str(sub["endpoint"]), encrypted, headers)
            except Exception as exc:
                logger.debug("handled exception in web_push", exc_info=True)
                failed_count += 1
                err_msg = f"Transport error: {exc}"[:300]
                self._record_delivery(
                    delivery_id=delivery_id,
                    subscription_id=sub_id,
                    category=cat,
                    title=clean_title,
                    body=clean_body,
                    status="failed",
                    http_status=None,
                    error=err_msg,
                    created_at=now,
                    disable_subscription=False,
                )
                results.append({"delivery_id": delivery_id, "subscription_id": sub_id, "status": "failed", "error": err_msg})
                continue

            if 200 <= status_code < 300:
                sent_count += 1
                self._record_delivery(
                    delivery_id=delivery_id,
                    subscription_id=sub_id,
                    category=cat,
                    title=clean_title,
                    body=clean_body,
                    status="sent",
                    http_status=status_code,
                    error="",
                    created_at=now,
                    disable_subscription=False,
                )
                results.append({"delivery_id": delivery_id, "subscription_id": sub_id, "status": "sent", "http_status": status_code})
            elif status_code in (404, 410):
                expired_count += 1
                err_msg = f"Push subscription expired (HTTP {status_code})"
                self._record_delivery(
                    delivery_id=delivery_id,
                    subscription_id=sub_id,
                    category=cat,
                    title=clean_title,
                    body=clean_body,
                    status="expired",
                    http_status=status_code,
                    error=err_msg,
                    created_at=now,
                    disable_subscription=True,
                )
                results.append({"delivery_id": delivery_id, "subscription_id": sub_id, "status": "expired", "http_status": status_code})
            else:
                failed_count += 1
                err_msg = f"HTTP {status_code}: {resp_text}"[:300]
                self._record_delivery(
                    delivery_id=delivery_id,
                    subscription_id=sub_id,
                    category=cat,
                    title=clean_title,
                    body=clean_body,
                    status="failed",
                    http_status=status_code,
                    error=err_msg,
                    created_at=now,
                    disable_subscription=False,
                )
                results.append(
                    {
                        "delivery_id": delivery_id,
                        "subscription_id": sub_id,
                        "status": "failed",
                        "http_status": status_code,
                        "error": err_msg,
                    }
                )

        return {
            "targeted": len(targets),
            "sent": sent_count,
            "failed": failed_count,
            "expired": expired_count,
            "dry_run": dry_run,
            "deliveries": results,
        }

    def _record_delivery(
        self,
        *,
        delivery_id: str,
        subscription_id: str,
        category: str,
        title: str,
        body: str,
        status: str,
        http_status: int | None,
        error: str,
        created_at: float,
        disable_subscription: bool,
    ) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO web_push_deliveries(
                    delivery_id, subscription_id, category, title, body, status, http_status, error, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (delivery_id, subscription_id, category, title, body, status, http_status, error, created_at),
            )
            if status in ("sent", "dry_run"):
                conn.execute(
                    "UPDATE web_push_subscriptions SET last_sent_at = ?, last_error = '', failure_count = 0, updated_at = ? WHERE subscription_id = ?",
                    (created_at, created_at, subscription_id),
                )
            elif disable_subscription:
                conn.execute(
                    "UPDATE web_push_subscriptions SET enabled = 0, last_error = ?, failure_count = failure_count + 1, updated_at = ? WHERE subscription_id = ?",
                    (error, created_at, subscription_id),
                )
            else:
                conn.execute(
                    "UPDATE web_push_subscriptions SET last_error = ?, failure_count = failure_count + 1, updated_at = ? WHERE subscription_id = ?",
                    (error, created_at, subscription_id),
                )

    @staticmethod
    def _serialize_wake(row: sqlite3.Row) -> dict[str, Any]:
        try:
            meta = json.loads(row["metadata_json"] or "{}")
        except ValueError:
            meta = {}
        return {
            "wake_id": str(row["wake_id"]),
            "source": str(row["source"]),
            "title": str(row["title"]),
            "body": str(row["body"]),
            "priority": str(row["priority"]),
            "session_id": str(row["session_id"]) if row["session_id"] else None,
            "run_id": str(row["run_id"]) if row["run_id"] else None,
            "metadata": meta if isinstance(meta, dict) else {},
            "status": str(row["status"]),
            "push_sent_count": int(row["push_sent_count"] or 0),
            "created_at": float(row["created_at"]),
        }

    def record_wake(
        self,
        *,
        source: str,
        title: str,
        body: str = "",
        priority: str = "normal",
        session_id: str | None = None,
        run_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        status: str = "received",
        push_sent_count: int = 0,
    ) -> dict[str, Any]:
        clean_source = (source or "").strip()[:80]
        clean_title = (title or "").strip()[:200]
        clean_body = (body or "").strip()[:2000]
        if not clean_source:
            raise ValueError("Wake source is required.")
        if not clean_title:
            raise ValueError("Wake title is required.")
        prio = (priority or "normal").strip().lower()
        if prio not in VALID_PRIORITIES:
            prio = "normal"
        wake_id = f"wake_{uuid.uuid4().hex[:12]}"
        now = time.time()
        meta_json = json.dumps(dict(metadata or {}), default=str)[:4000]
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO inbound_wakes(
                    wake_id, source, title, body, priority, session_id, run_id,
                    metadata_json, status, push_sent_count, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (wake_id, clean_source, clean_title, clean_body, prio, session_id, run_id, meta_json, status, int(push_sent_count), now),
            )
            row = conn.execute("SELECT * FROM inbound_wakes WHERE wake_id = ?", (wake_id,)).fetchone()
            return self._serialize_wake(row)

    def update_wake(
        self,
        wake_id: str,
        *,
        status: str | None = None,
        run_id: str | None = None,
        session_id: str | None = None,
        push_sent_count: int | None = None,
    ) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM inbound_wakes WHERE wake_id = ?", (wake_id,)).fetchone()
            if row is None:
                return None
            new_status = str(row["status"]) if status is None else status
            new_run = row["run_id"] if run_id is None else run_id
            new_sid = row["session_id"] if session_id is None else session_id
            new_push = int(row["push_sent_count"]) if push_sent_count is None else int(push_sent_count)
            conn.execute(
                "UPDATE inbound_wakes SET status = ?, run_id = ?, session_id = ?, push_sent_count = ? WHERE wake_id = ?",
                (new_status, new_run, new_sid, new_push, wake_id),
            )
            updated = conn.execute("SELECT * FROM inbound_wakes WHERE wake_id = ?", (wake_id,)).fetchone()
            return self._serialize_wake(updated)

    def get_wake(self, wake_id: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM inbound_wakes WHERE wake_id = ?", (wake_id,)).fetchone()
            return self._serialize_wake(row) if row is not None else None

    def list_wakes(
        self,
        *,
        source: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        lim = max(1, min(int(limit), 200))
        clauses: list[str] = []
        params: list[Any] = []
        if source:
            clauses.append("source = ?")
            params.append(source.strip())
        if status:
            clauses.append("status = ?")
            params.append(status.strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(lim)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM inbound_wakes {where} ORDER BY created_at DESC LIMIT ?",
                params,
            ).fetchall()
            return [self._serialize_wake(r) for r in rows]

    def delete_wake(self, wake_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM inbound_wakes WHERE wake_id = ?", (wake_id,))
            return cur.rowcount > 0

    def status_snapshot(self) -> dict[str, Any]:
        vapid = self.get_vapid_public_key()
        subs = self.list_subscriptions()
        enabled_count = sum(1 for s in subs if s["enabled"])
        return {
            "vapid_public_key": vapid["public_key"],
            "subject": vapid["subject"],
            "vapid_created_at": vapid["created_at"],
            "subscription_count": len(subs),
            "enabled_count": enabled_count,
            "supported_categories": sorted(VALID_CATEGORIES),
            "recent_deliveries": self.list_deliveries(limit=10),
            "recent_wakes": self.list_wakes(limit=10),
        }


__all__ = [
    "DEFAULT_CATEGORIES",
    "VALID_CATEGORIES",
    "VALID_PRIORITIES",
    "VALID_URGENCIES",
    "WebPushService",
    "build_vapid_headers",
    "encrypt_web_push_payload",
    "generate_vapid_keypair",
    "validate_push_endpoint",
    "validate_push_keys",
]
