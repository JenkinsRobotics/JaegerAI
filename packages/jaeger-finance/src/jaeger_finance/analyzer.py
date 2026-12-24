"""Read-only advisory financial analyzer: budgets, recurring subscriptions, bill alerts, and spend anomalies."""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from typing import Any

from .store import AUTO_SPEND_ENABLED, FinanceStore, Transaction

_KNOWN_CADENCES: tuple[tuple[str, int, int], ...] = (
    ("weekly", 7, 2),
    ("biweekly", 14, 3),
    ("monthly", 30, 4),
    ("quarterly", 91, 7),
    ("annual", 365, 10),
)


def _parse_date(value: str | date | None) -> date:
    if value is None:
        return date.today()
    if isinstance(value, date):
        return value
    return date.fromisoformat(value.strip()[:10])


def _month_bounds(month: str) -> tuple[str, str]:
    year, mon = int(month[:4]), int(month[5:7])
    start = date(year, mon, 1)
    next_month = date(year + 1, 1, 1) if mon == 12 else date(year, mon + 1, 1)
    end = next_month - timedelta(days=1)
    return start.isoformat(), end.isoformat()


def _label_cadence(median_days: float) -> str:
    for label, nominal, tol in _KNOWN_CADENCES:
        if abs(median_days - nominal) <= tol:
            return label
    return f"every_{round(median_days)}d"


