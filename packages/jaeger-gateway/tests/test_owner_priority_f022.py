"""Tests for F-022: owner-message priority over background wakes in assignment scheduling."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

from jaeger_gateway.runtime_modules.assignment_coordinator import check_back_and_assignments_tick
from jaeger_orchestration.assignment_runtime import AssignmentRuntime


def test_ready_assignments_prioritize_owner_messages_without_dropping_background_work(tmp_path: Path):
    ar = AssignmentRuntime(tmp_path)
    bg1 = ar.enqueue(
        assignee="coder",
        title="Background check-back 1",
        brief="Check background status 1",
        requester="chief",
        origin="check_back",
    )["assignment"]["assignment_id"]
    time.sleep(0.01)
    bg2 = ar.enqueue(
        assignee="ops",
        title="Background routine 2",
        brief="Run routine maintenance",
        requester="chief",
        origin="routine",
    )["assignment"]["assignment_id"]
    time.sleep(0.01)
    owner_asg = ar.enqueue(
        assignee="coder",
        title="Owner direct ask",
        brief="Please check this right now",
        requester="sess_bot_coder",
        origin="person",
    )["assignment"]["assignment_id"]

    ready = ar.list_assignments(status=("queued", "resume"), limit=16, ready_only=True)
    ids = [r.assignment_id for r in ready]
    assert ids[0] == owner_asg
    assert set(ids) == {owner_asg, bg1, bg2}
    assert ids[1:] == [bg1, bg2]  # FIFO preserved among background wakes; nothing dropped


def test_tick_dispatches_owner_assignment_before_claiming_background_check_backs(tmp_path: Path, monkeypatch):
    ar = AssignmentRuntime(tmp_path)
    bg = ar.enqueue(
        assignee="ops",
        title="Earlier background wake",
        brief="Background wake",
        requester="chief",
        origin="check_back",
    )["assignment"]["assignment_id"]
    time.sleep(0.01)
    owner = ar.enqueue(
        assignee="coder",
        title="Later owner message",
        brief="Owner message",
        requester="sess_bot_coder",
        origin="person",
    )["assignment"]["assignment_id"]

    events: list[str] = []

    class _FakeCheckBacks:
        def claim_due(self, **kwargs):
            events.append("claim_due")
            return []

    def _fake_run_worker(_rt, assignment_id: str):
        events.append(f"run:{assignment_id}")
        # Mark running so second pass in tick doesn't re-run it
        ar.start_execution(assignment_id, agent_id=f"ag-{assignment_id}")
        return {"ok": True, "assignment_id": assignment_id}

    rt = SimpleNamespace(
        governor=SimpleNamespace(snapshot=lambda: {"estop_active": False, "active_owner_runs": 0}),
        subagents=SimpleNamespace(list_agents=lambda **k: []),
        initiative=SimpleNamespace(get_config=lambda: {"enabled": True}),
        learning=SimpleNamespace(list_goals=lambda **k: []),
        task_board=SimpleNamespace(paused_plan_ids=lambda: set()),
        check_backs=_FakeCheckBacks(),
        assignments=ar,
        board_dispatcher=SimpleNamespace(poke=lambda: None),
        bot_roster=SimpleNamespace(list_bots=lambda **k: [SimpleNamespace(bot_id="coder", enabled=True)]),
    )

    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.assignment_coordinator.retry_chief_wakes",
        lambda _rt: None,
    )
    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.assignment_coordinator.list_dispatchable_specialists",
        lambda _rt: [SimpleNamespace(bot_id="coder", enabled=True)],
    )
    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.assignment_coordinator.is_specialist_free",
        lambda _rt, _assignee: True,
    )
    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.assignment_coordinator.run_assignment_worker",
        _fake_run_worker,
    )

    res = check_back_and_assignments_tick(rt, {})
    assert res["acted"] is True
    assert events[0] == f"run:{owner}"
    assert "claim_due" in events
    assert events.index(f"run:{owner}") < events.index("claim_due")
    assert f"run:{bg}" in events
    assert events.index(f"run:{owner}") < events.index(f"run:{bg}")
