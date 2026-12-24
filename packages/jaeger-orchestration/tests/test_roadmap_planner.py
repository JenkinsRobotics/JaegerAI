"""Tests for multi-week/quarterly Roadmap & Milestone SQLite WAL planner."""

from __future__ import annotations

from pathlib import Path

import pytest
from jaeger_orchestration import (
    RoadmapError,
    RoadmapStore,
    TaskBoard,
    build_objective_rollup,
    enqueue_objective,
    plan_objective,
)

DAY = 86_400.0
T0 = 1_750_000_000.0


def test_roadmap_persistence_dependencies_topological_order_and_critical_path(tmp_path: Path) -> None:
    store = RoadmapStore(tmp_path)
    rm = store.create_roadmap(
        "Q3 Platform Autonomy Roadmap",
        horizon="quarterly",
        start_at=T0,
        end_at=T0 + 90 * DAY,
        description="Multi-week roadmap above 1-15 step ObjectivePlans.",
    )
    assert rm.roadmap_id.startswith("rm_")

    m1 = store.add_milestone(rm.roadmap_id, "Phase 1: Knowledge Facade", target_start_at=T0, target_due_at=T0 + 14 * DAY, priority=1)
    m2 = store.add_milestone(
        rm.roadmap_id,
        "Phase 2: Sandbox Gate",
        target_start_at=T0 + 14 * DAY,
        target_due_at=T0 + 35 * DAY,
        depends_on=[m1.milestone_id],
        priority=1,
    )
    m3 = store.add_milestone(
        rm.roadmap_id,
        "Side Track: Docs Refresh",
        target_start_at=T0,
        target_due_at=T0 + 10 * DAY,
        priority=3,
    )
    m4 = store.add_milestone(
        rm.roadmap_id,
        "Phase 3: Quarterly Ship",
        target_start_at=T0 + 35 * DAY,
        target_due_at=T0 + 60 * DAY,
        depends_on=[m2.milestone_id, m3.milestone_id],
        priority=1,
    )

    # Re-open from disk to prove SQLite WAL durability
    reopened = RoadmapStore(tmp_path)
    loaded = reopened.get_roadmap(rm.roadmap_id)
    assert loaded is not None
    assert len(loaded.milestones) == 4

    order_ids = [m.milestone_id for m in reopened.topological_order(rm.roadmap_id)]
    assert order_ids.index(m1.milestone_id) < order_ids.index(m2.milestone_id) < order_ids.index(m4.milestone_id)
    assert reopened.critical_path(rm.roadmap_id) == [m1.milestone_id, m2.milestone_id, m4.milestone_id]

    ready_initial = {m.milestone_id for m in reopened.ready_milestones(rm.roadmap_id)}
    assert ready_initial == {m1.milestone_id, m3.milestone_id}

    # Cycle detection rejects circular dependency updates
    with pytest.raises(RoadmapError) as cycle_exc:
        reopened.update_milestone(m1.milestone_id, depends_on=[m4.milestone_id])
    assert cycle_exc.value.code == "roadmap_cycle"


def test_attach_objective_plans_and_sync_progress_from_task_board_rollups(tmp_path: Path) -> None:
    store = RoadmapStore(tmp_path / "roadmap.sqlite3")
    rm = store.create_roadmap("6-Week Execution", horizon="multi_week", start_at=T0, end_at=T0 + 42 * DAY)
    m1 = store.add_milestone(rm.roadmap_id, "Unified Search Rollout", target_start_at=T0, target_due_at=T0 + 14 * DAY)

    plan = plan_objective(
        "Audit stores; wire unified tool; run verification tests",
        title="Unified Search Objective",
    )
    assert 1 <= len(plan.steps) <= 15

    linked = store.attach_objective_plan(m1.milestone_id, plan)
    assert plan.objective_id in linked.objective_ids

    board = TaskBoard(tmp_path / "board.sqlite3")
    enqueue_objective(board, plan, mode="agent")
    items = board.list_items(goal_id=plan.objective_id)
    first_item = next(it for it in items if it.state == "ready")
    board.move(first_item.item_id, "take", actor_kind="dispatcher", bot_id="coder")
    board.move(first_item.item_id, "done", actor_kind="dispatcher", text="audited")

    rollup = build_objective_rollup(board, plan.objective_id)
    synced = store.sync_milestone_from_rollups(m1.milestone_id, {plan.objective_id: rollup})
    assert synced.status == "in_progress"
    assert synced.progress_pct == pytest.approx(33.33, abs=0.1)


def test_schedule_drift_detection_recommendations_and_cascading_replan(tmp_path: Path) -> None:
    store = RoadmapStore(tmp_path)
    rm = store.create_roadmap("Q4 Launch", horizon="quarterly", start_at=T0, end_at=T0 + 60 * DAY)

    m1 = store.add_milestone(rm.roadmap_id, "Core Engine", target_start_at=T0, target_due_at=T0 + 10 * DAY, priority=1)
    m2 = store.add_milestone(
        rm.roadmap_id,
        "Integration Suite",
        target_start_at=T0 + 10 * DAY,
        target_due_at=T0 + 45 * DAY,
        depends_on=[m1.milestone_id],
        priority=1,
    )
    m3 = store.add_milestone(
        rm.roadmap_id,
        "Optional Polish",
        target_start_at=T0 + 5 * DAY,
        target_due_at=T0 + 25 * DAY,
        priority=3,
    )

    # At day 2 with everything early -> on_track
    early_report = store.detect_schedule_drift(rm.roadmap_id, now=T0 + 1 * DAY)
    assert early_report.overall_health == "on_track"
    assert early_report.drifting_milestones == ()

    # At day 15: m1 is 5 days overdue (40% done), blocking m2; m3 is behind pace near horizon
    store.update_milestone(m1.milestone_id, status="in_progress", progress_pct=40.0)
    store.update_milestone(m3.milestone_id, status="in_progress", progress_pct=5.0)
    drift = store.detect_schedule_drift(rm.roadmap_id, now=T0 + 15 * DAY)
    assert drift.overall_health == "off_track"
    assert drift.max_slip_days >= 5.0

    by_mid = {d.milestone_id: d for d in drift.drifting_milestones}
    assert by_mid[m1.milestone_id].severity == "overdue"
    assert by_mid[m1.milestone_id].downstream_impacted == (m2.milestone_id,)
    assert by_mid[m2.milestone_id].severity == "blocked_chain"
    assert m1.milestone_id in by_mid[m2.milestone_id].blocking_dependencies

    rec_actions = {r.action for r in drift.recommendations}
    assert "unblock_dependency" in rec_actions
    assert "shift_target_dates" in rec_actions
    assert "accelerate_critical_path" in rec_actions
    assert "split_objective" in rec_actions

    # Apply cascading +7 day date shift replan to m1 -> shifts both m1 and dependent m2
    shifted = store.apply_date_shift_replan(rm.roadmap_id, m1.milestone_id, shift_days=7.0, cascade_dependents=True)
    shifted_by_id = {m.milestone_id: m for m in shifted}
    assert shifted_by_id[m1.milestone_id].target_due_at == pytest.approx(m1.target_due_at + 7 * DAY)
    assert shifted_by_id[m2.milestone_id].target_due_at == pytest.approx(m2.target_due_at + 7 * DAY)
    assert m3.milestone_id not in shifted_by_id