@dataclass(slots=True)
class BudgetStatus:
    category: str
    month: str
    limit_cents: int
    spent_cents: int
    remaining_cents: int
    utilization_pct: float
    status: str  # "ok" | "warning" | "exceeded"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class RecurringSubscription:
    merchant: str
    category: str
    average_amount_cents: int
    cadence_days: int
    cadence_label: str
    occurrences: int
    last_charged_at: str
    next_expected_at: str
    confidence: float
    tx_ids: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class BillAlert:
    source: str  # "bill" | "inferred_subscription"
    reference_id: str
    name: str
    merchant: str
    category: str
    amount_cents: int
    due_date: str
    days_until_due: int
    severity: str  # "overdue" | "urgent" | "upcoming"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SpendAnomaly:
    tx_id: str
    merchant: str
    category: str
    amount_cents: int
    baseline_mean_cents: float
    baseline_std_cents: float
    z_score: float
    occurred_at: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class FinanceAnalyzer:
    """Strictly read-only advisory analytics over a FinanceStore."""

    def __init__(self, store: FinanceStore) -> None:
        self._store = store

    def monthly_budget_status(
        self,
        month: str,
        *,
        warning_threshold_pct: float = 80.0,
    ) -> list[BudgetStatus]:
        start, end = _month_bounds(month)
        debits = self._store.list_transactions(direction="debit", start_date=start, end_date=end)
        spend_by_cat: dict[str, int] = defaultdict(int)
        for tx in debits:
            spend_by_cat[tx.category] += tx.amount_cents

        statuses: list[BudgetStatus] = []
        for budget in self._store.list_budgets(month=month):
            spent = spend_by_cat.get(budget.category, 0)
            remaining = budget.limit_cents - spent
            if budget.limit_cents > 0:
                util = round((spent / budget.limit_cents) * 100.0, 2)
            else:
                util = 100.0 if spent > 0 else 0.0
            if spent > budget.limit_cents:
                state = "exceeded"
            elif util >= warning_threshold_pct:
                state = "warning"
            else:
                state = "ok"
            statuses.append(
                BudgetStatus(
                    category=budget.category,
                    month=budget.month,
                    limit_cents=budget.limit_cents,
                    spent_cents=spent,
                    remaining_cents=remaining,
                    utilization_pct=util,
                    status=state,
                )
            )
        return statuses

    def detect_recurring_subscriptions(
        self,
        *,
        min_occurrences: int = 3,
        amount_tolerance_pct: float = 0.05,
        interval_tolerance_days: int = 4,
    ) -> list[RecurringSubscription]:
        """Cluster debit transactions by merchant, amount similarity, and charge interval."""
        debits = self._store.list_transactions(direction="debit")
        by_merchant: dict[str, list[Transaction]] = defaultdict(list)
        for tx in debits:
            by_merchant[tx.merchant.strip().lower()].append(tx)

        detected: list[RecurringSubscription] = []
        for _, txs in sorted(by_merchant.items()):
            if len(txs) < min_occurrences:
                continue
            clusters: list[list[Transaction]] = []
            for tx in sorted(txs, key=lambda item: item.amount_cents):
                placed = False
                for cluster in clusters:
                    mean_amt = sum(c.amount_cents for c in cluster) / len(cluster)
                    if mean_amt > 0 and abs(tx.amount_cents - mean_amt) / mean_amt <= amount_tolerance_pct:
                        cluster.append(tx)
                        placed = True
                        break
                if not placed:
                    clusters.append([tx])

            for cluster in clusters:
                if len(cluster) < min_occurrences:
                    continue
                ordered = sorted(cluster, key=lambda item: item.occurred_at)
                dates = [_parse_date(tx.occurred_at) for tx in ordered]
                intervals = [(dates[i] - dates[i - 1]).days for i in range(1, len(dates))]
                if not intervals or any(gap <= 0 for gap in intervals):
                    continue
                med_gap = statistics.median(intervals)
                max_dev = max(abs(gap - med_gap) for gap in intervals)
                if max_dev > interval_tolerance_days:
                    continue

                avg_amt = round(sum(tx.amount_cents for tx in ordered) / len(ordered))
                cadence_days = max(1, round(med_gap))
                last_dt = dates[-1]
                next_dt = last_dt + timedelta(days=cadence_days)
                interval_score = max(0.0, 1.0 - (max_dev / max(interval_tolerance_days + 1, 1)))
                count_bonus = min(1.0, len(ordered) / max(min_occurrences + 2, 1))
                confidence = round(0.5 * interval_score + 0.5 * count_bonus, 3)

                detected.append(
                    RecurringSubscription(
                        merchant=ordered[-1].merchant,
                        category=ordered[-1].category,
                        average_amount_cents=avg_amt,
                        cadence_days=cadence_days,
                        cadence_label=_label_cadence(med_gap),
                        occurrences=len(ordered),
                        last_charged_at=last_dt.isoformat(),
                        next_expected_at=next_dt.isoformat(),
                        confidence=confidence,
                        tx_ids=[tx.tx_id for tx in ordered],
                    )
                )

        return sorted(detected, key=lambda sub: (sub.next_expected_at, sub.merchant.lower()))

    def upcoming_bill_alerts(
        self,
        *,
        as_of: str | date | None = None,
        horizon_days: int = 14,
        include_inferred_subscriptions: bool = True,
    ) -> list[BillAlert]:
        today = _parse_date(as_of)
        alerts: list[BillAlert] = []
        covered_merchants: set[str] = set()

        for bill in self._store.list_bills(status="unpaid"):
            due = _parse_date(bill.due_date)
            delta = (due - today).days
            if delta <= horizon_days:
                severity = "overdue" if delta < 0 else ("urgent" if delta <= 3 else "upcoming")
                alerts.append(
                    BillAlert(
                        source="bill",
                        reference_id=bill.bill_id,
                        name=bill.name,
                        merchant=bill.merchant,
                        category=bill.category,
                        amount_cents=bill.amount_cents,
                        due_date=due.isoformat(),
                        days_until_due=delta,
                        severity=severity,
                    )
                )
                covered_merchants.add(bill.merchant.strip().lower())

        if include_inferred_subscriptions:
            for sub in self.detect_recurring_subscriptions():
                if sub.merchant.strip().lower() in covered_merchants:
                    continue
                expected = _parse_date(sub.next_expected_at)
                delta = (expected - today).days
                if 0 <= delta <= horizon_days:
                    severity = "urgent" if delta <= 3 else "upcoming"
                    alerts.append(
                        BillAlert(
                            source="inferred_subscription",
                            reference_id=sub.tx_ids[-1],
                            name=f"{sub.merchant} ({sub.cadence_label})",
                            merchant=sub.merchant,
                            category=sub.category,
                            amount_cents=sub.average_amount_cents,
                            due_date=expected.isoformat(),
                            days_until_due=delta,
                            severity=severity,
                        )
                    )

        return sorted(alerts, key=lambda item: (item.days_until_due, -item.amount_cents))

    def detect_spend_anomalies(
        self,
        *,
        as_of: str | date | None = None,
        lookback_days: int = 90,
        z_threshold: float = 2.5,
        min_samples: int = 4,
        min_amount_cents: int = 2000,
    ) -> list[SpendAnomaly]:
        """Identify debit transactions significantly above their category's leave-one-out baseline."""
        end_dt = _parse_date(as_of)
        start_dt = end_dt - timedelta(days=lookback_days)
        debits = self._store.list_transactions(
            direction="debit",
            start_date=start_dt.isoformat(),
            end_date=end_dt.isoformat(),
        )
        by_category: dict[str, list[Transaction]] = defaultdict(list)
        for tx in debits:
            by_category[tx.category].append(tx)

        anomalies: list[SpendAnomaly] = []
        for category, txs in sorted(by_category.items()):
            if len(txs) < min_samples:
                continue
            for idx, tx in enumerate(txs):
                if tx.amount_cents < min_amount_cents:
                    continue
                peers = [other.amount_cents for j, other in enumerate(txs) if j != idx]
                mean_val = sum(peers) / len(peers)
                variance = sum((val - mean_val) ** 2 for val in peers) / len(peers)
                std_val = math.sqrt(variance)

                if std_val > 0:
                    z_score = (tx.amount_cents - mean_val) / std_val
                    if z_score >= z_threshold:
                        anomalies.append(
                            SpendAnomaly(
                                tx_id=tx.tx_id,
                                merchant=tx.merchant,
                                category=category,
                                amount_cents=tx.amount_cents,
                                baseline_mean_cents=round(mean_val, 2),
                                baseline_std_cents=round(std_val, 2),
                                z_score=round(z_score, 2),
                                occurred_at=tx.occurred_at,
                                reason=(
                                    f"Amount {tx.amount_cents}c exceeds {category} baseline "
                                    f"mean {mean_val:.0f}c by {z_score:.2f}σ"
                                ),
                            )
                        )
                elif mean_val > 0 and tx.amount_cents >= mean_val * 3.0:
                    ratio = tx.amount_cents / mean_val
                    anomalies.append(
                        SpendAnomaly(
                            tx_id=tx.tx_id,
                            merchant=tx.merchant,
                            category=category,
                            amount_cents=tx.amount_cents,
                            baseline_mean_cents=round(mean_val, 2),
                            baseline_std_cents=0.0,
                            z_score=round(ratio, 2),
                            occurred_at=tx.occurred_at,
                            reason=(
                                f"Amount {tx.amount_cents}c is {ratio:.1f}x the constant "
                                f"{category} baseline of {mean_val:.0f}c"
                            ),
                        )
                    )

        return sorted(anomalies, key=lambda item: (-item.z_score, -item.amount_cents))

    def advisory_summary(self, month: str, *, as_of: str | date | None = None) -> dict[str, Any]:
        accounts = self._store.list_accounts()
        return {
            "advisory_only": True,
            "auto_spend_enabled": AUTO_SPEND_ENABLED,
            "month": month,
            "total_balance_cents": sum(acct.balance_cents for acct in accounts),
            "accounts": [acct.to_dict() for acct in accounts],
            "budgets": [item.to_dict() for item in self.monthly_budget_status(month)],
            "recurring_subscriptions": [sub.to_dict() for sub in self.detect_recurring_subscriptions()],
            "upcoming_bills": [alert.to_dict() for alert in self.upcoming_bill_alerts(as_of=as_of)],
            "spend_anomalies": [anom.to_dict() for anom in self.detect_spend_anomalies(as_of=as_of)],
        }
