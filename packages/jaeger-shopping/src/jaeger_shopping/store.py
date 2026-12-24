"""Embedded SQLite WAL price watchlist and purchase/order ledger (strictly advisory, fail-closed)."""

from __future__ import annotations

import calendar
import sqlite3
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Self

AUTO_PURCHASE_ENABLED: bool = False

_VALID_ORDER_STATUSES = frozenset({"ordered", "shipped", "delivered", "returned", "cancelled"})


class AutoPurchaseForbiddenError(PermissionError):
    """Raised whenever autonomous checkout or auto-purchasing is attempted."""


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _normalize_date(value: str | date | datetime) -> str:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    if len(text) == 10:
        date.fromisoformat(text)
        return text
    return datetime.fromisoformat(text).date().isoformat()


def _normalize_timestamp(value: str | datetime | None) -> str:
    if value is None:
        return _utc_now_iso()
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return dt.astimezone(UTC).isoformat()
    text = str(value).strip()
    if len(text) == 10:
        d = date.fromisoformat(text)
        return datetime(d.year, d.month, d.day, tzinfo=UTC).isoformat()
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def _add_months(base: date, months: int) -> date:
    total_months = (base.year * 12 + (base.month - 1)) + months
    year, zero_month = divmod(total_months, 12)
    month = zero_month + 1
    day = min(base.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


@dataclass(slots=True)
class WatchItem:
    item_id: str
    name: str
    merchant: str
    url: str
    sku: str
    target_price_cents: int
    currency: str = "USD"
    active: bool = True
    notes: str = ""
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PriceSnapshot:
    snapshot_id: str
    item_id: str
    price_cents: int
    currency: str
    in_stock: bool
    observed_at: str
    source: str = "manual"
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class OrderRecord:
    order_id: str
    merchant: str
    order_number: str
    item_name: str
    quantity: int
    total_cents: int
    currency: str
    purchased_at: str
    delivered_at: str | None
    return_window_days: int
    return_deadline: str | None
    warranty_months: int
    warranty_expires_at: str | None
    status: str = "ordered"
    receipt_ref: str = ""
    notes: str = ""
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PurchaseRecommendation:
    rec_id: str
    item_id: str
    recommended_price_cents: int
    target_price_cents: int
    reason: str
    status: str = "advisory_pending_owner"
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ShoppingStore:
    """Thread-safe SQLite WAL store for price watchlists, snapshots, and order warranty/return tracking."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            resolved = Path.home() / ".jaeger" / "shopping" / "shopping.db"
            resolved.parent.mkdir(parents=True, exist_ok=True)
            self._db_path = str(resolved)
        elif str(db_path) == ":memory:":
            self._db_path = ":memory:"
        else:
            resolved = Path(db_path)
            resolved.parent.mkdir(parents=True, exist_ok=True)
            self._db_path = str(resolved)

        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @property
    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode").fetchone()
            return str(row[0]).lower() if row else ""

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS watchlist_items (
                    item_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    merchant TEXT NOT NULL,
                    url TEXT NOT NULL DEFAULT '',
                    sku TEXT NOT NULL DEFAULT '',
                    target_price_cents INTEGER NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'USD',
                    active INTEGER NOT NULL DEFAULT 1,
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS price_snapshots (
                    snapshot_id TEXT PRIMARY KEY,
                    item_id TEXT NOT NULL REFERENCES watchlist_items(item_id) ON DELETE CASCADE,
                    price_cents INTEGER NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'USD',
                    in_stock INTEGER NOT NULL DEFAULT 1,
                    observed_at TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'manual',
                    notes TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_snapshots_item_time
                    ON price_snapshots(item_id, observed_at);

                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    merchant TEXT NOT NULL,
                    order_number TEXT NOT NULL DEFAULT '',
                    item_name TEXT NOT NULL,
                    quantity INTEGER NOT NULL DEFAULT 1,
                    total_cents INTEGER NOT NULL,
                    currency TEXT NOT NULL DEFAULT 'USD',
                    purchased_at TEXT NOT NULL,
                    delivered_at TEXT,
                    return_window_days INTEGER NOT NULL DEFAULT 30,
                    return_deadline TEXT,
                    warranty_months INTEGER NOT NULL DEFAULT 12,
                    warranty_expires_at TEXT,
                    status TEXT NOT NULL DEFAULT 'ordered',
                    receipt_ref TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_orders_return_deadline ON orders(return_deadline);
                CREATE INDEX IF NOT EXISTS idx_orders_warranty_expires ON orders(warranty_expires_at);

                CREATE TABLE IF NOT EXISTS purchase_recommendations (
                    rec_id TEXT PRIMARY KEY,
                    item_id TEXT NOT NULL REFERENCES watchlist_items(item_id) ON DELETE CASCADE,
                    recommended_price_cents INTEGER NOT NULL,
                    target_price_cents INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'advisory_pending_owner',
                    created_at TEXT NOT NULL
                );
                """
            )
            self._conn.commit()

    # --- Watchlist & Price Snapshots ---

    def add_watch_item(
        self,
        name: str,
        merchant: str,
        target_price_cents: int,
        *,
        url: str = "",
        sku: str = "",
        currency: str = "USD",
        notes: str = "",
        item_id: str | None = None,
    ) -> WatchItem:
        if not name.strip() or not merchant.strip():
            raise ValueError("name and merchant cannot be empty")
        if target_price_cents <= 0:
            raise ValueError("target_price_cents must be positive")
        iid = item_id or f"watch_{uuid.uuid4().hex[:12]}"
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO watchlist_items (
                    item_id, name, merchant, url, sku, target_price_cents,
                    currency, active, notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                """,
                (iid, name.strip(), merchant.strip(), url.strip(), sku.strip(), int(target_price_cents), currency.upper(), notes, now, now),
            )
            self._conn.commit()
        return self.get_watch_item(iid)

    def get_watch_item(self, item_id: str) -> WatchItem:
        with self._lock:
            row = self._conn.execute("SELECT * FROM watchlist_items WHERE item_id = ?", (item_id,)).fetchone()
        if row is None:
            raise KeyError(f"Watchlist item not found: {item_id}")
        return self._row_to_watch_item(row)

    def list_watch_items(self, *, active_only: bool = True) -> list[WatchItem]:
        with self._lock:
            if active_only:
                rows = self._conn.execute(
                    "SELECT * FROM watchlist_items WHERE active = 1 ORDER BY name ASC"
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM watchlist_items ORDER BY name ASC").fetchall()
        return [self._row_to_watch_item(r) for r in rows]

    def update_target_price(self, item_id: str, target_price_cents: int) -> WatchItem:
        if target_price_cents <= 0:
            raise ValueError("target_price_cents must be positive")
        now = _utc_now_iso()
        with self._lock:
            self.get_watch_item(item_id)
            self._conn.execute(
                "UPDATE watchlist_items SET target_price_cents = ?, updated_at = ? WHERE item_id = ?",
                (int(target_price_cents), now, item_id),
            )
            self._conn.commit()
        return self.get_watch_item(item_id)

    def deactivate_watch_item(self, item_id: str) -> WatchItem:
        now = _utc_now_iso()
        with self._lock:
            self.get_watch_item(item_id)
            self._conn.execute(
                "UPDATE watchlist_items SET active = 0, updated_at = ? WHERE item_id = ?",
                (now, item_id),
            )
            self._conn.commit()
        return self.get_watch_item(item_id)

    def record_price_snapshot(
        self,
        item_id: str,
        price_cents: int,
        *,
        observed_at: str | datetime | None = None,
        in_stock: bool = True,
        currency: str | None = None,
        source: str = "manual",
        notes: str = "",
    ) -> PriceSnapshot:
        if price_cents <= 0:
            raise ValueError("price_cents must be positive")
        sid = f"snap_{uuid.uuid4().hex[:12]}"
        obs = _normalize_timestamp(observed_at)
        with self._lock:
            item = self.get_watch_item(item_id)
            curr = (currency or item.currency).upper()
            self._conn.execute(
                """
                INSERT INTO price_snapshots (
                    snapshot_id, item_id, price_cents, currency, in_stock,
                    observed_at, source, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (sid, item_id, int(price_cents), curr, 1 if in_stock else 0, obs, source.strip(), notes),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM price_snapshots WHERE snapshot_id = ?", (sid,)).fetchone()
        return self._row_to_snapshot(row)

    def list_price_snapshots(self, item_id: str, *, limit: int | None = None) -> list[PriceSnapshot]:
        with self._lock:
            if limit is not None:
                rows = self._conn.execute(
                    """
                    SELECT * FROM (
                        SELECT * FROM price_snapshots WHERE item_id = ?
                        ORDER BY observed_at DESC, snapshot_id DESC LIMIT ?
                    ) ORDER BY observed_at ASC, snapshot_id ASC
                    """,
                    (item_id, int(limit)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM price_snapshots WHERE item_id = ? ORDER BY observed_at ASC, snapshot_id ASC",
                    (item_id,),
                ).fetchall()
        return [self._row_to_snapshot(r) for r in rows]

    # --- Orders, Return Deadlines & Warranties ---

    def record_order(
        self,
        merchant: str,
        item_name: str,
        total_cents: int,
        purchased_at: str | date,
        *,
        order_number: str = "",
        quantity: int = 1,
        currency: str = "USD",
        delivered_at: str | date | None = None,
        return_window_days: int = 30,
        return_deadline: str | date | None = None,
        warranty_months: int = 12,
        warranty_expires_at: str | date | None = None,
        status: str = "ordered",
        receipt_ref: str = "",
        notes: str = "",
        order_id: str | None = None,
    ) -> OrderRecord:
        if not merchant.strip() or not item_name.strip():
            raise ValueError("merchant and item_name cannot be empty")
        if total_cents < 0 or quantity <= 0:
            raise ValueError("total_cents must be >= 0 and quantity must be > 0")
        st = status.strip().lower()
        if st not in _VALID_ORDER_STATUSES:
            raise ValueError(f"Unsupported order status: {status!r}")

        purch_iso = _normalize_date(purchased_at)
        deliv_iso = _normalize_date(delivered_at) if delivered_at is not None else None

        if return_deadline is not None:
            ret_iso: str | None = _normalize_date(return_deadline)
        elif return_window_days > 0:
            anchor = date.fromisoformat(deliv_iso or purch_iso)
            ret_iso = (anchor + timedelta(days=int(return_window_days))).isoformat()
        else:
            ret_iso = None

        if warranty_expires_at is not None:
            war_iso: str | None = _normalize_date(warranty_expires_at)
        elif warranty_months > 0:
            war_iso = _add_months(date.fromisoformat(purch_iso), int(warranty_months)).isoformat()
        else:
            war_iso = None

        oid = order_id or f"ord_{uuid.uuid4().hex[:12]}"
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO orders (
                    order_id, merchant, order_number, item_name, quantity, total_cents,
                    currency, purchased_at, delivered_at, return_window_days, return_deadline,
                    warranty_months, warranty_expires_at, status, receipt_ref, notes,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    oid, merchant.strip(), order_number.strip(), item_name.strip(), int(quantity),
                    int(total_cents), currency.upper(), purch_iso, deliv_iso, int(return_window_days),
                    ret_iso, int(warranty_months), war_iso, st, receipt_ref.strip(), notes, now, now,
                ),
            )
            self._conn.commit()
        return self.get_order(oid)

    def get_order(self, order_id: str) -> OrderRecord:
        with self._lock:
            row = self._conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        if row is None:
            raise KeyError(f"Order not found: {order_id}")
        return OrderRecord(**dict(row))

    def list_orders(self, *, status: str | None = None, merchant: str | None = None) -> list[OrderRecord]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            st = status.strip().lower()
            if st not in _VALID_ORDER_STATUSES:
                raise ValueError(f"Unsupported order status: {status!r}")
            clauses.append("status = ?")
            params.append(st)
        if merchant:
            clauses.append("LOWER(merchant) = LOWER(?)")
            params.append(merchant.strip())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM orders {where} ORDER BY purchased_at DESC, order_id ASC",
                params,
            ).fetchall()
        return [OrderRecord(**dict(r)) for r in rows]

    def update_order_status(
        self,
        order_id: str,
        status: str,
        *,
        delivered_at: str | date | None = None,
    ) -> OrderRecord:
        st = status.strip().lower()
        if st not in _VALID_ORDER_STATUSES:
            raise ValueError(f"Unsupported order status: {status!r}")
        now = _utc_now_iso()
        with self._lock:
            order = self.get_order(order_id)
            deliv = _normalize_date(delivered_at) if delivered_at is not None else order.delivered_at
            ret_deadline = order.return_deadline
            if delivered_at is not None and order.return_window_days > 0:
                ret_deadline = (date.fromisoformat(deliv) + timedelta(days=order.return_window_days)).isoformat()
            self._conn.execute(
                """
                UPDATE orders
                SET status = ?, delivered_at = ?, return_deadline = ?, updated_at = ?
                WHERE order_id = ?
                """,
                (st, deliv, ret_deadline, now, order_id),
            )
            self._conn.commit()
        return self.get_order(order_id)

    # --- Advisory Recommendations & Fail-Closed Guard ---

    def create_purchase_recommendation(
        self,
        item_id: str,
        recommended_price_cents: int,
        reason: str,
    ) -> PurchaseRecommendation:
        rid = f"rec_{uuid.uuid4().hex[:12]}"
        now = _utc_now_iso()
        with self._lock:
            item = self.get_watch_item(item_id)
            self._conn.execute(
                """
                INSERT INTO purchase_recommendations (
                    rec_id, item_id, recommended_price_cents, target_price_cents, reason, status, created_at
                ) VALUES (?, ?, ?, ?, ?, 'advisory_pending_owner', ?)
                """,
                (rid, item_id, int(recommended_price_cents), item.target_price_cents, reason.strip(), now),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM purchase_recommendations WHERE rec_id = ?", (rid,)
            ).fetchone()
        return PurchaseRecommendation(**dict(row))

    def execute_auto_purchase(self, *_: Any, **__: Any) -> None:
        """Fail-closed guard: jaeger-shopping is strictly advisory and NEVER auto-purchases."""
        raise AutoPurchaseForbiddenError(
            "Autonomous purchasing/checkout is strictly forbidden (AUTO_PURCHASE_ENABLED=False)."
        )

    @staticmethod
    def _row_to_watch_item(row: sqlite3.Row) -> WatchItem:
        data = dict(row)
        data["active"] = bool(data["active"])
        return WatchItem(**data)

    @staticmethod
    def _row_to_snapshot(row: sqlite3.Row) -> PriceSnapshot:
        data = dict(row)
        data["in_stock"] = bool(data["in_stock"])
        return PriceSnapshot(**data)
