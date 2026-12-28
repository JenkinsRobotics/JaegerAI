"""Tests for multi-step project plans, F-011 bare-intent guard, F-012 restart deliverable re-check, and F-021 goal continuation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import time

import pytest

from jaeger_orchestration import (
    BoardError,
    RoadmapStore,
    TaskBoard,
    TaskBoardDispatcher,
    audit_goal_continuation,
    complete_project_step,
    create_project_plan,
    get_project_execution_summary,
    list_project_plans,
    plan_objective,
    plan_project_from_objective,
    plan_project_from_roadmap,
    reclaim_stale_board_claims,
    resume_project_after_restart,
    verify_step_deliverables,
)


def test_multi_step_project_plan_owners_deliverables_dependencies_and_verified_completion(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path / "state")
    ws = tmp_path / "ws"
    ws.mkdir()

    plan = create_project_plan(
        board,
        project_id="proj_alpha",
        title="Alpha Release Pipeline",
        owner="systems_principal",
        steps=[
            {
                "key": "design",
                "title": "Write architecture spec",
                "brief": "Produce docs/spec.md",
                "owner": "robotics_architect",
                "deliverables": ["docs/spec.md"],
            },
            {
                "key": "build",
                "title": "Build artifact manifest",
                "brief": "Write out/manifest.json with status=ok",
                "depends_on": ["design"],
                "deliverables": ["out/manifest.json"],
                "checks": [{"path": "out/manifest.json", "pointer": "/status", "equals": "ok"}],
            },
        ],
        auto_run=True,
    )
    assert plan["state"] == "active"
    assert len(plan["item_ids"]) == 2

    items = [board.get(iid) for iid in plan["item_ids"]]
    assert items[0] is not None and items[1] is not None
    assert items[0].state == "ready"
    assert items[0].for_bot == "robotics_architect"
    assert items[1].state == "waiting"
    assert items[1].for_bot == "systems_principal"  # inherited project default owner
    assert items[1].needs == [items[0].item_id]

    # Step 1 cannot complete before deliverable exists
    with pytest.raises(BoardError) as exc_missing:
        complete_project_step(board, items[0].item_id, workspace=ws, summary="Done")
    assert exc_missing.value.code == "board_deliverable_failed"

    # F-011: bare-intent promise rejected even if file exists
    (ws / "docs").mkdir()
    (ws / "docs/spec.md").write_text("# Spec\nAll good.\n", encoding="utf-8")
    with pytest.raises(BoardError) as exc_bare:
        complete_project_step(
            board,
            items[0].item_id,
            workspace=ws,
            summary="I'll start by reviewing the requirements and writing the spec.",
            mutating_tool_calls=0,
        )
    assert exc_bare.value.code == "board_bare_intent"

    # Claim and complete step 1 with verified deliverable -> unlocks step 2
    board.move(items[0].item_id, "take", bot_id="robotics_architect")
    done1 = complete_project_step(
        board,
        items[0].item_id,
        workspace=ws,
        summary="Wrote docs/spec.md with interface contracts.",
        mutating_tool_calls=1,
    )
    assert done1["ok"] is True
    assert done1["verification"]["status"] == "verified"
    assert items[1].item_id in done1["unlocked_item_ids"]
    assert board.get(items[1].item_id).state == "ready"

    # Step 2 JSON check fails on wrong value, passes on expected value
    (ws / "out").mkdir()
    (ws / "out/manifest.json").write_text(json.dumps({"status": "draft"}), encoding="utf-8")
    board.move(items[1].item_id, "take", bot_id="systems_principal")
    with pytest.raises(BoardError):
        complete_project_step(board, items[1].item_id, workspace=ws, summary="Built manifest")

    (ws / "out/manifest.json").write_text(json.dumps({"status": "ok"}), encoding="utf-8")
    done2 = complete_project_step(board, items[1].item_id, workspace=ws, summary="Manifest verified ok")
    assert done2["ok"] is True

    summary = get_project_execution_summary(board, "proj_alpha", workspace=ws)
    assert summary["plan_count"] == 1
    assert summary["counts"]["done"] == 2
    assert summary["owners"] == ["robotics_architect", "systems_principal"]
    assert summary["plans"][0]["state"] == "done"


def test_project_plan_rejects_missing_owner_and_path_traversal(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path / "state")
    with pytest.raises(BoardError):
        create_project_plan(
            board,
            project_id="proj_bad",
            title="Missing owner",
            steps=[{"key": "a", "title": "A", "brief": "do a", "deliverables": ["a.md"]}],
        )
    chk = verify_step_deliverables(tmp_path, {"artifacts": ["../escape.txt"]})
    assert not chk.ok


def test_f012_restart_deliverable_recheck_fresh_vs_stale_vs_missing_and_paused(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path / "state")
    ws = tmp_path / "ws"
    ws.mkdir()

    plan = create_project_plan(
        board,
        project_id="proj_restart",
        title="Restart Recovery Project",
        owner="systems_principal",
        steps=[
            {"key": "fresh_step", "title": "Fresh deliverable", "brief": "Write fresh.md", "deliverables": ["fresh.md"]},
            {"key": "stale_step", "title": "Stale deliverable", "brief": "Write stale.md", "deliverables": ["stale.md"]},
            {"key": "missing_step", "title": "Missing deliverable", "brief": "Write missing.md", "deliverables": ["missing.md"]},
            {"key": "dependent_step", "title": "After fresh", "brief": "Write after.md", "depends_on": ["fresh_step"], "deliverables": ["after.md"]},
        ],
        auto_run=True,
    )
    fresh_id, stale_id, missing_id, dep_id = plan["item_ids"]

    # Create a pre-existing stale file BEFORE claiming the job
    stale_file = ws / "stale.md"
    stale_file.write_text("old stale output\n", encoding="utf-8")
    old_ts = time.time() - 3600
    os.utime(stale_file, (old_ts, old_ts))

    # Simulate all three root steps in flight when process crashed
    board.move(fresh_id, "take", bot_id="systems_principal")
    board.move(stale_id, "take", bot_id="systems_principal")
    board.move(missing_id, "take", bot_id="systems_principal")

    # Only fresh_step wrote its deliverable AFTER job start
    fresh_file = ws / "fresh.md"
    fresh_file.write_text("fresh verified output\n", encoding="utf-8")
    future_ts = time.time() + 2.0
    os.utime(fresh_file, (future_ts, future_ts))

    # Also add a paused plan under the same project — restart MUST NOT reactivate it
    paused_plan = create_project_plan(
        board,
        project_id="proj_restart",
        title="Paused Plan",
        owner="systems_principal",
        plan_key="paused_one",
        steps=[{"key": "p1", "title": "Paused step", "brief": "Write p.md", "deliverables": ["p.md"]}],
        auto_run=True,
    )
    board.move_plan(paused_plan["id"], "pause", is_owner=True)

    # Simulate cold restart with a fresh TaskBoard instance on the same state dir
    restarted_board = TaskBoard(tmp_path / "state")
    res = resume_project_after_restart(
        restarted_board,
        project_id="proj_restart",
        workspace=ws,
        reopen_on_failure=True,
    )
    assert [x["item_id"] for x in res["verified_done"]] == [fresh_id]
    assert {x["item_id"] for x in res["reopened"]} == {stale_id, missing_id}
    assert paused_plan["id"] in res["paused_plans"]
    assert restarted_board.is_plan_paused(paused_plan["id"]) is True
    assert restarted_board.get(fresh_id).state == "done"
    assert restarted_board.get(dep_id).state == "ready"  # unlocked by fresh_step!
    assert restarted_board.get(stale_id).state == "ready"
    assert restarted_board.get(missing_id).state == "ready"

    # Tamper with fresh.md -> recheck_done catches drift
    fresh_file.write_text("tampered\n", encoding="utf-8")
    recheck = resume_project_after_restart(
        restarted_board,
        project_id="proj_restart",
        workspace=ws,
        recheck_done=True,
    )
    assert [x["item_id"] for x in recheck["stale_done"]] == [fresh_id]


def test_objective_and_roadmap_bridges(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path / "state")
    obj = plan_objective(
        "Ship telemetry",
        steps=[
            {"key": "s1", "title": "Add collector", "brief": "Write collector"},
            {"key": "s2", "title": "Add tests", "brief": "Write tests", "needs": ["s1"]},
        ],
        objective_id="obj_telem",
    )
    p1 = plan_project_from_objective(board, project_id="proj_bridge", objective_plan=obj, owner="systems_principal", auto_run=True)
    assert p1["state"] == "active"
    assert len(p1["item_ids"]) == 2

    rm_store = RoadmapStore(tmp_path / "state" / "roadmaps.db")
    rm_store.create_roadmap(title="Q1 Launch", roadmap_id="rm_q1")
    rm_store.add_milestone("rm_q1", "Phase 1", target_start_at=1000.0, target_due_at=2000.0, owner="robotics_architect", milestone_id="m1")
    rm_store.add_milestone("rm_q1", "Phase 2", target_start_at=2000.0, target_due_at=3000.0, depends_on=["m1"], milestone_id="m2")
    rm = rm_store.get_roadmap("rm_q1")
    assert rm is not None
    p2 = plan_project_from_roadmap(board, project_id="proj_bridge", roadmap=rm, owner="systems_principal", auto_run=False)
    assert p2["state"] == "suggested"
    assert len(list_project_plans(board, "proj_bridge")) == 2


def test_f021_goal_continuation_section5_regression_matrix(tmp_path: Path) -> None:
    """ARCHITECTURE.md section 5: waiting deps, review pauses, stale claims, simultaneous dispatch, backoff, owner stop, zero idle calls."""
    board = TaskBoard(tmp_path / "state")
    now = time.time()

    # 1. Waiting dependency + active root
    p_wait = create_project_plan(
        board,
        project_id="proj_sec5",
        title="Waiting Deps",
        owner="systems_principal",
        plan_key="wait_deps",
        steps=[
            {"key": "a", "title": "Root", "brief": "write a", "deliverables": ["a.md"]},
            {"key": "b", "title": "Child", "brief": "write b", "depends_on": ["a"], "deliverables": ["b.md"]},
        ],
        auto_run=True,
    )
    root_id, child_id = p_wait["item_ids"]
    board.move(root_id, "take", bot_id="systems_principal")

    # 2. Paused plan (review pause)
    p_paused = create_project_plan(
        board,
        project_id="proj_sec5",
        title="Paused Review",
        owner="systems_principal",
        plan_key="paused_rev",
        steps=[{"key": "r", "title": "Review", "brief": "write r", "deliverables": ["r.md"]}],
        auto_run=True,
    )
    board.move_plan(p_paused["id"], "pause", is_owner=True)

    # 3. Provider backoff (deferred via later_at)
    p_backoff = create_project_plan(
        board,
        project_id="proj_sec5",
        title="Backoff Plan",
        owner="systems_principal",
        plan_key="backoff",
        steps=[{"key": "k", "title": "Rate limited", "brief": "write k", "deliverables": ["k.md"]}],
        auto_run=True,
    )
    bk_id = p_backoff["item_ids"][0]
    board.move(bk_id, "take", bot_id="systems_principal")
    board.move(bk_id, "later", text="provider 429 backoff", minutes=10.0, now=now)

    # 4. Needs owner (missing tool / blocker)
    p_blocked = create_project_plan(
        board,
        project_id="proj_sec5",
        title="Missing Tool",
        owner="systems_principal",
        plan_key="missing_tool",
        steps=[{"key": "t", "title": "Needs tool", "brief": "write t", "deliverables": ["t.md"]}],
        auto_run=True,
    )
    blk_id = p_blocked["item_ids"][0]
    board.move(blk_id, "take", bot_id="systems_principal")
    board.move(blk_id, "ask", text="Missing required tool: hardware_flasher")

    # Audit with root_id active -> 100% accountable, zero orphaned goals
    audit1 = audit_goal_continuation(board, active_item_ids=[root_id], now=now + 5)
    assert audit1["ok"] is True
    routes = {g["goal_id"]: g["route"] for g in audit1["goals"]}
    assert routes[p_wait["id"]] == "executing"
    assert routes[p_paused["id"]] == "paused_review"
    assert routes[p_backoff["id"]] == "retry_scheduled"
    assert routes[p_blocked["id"]] == "needs_owner"

    # 5. Idle scan with dispatcher: zero unnecessary worker/model calls!
    dispatched: list[str] = []
    dispatcher = TaskBoardDispatcher(
        board=board,
        list_bots=lambda: ["systems_principal"],
        is_bot_free=lambda bot: True,
        is_item_active=lambda iid: iid == root_id,
        start_item=lambda item, bot, note="": (dispatched.append(item.item_id) or True),
        can_dispatch=lambda: True,
    )
    tick_idle = dispatcher.tick_once(now=now + 5)
    assert dispatched == []
    assert tick_idle.get("started", []) == []

    # 6. Stale claim detection & bounded reclaim
    audit_stale = audit_goal_continuation(board, active_item_ids=[], stale_after_s=60.0, now=now + 120.0)
    assert audit_stale["ok"] is False
    assert p_wait["id"] in audit_stale["unaccounted_goal_ids"]
    reclaimed = reclaim_stale_board_claims(board, active_item_ids=[], stale_after_s=60.0, now=now + 120.0)
    assert reclaimed["reclaimed"] == [root_id]
    assert board.get(root_id).state == "ready"
    # Paused plan untouched
    assert board.is_plan_paused(p_paused["id"]) is True

    # 7. Simultaneous manual/background dispatch: second claim on same attempt fails atomically
    claimed = board.move(root_id, "take", bot_id="systems_principal")
    assert claimed.state == "working"
    with pytest.raises(BoardError):
        board.move(root_id, "take", bot_id="other_worker")

    # 8. Owner stop (cancel) terminates open steps cleanly
    cancelled = board.move_plan(p_wait["id"], "cancel", is_owner=True)
    assert cancelled["state"] == "cancelled"
    assert board.get(root_id).state == "cancelled"
    assert board.get(child_id).state == "cancelled"
