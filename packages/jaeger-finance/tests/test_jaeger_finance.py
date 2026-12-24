"""Comprehensive tests for jaeger-finance (SQLite WAL ledger, analyzer, and fail-closed gates)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from jaeger_finance import (
    AUTO_SPEND_ENABLED,
    ApprovalRequiredError,
    AutoSpendForbiddenError,
    FinanceAnalyzer,
    FinanceStore,
)


def test_wal_mode_and_persistence(tmp_path: Path) -> None:
    db_file = tmp_path / "finance.db"
    with FinanceStore(db_file) as store:
        assert store.journal_mode == "wal"
        acct = store.create_account("Primary Checking", "checking", balance_cents=500_000, institution="Local Bank")
        store.record_transaction(acct.account_id, "Corner Market", "groceries", 4500, "2026-05-03")
        store.record_transaction(acct.account_id, "Payroll", "income", 250_000, "2026-05-05", direction="credit")
        assert store.get_account(acct.account_id).balance_cents == 500_000 - 4500 + 250_000

    with FinanceStore(db_file) as reopened:
        accounts = reopened.list_accounts()
        assert len(accounts) == 1
        assert accounts[0].balance_cents == 745_500
        assert len(reopened.list_transactions()) == 2


def test_fail_closed_approval_and_no_auto_spend(tmp_path: Path) -> None:
    assert AUTO_SPEND_ENABLED is False
    with FinanceStore(tmp_path / "approval.db") as store:
        acct = store.create_account("Checking", balance_cents=100_000)
        bill = store.add_bill("Electric", "City Power", "utilities", 12_000, "2026-05-20")

        # Direct mutations fail closed without owner_approved=True
        with pytest.raises(ApprovalRequiredError):
            store.set_budget("groceries", "2026-05", 60_000)
        with pytest.raises(ApprovalRequiredError):
            store.mark_bill_paid(bill.bill_id)

        # Auto-spending is strictly forbidden
        with pytest.raises(AutoSpendForbiddenError):
            store.execute_external_payment(acct.account_id, 5000, "External Payee")

        # Proposal lifecycle: pending -> cannot apply -> rejected -> cannot apply
        p_rej = store.propose_mutation(
            "set_budget",
            {"category": "dining", "month": "2026-05", "limit_cents": 25_000},
            reason="Suggested cap",
        )
        with pytest.raises(ApprovalRequiredError):
            store.apply_mutation(p_rej.proposal_id)
        store.reject_mutation(p_rej.proposal_id, approver="owner")
        with pytest.raises(ApprovalRequiredError):
            store.apply_mutation(p_rej.proposal_id)

        # Approved proposal applies cleanly once and cannot be re-applied
        p_ok = store.propose_mutation(
            "set_budget",
            {"category": "groceries", "month": "2026-05", "limit_cents": 50_000},
            reason="Monthly grocery plan",
        )
        store.approve_mutation(p_ok.proposal_id, approver="owner")
        applied = store.apply_mutation(p_ok.proposal_id)
        assert applied["result"]["limit_cents"] == 50_000
        assert store.get_proposal(p_ok.proposal_id).status == "applied"
        with pytest.raises(ApprovalRequiredError):
            store.apply_mutation(p_ok.proposal_id)

        # Mark bill paid via approved proposal
        p_bill = store.propose_mutation("mark_bill_paid", {"bill_id": bill.bill_id}, reason="Owner paid")
        store.approve_mutation(p_bill.proposal_id)
        store.apply_mutation(p_bill.proposal_id)
        assert store.get_bill(bill.bill_id).status == "paid"


def test_monthly_budget_status(tmp_path: Path) -> None:
    with FinanceStore(tmp_path / "budgets.db") as store:
        acct = store.create_account("Card", "credit")
        store.set_budget("groceries", "2026-05", 50_000, owner_approved=True)
        store.set_budget("dining", "2026-05", 20_000, owner_approved=True)
        store.set_budget("transit", "2026-05", 10_000, owner_approved=True)

        store.record_transaction(acct.account_id, "FreshMart", "groceries", 42_000, "2026-05-04")
        store.record_transaction(acct.account_id, "Bistro", "dining", 24_000, "2026-05-08")
        store.record_transaction(acct.account_id, "Metro", "transit", 4_000, "2026-05-10")
        # Out-of-month transaction should be ignored for 2026-05
        store.record_transaction(acct.account_id, "Metro", "transit", 9_000, "2026-04-28")

        analyzer = FinanceAnalyzer(store)
        statuses = {item.category: item for item in analyzer.monthly_budget_status("2026-05")}
        assert statuses["groceries"].status == "warning"
        assert statuses["groceries"].utilization_pct == 84.0
        assert statuses["dining"].status == "exceeded"
        assert statuses["dining"].remaining_cents == -4_000
        assert statuses["transit"].status == "ok"


def test_recurring_subscription_detection_and_bill_alerts(tmp_path: Path) -> None:
    with FinanceStore(tmp_path / "subs.db") as store:
        acct = store.create_account("Checking")
        # Monthly cloud subscription (~30 days, slight price variance within 5%)
        for dt, amt in [
            ("2026-02-01", 1999),
            ("2026-03-03", 1999),
            ("2026-04-02", 2049),
            ("2026-05-02", 1999),
        ]:
            store.record_transaction(acct.account_id, "CloudHost", "software", amt, dt)

        # Irregular merchant should NOT be detected as recurring
        for dt, amt in [("2026-02-02", 5000), ("2026-02-05", 18000), ("2026-04-29", 3200)]:
            store.record_transaction(acct.account_id, "Hardware Depot", "home", amt, dt)

        # Explicit bills: one overdue, one urgent, one far out
        store.add_bill("Water Utility", "Metro Water", "utilities", 6500, "2026-05-25")
        store.add_bill("Internet", "FiberNet", "utilities", 8000, "2026-05-30")
        store.add_bill("Annual Domain", "Registrar", "software", 1500, "2026-08-01")

        analyzer = FinanceAnalyzer(store)
        subs = analyzer.detect_recurring_subscriptions()
        assert len(subs) == 1
        assert subs[0].merchant == "CloudHost"
        assert subs[0].cadence_label == "monthly"
        assert subs[0].occurrences == 4
        assert subs[0].next_expected_at == "2026-06-01"

        alerts = analyzer.upcoming_bill_alerts(as_of="2026-05-28", horizon_days=10)
        by_merchant = {a.merchant: a for a in alerts}
        assert by_merchant["Metro Water"].severity == "overdue"
        assert by_merchant["FiberNet"].severity == "urgent"
        assert by_merchant["CloudHost"].source == "inferred_subscription"
        assert by_merchant["CloudHost"].severity == "upcoming"
        assert "Registrar" not in by_merchant


def test_spend_anomaly_detection_and_advisory_summary(tmp_path: Path) -> None:
    with FinanceStore(tmp_path / "anomalies.db") as store:
        acct = store.create_account("Card", "credit")
        # Baseline dining transactions around $20-$28 plus one huge $450 outlier
        for idx, amt in enumerate([2100, 2400, 2300, 2600, 2200, 2500], start=1):
            store.record_transaction(acct.account_id, f"Cafe {idx}", "dining", amt, f"2026-05-0{idx}")
        outlier = store.record_transaction(acct.account_id, "Luxury Banquet", "dining", 45_000, "2026-05-15")

        # Constant-baseline category with a 5x spike (tests zero-stdev fallback)
        for day in ("2026-05-01", "2026-05-04", "2026-05-08", "2026-05-11"):
            store.record_transaction(acct.account_id, "City Parking", "parking", 1000, day)
        park_spike = store.record_transaction(acct.account_id, "Airport Garage", "parking", 6000, "2026-05-16")

        analyzer = FinanceAnalyzer(store)
        anomalies = analyzer.detect_spend_anomalies(as_of="2026-05-20")
        flagged_ids = {a.tx_id for a in anomalies}
        assert outlier.tx_id in flagged_ids
        assert park_spike.tx_id in flagged_ids
        assert len(flagged_ids) == 2

        summary = analyzer.advisory_summary("2026-05", as_of="2026-05-20")
        assert summary["advisory_only"] is True
        assert summary["auto_spend_enabled"] is False
        assert len(summary["spend_anomalies"]) == 2


def test_package_layering_isolation() -> None:
    forbidden = {"jaeger_ai", "jaeger_agent", "jaeger_os", "jaeger_gateway"}
    src_root = Path(__file__).resolve().parents[1] / "src"
    for py_file in sorted(src_root.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                imported.add(node.module.split(".")[0])
        assert not (imported & forbidden), f"{py_file} has forbidden imports: {imported & forbidden}"
