"""Tests for `build_life_briefing()` daily/weekly personal life aggregator."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from jaeger_finance import FinanceStore
from jaeger_gateway.life_briefing import build_life_briefing
from jaeger_gateway.runtime_modules.intake_runtime_service import IntakeRuntimeService
from jaeger_memory.intake.readers.base import make_item


class _StubMailSteward:
    def __init__(self, *, enabled: bool, scan_ready: bool, proposed: int = 0) -> None:
        self._enabled = enabled
        self._scan_ready = scan_ready
        self._proposed = proposed

    def readiness(self) -> dict[str, Any]:
        return {
            "enabled": self._enabled,
            "scan_ready": self._scan_ready,
            "execution_mode": "propose_only" if self._enabled else "off",
            "accounts_count": 2 if self._enabled else 0,
            "blocking_reasons": [] if self._scan_ready else ["mail_steward_disabled"],
        }

    def snapshot(self) -> dict[str, Any]:
        return {
            "enabled": self._enabled,
            "execution_mode": "propose_only" if self._enabled else "off",
            "pending_proposals": self._proposed,
            "state": {"last_summary": {"proposed": self._proposed, "scanned": 12}},
        }


@dataclass
class _StubTask:
    item_id: str
    title: str
    state: str

    def to_dict(self) -> dict[str, Any]:
        return {"item_id": self.item_id, "title": self.title, "state": self.state}


class _StubTaskBoard:
    def __init__(self, items: list[_StubTask]) -> None:
        self._items = items

    def list_items(self, *, state: Any = None, limit: int = 50) -> list[_StubTask]:
        return self._items[:limit]


def test_build_life_briefing_combines_all_six_sources_daily_and_weekly(tmp_path: Path) -> None:
    # Seed finance store with an upcoming bill + budget warning
    fin_store = FinanceStore(tmp_path / "finance" / "ledger.db")
    acct = fin_store.create_account("Checking", balance_cents=100000)
    fin_store.set_budget("dining", "2026-05", 10000, owner_approved=True)
    fin_store.record_transaction(acct.account_id, "Bistro", "dining", 9000, "2026-05-03")
    fin_store.add_bill("Fiber Internet", "ISP", "utilities", 7900, "2026-05-12")
    fin_store.add_bill("Annual Insurance", "SafeCo", "insurance", 12000, "2026-05-20")

    # Seed intake store with one commitment + one reply draft
    intake_svc = IntakeRuntimeService(state_dir=tmp_path / "intake", enable_triage=False)
    intake_svc.set_source_enabled("mail:all", True, actor="owner")
    item = make_item(source="mail", source_id="m-10", title="Contract review", text="Please reply by Tuesday.", link="mail://m-10")
    res = intake_svc.store.commit_items(cursor={"n": 1}, items=[item], source="mail", lane="live")
    intake_svc.store.propose_action(res.item_ids[0], "deadline", payload={"summary": "Review vendor contract", "due": "2026-05-12"})
    intake_svc.store.add_draft(res.item_ids[0], channel="mail", recipient="vendor@example.test", body="Looks good.")

    try:
        calendar_calls: list[int] = []

        def _calendar(days: int) -> dict[str, Any]:
            calendar_calls.append(days)
            return {"ok": True, "events": [{"summary": "Design Review", "start": "2026-05-10T10:00:00"}]}

        board = _StubTaskBoard([_StubTask("t-1", "Ship W2-C tests", "working")])
        routines = [{"routine_id": "r-morning", "name": "Morning Health Check", "enabled": True}]

        daily = build_life_briefing(
            horizon="daily",
            as_of="2026-05-10",
            calendar_provider=_calendar,
            mail_steward=_StubMailSteward(enabled=True, scan_ready=True, proposed=3),
            intake_service=intake_svc,
            task_board=board,
            finance_store=fin_store,
            routines_source=routines,
        )
        assert daily["ok"] is True
        assert daily["horizon"] == "daily" and daily["days"] == 1
        assert calendar_calls == [1]
        assert set(daily["sources_available"]) == {
            "calendar",
            "mail_steward",
            "commitments",
            "tasks",
            "finance_alerts",
            "routines",
        }
        assert daily["sources_unavailable"] == []
        assert daily["disclosures"] == []
        assert daily["sections"]["calendar"]["count"] == 1
        assert daily["sections"]["mail_steward"]["count"] == 3
        assert daily["sections"]["commitments"]["count"] == 1
        assert daily["sections"]["commitments"]["drafts_count"] == 1
        assert daily["sections"]["tasks"]["count"] == 1
        assert len(daily["sections"]["finance_alerts"]["upcoming_bills"]) == 1  # 7-day horizon catches May 12 only
        assert len(daily["sections"]["finance_alerts"]["budget_warnings"]) == 1
        assert daily["sections"]["finance_alerts"]["auto_spend_enabled"] is False
        assert daily["sections"]["routines"]["count"] == 1
        assert "# Daily Life Briefing (2026-05-10)" in daily["markdown"]

        weekly = build_life_briefing(
            horizon="weekly",
            as_of="2026-05-10",
            calendar_provider=_calendar,
            mail_steward=_StubMailSteward(enabled=True, scan_ready=True, proposed=3),
            intake_service=intake_svc,
            task_board=board,
            finance_store=fin_store,
            routines_source=routines,
        )
        assert weekly["horizon"] == "weekly" and weekly["days"] == 7
        assert calendar_calls == [1, 7]
        assert len(weekly["sections"]["finance_alerts"]["upcoming_bills"]) == 2  # 14-day horizon catches May 12 & May 20
        assert "# Weekly Life Briefing (2026-05-10)" in weekly["markdown"]
    finally:
        fin_store.close()
        intake_svc.close()


def test_build_life_briefing_discloses_absent_disabled_and_errored_sources(tmp_path: Path) -> None:
    intake_svc = IntakeRuntimeService(state_dir=tmp_path / "intake_off", enable_triage=False)
    try:
        def _failing_calendar(_days: int) -> dict[str, Any]:
            raise RuntimeError("Calendar TCC permission denied")

        brief = build_life_briefing(
            horizon="daily",
            as_of="2026-05-10",
            calendar_provider=_failing_calendar,
            mail_steward=_StubMailSteward(enabled=False, scan_ready=False),
            intake_service=intake_svc,  # all SourceSwitches default OFF
            task_board=None,
            finance_store=None,
            routines_source=None,
        )
        assert brief["ok"] is True
        assert brief["sources_available"] == []
        assert len(brief["sources_unavailable"]) == 6
        assert brief["sections"]["calendar"]["status"] == "error"
        assert brief["sections"]["mail_steward"]["status"] == "disabled"
        assert brief["sections"]["commitments"]["status"] == "disabled"
        assert brief["sections"]["tasks"]["status"] == "unavailable"
        assert brief["sections"]["finance_alerts"]["status"] == "unavailable"
        assert brief["sections"]["routines"]["status"] == "unavailable"
        assert len(brief["disclosures"]) == 6
        assert "## Source Disclosures" in brief["markdown"]
        assert "mail_steward:" in brief["markdown"]
        assert "commitments:" in brief["markdown"]
    finally:
        intake_svc.close()


def test_build_life_briefing_rejects_invalid_horizon() -> None:
    with pytest.raises(ValueError, match="Unsupported horizon"):
        build_life_briefing(horizon="yearly")
