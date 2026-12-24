"""Advisory price-drop monitor, price history statistics, and return/warranty deadline tracker."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from .store import AUTO_PURCHASE_ENABLED, ShoppingStore


def _parse_date(value: str | date | None) -> date:
    if value is None:
        return date.today()
    if isinstance(value, date):
        return value
    return date.fromisoformat(value.strip()[:10])


@dataclass(slots=True)
class PriceAlert:
    item_id: str
    item_name: str
    merchant: str
    alert_types: list[str]  # subset of ["target_reached", "all_time_low", "significant_drop"]
    current_price_cents: int
    target_price_cents: int
    previous_price_cents: int | None
    historical_low_cents: int
    historical_high_cents: int
    savings_vs_target_cents: int
    drop_pct: float
    observed_at: str
    advisory_only: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PriceStats:
    item_id: str
    item_name: str
    snapshot_count: int
    latest_price_cents: int | None
    min_price_cents: int | None
    max_price_cents: int | None
    avg_price_cents: float | None
    target_price_cents: int
    at_or_below_target: bool
    trend: str  # "falling" | "rising" | "flat" | "insufficient_data"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class DeadlineAlert:
    kind: str  # "return_deadline" | "warranty_expiration"
    order_id: str
    order_number: str
    merchant: str
    item_name: str
    deadline_date: str
    days_remaining: int
    severity: str  # "expired" | "urgent" | "upcoming"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ShoppingMonitor:
    """Strictly read-only / advisory monitor over a ShoppingStore (never triggers purchases)."""

    def __init__(self, store: ShoppingStore) -> None:
        self._store = store

    def check_price_drops(
        self,
        *,
        min_drop_pct: float = 0.05,
        require_in_stock: bool = True,
    ) -> list[PriceAlert]:
        alerts: list[PriceAlert] = []
        for item in self._store.list_watch_items(active_only=True):
            snapshots = self._store.list_price_snapshots(item.item_id)
            if not snapshots:
                continue
            latest = snapshots[-1]
            if require_in_stock and not latest.in_stock:
                continue

            prices = [snap.price_cents for snap in snapshots]
            prev_price = snapshots[-2].price_cents if len(snapshots) >= 2 else None
            prior_min = min(prices[:-1]) if len(prices) >= 2 else None
            hist_low = min(prices)
            hist_high = max(prices)

            reasons: list[str] = []
            if latest.price_cents <= item.target_price_cents:
                reasons.append("target_reached")
            if prior_min is not None and latest.price_cents < prior_min:
                reasons.append("all_time_low")

            drop_pct = 0.0
            if prev_price is not None and prev_price > 0:
                drop_pct = round((prev_price - latest.price_cents) / prev_price, 4)
                if drop_pct >= min_drop_pct:
                    reasons.append("significant_drop")

            if reasons:
                alerts.append(
                    PriceAlert(
                        item_id=item.item_id,
                        item_name=item.name,
                        merchant=item.merchant,
                        alert_types=reasons,
                        current_price_cents=latest.price_cents,
                        target_price_cents=item.target_price_cents,
                        previous_price_cents=prev_price,
                        historical_low_cents=hist_low,
                        historical_high_cents=hist_high,
                        savings_vs_target_cents=item.target_price_cents - latest.price_cents,
                        drop_pct=max(0.0, drop_pct),
                        observed_at=latest.observed_at,
                        advisory_only=True,
                    )
                )

        return sorted(
            alerts,
            key=lambda a: (0 if "target_reached" in a.alert_types else 1, -a.drop_pct, a.current_price_cents),
        )

    def price_history_stats(self, item_id: str) -> PriceStats:
        item = self._store.get_watch_item(item_id)
        snapshots = self._store.list_price_snapshots(item_id)
        if not snapshots:
            return PriceStats(
                item_id=item.item_id,
                item_name=item.name,
                snapshot_count=0,
                latest_price_cents=None,
                min_price_cents=None,
                max_price_cents=None,
                avg_price_cents=None,
                target_price_cents=item.target_price_cents,
                at_or_below_target=False,
                trend="insufficient_data",
            )

        prices = [s.price_cents for s in snapshots]
        latest = prices[-1]
        if len(prices) < 2:
            trend = "insufficient_data"
        elif latest < prices[-2]:
            trend = "falling"
        elif latest > prices[-2]:
            trend = "rising"
        else:
            trend = "flat"

        return PriceStats(
            item_id=item.item_id,
            item_name=item.name,
            snapshot_count=len(prices),
            latest_price_cents=latest,
            min_price_cents=min(prices),
            max_price_cents=max(prices),
            avg_price_cents=round(sum(prices) / len(prices), 2),
            target_price_cents=item.target_price_cents,
            at_or_below_target=latest <= item.target_price_cents,
            trend=trend,
        )

    def return_deadline_alerts(
        self,
        *,
        as_of: str | date | None = None,
        horizon_days: int = 10,
        include_expired: bool = False,
    ) -> list[DeadlineAlert]:
        today = _parse_date(as_of)
        alerts: list[DeadlineAlert] = []
        for order in self._store.list_orders():
            if order.status in {"returned", "cancelled"} or not order.return_deadline:
                continue
            deadline = _parse_date(order.return_deadline)
            days_left = (deadline - today).days
            if days_left < 0 and not include_expired:
                continue
            if days_left <= horizon_days:
                severity = "expired" if days_left < 0 else ("urgent" if days_left <= 3 else "upcoming")
                alerts.append(
                    DeadlineAlert(
                        kind="return_deadline",
                        order_id=order.order_id,
                        order_number=order.order_number,
                        merchant=order.merchant,
                        item_name=order.item_name,
                        deadline_date=deadline.isoformat(),
                        days_remaining=days_left,
                        severity=severity,
                    )
                )
        return sorted(alerts, key=lambda a: (a.days_remaining, a.order_id))

    def warranty_alerts(
        self,
        *,
        as_of: str | date | None = None,
        horizon_days: int = 30,
        include_expired: bool = False,
    ) -> list[DeadlineAlert]:
        today = _parse_date(as_of)
        alerts: list[DeadlineAlert] = []
        for order in self._store.list_orders():
            if order.status in {"returned", "cancelled"} or not order.warranty_expires_at:
                continue
            expires = _parse_date(order.warranty_expires_at)
            days_left = (expires - today).days
            if days_left < 0 and not include_expired:
                continue
            if days_left <= horizon_days:
                severity = "expired" if days_left < 0 else ("urgent" if days_left <= 7 else "upcoming")
                alerts.append(
                    DeadlineAlert(
                        kind="warranty_expiration",
                        order_id=order.order_id,
                        order_number=order.order_number,
                        merchant=order.merchant,
                        item_name=order.item_name,
                        deadline_date=expires.isoformat(),
                        days_remaining=days_left,
                        severity=severity,
                    )
                )
        return sorted(alerts, key=lambda a: (a.days_remaining, a.order_id))

    def advisory_digest(self, *, as_of: str | date | None = None) -> dict[str, Any]:
        return {
            "advisory_only": True,
            "auto_purchase_enabled": AUTO_PURCHASE_ENABLED,
            "price_alerts": [alert.to_dict() for alert in self.check_price_drops()],
            "return_deadlines": [alert.to_dict() for alert in self.return_deadline_alerts(as_of=as_of)],
            "warranty_alerts": [alert.to_dict() for alert in self.warranty_alerts(as_of=as_of)],
        }
