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

    # Claim step 1 first (D3: only working steps can be verified)
    board.move(items[0].item_id, "take", bot_id="robotics_architect")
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

    os.utime(ws / "docs/spec.md", (time.time() + 2.0, time.time() + 2.0))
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
    os.utime(ws / "out/manifest.json", (time.time() + 2.0, time.time() + 2.0))
    os.utime(ws / "out/manifest.json", (time.time() + 2.0, time.time() + 2.0))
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
    assert tick_idle.get("started") == 0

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


def test_d3_d10_d12_verify_guards_symlinks_and_plan_conflict(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path / "state")
    ws = tmp_path / "ws"
    ws.mkdir()

    # D2 default: create_project_plan defaults to auto_run=False (suggested)
    p = create_project_plan(
        board,
        project_id="proj_guard",
        title="Guarded Plan",
        owner="systems_principal",
        steps=[{"key": "s1", "title": "Step 1", "brief": "Write out.md", "deliverables": ["out.md"]}],
    )
    assert p["state"] == "suggested"

    # D12: same project_id + title with different steps raises 409 board_conflict
    with pytest.raises(BoardError) as exc_conflict:
        create_project_plan(
            board,
            project_id="proj_guard",
            title="Guarded Plan",
            owner="systems_principal",
            steps=[{"key": "s1", "title": "Different", "brief": "Write other.md", "deliverables": ["other.md"]}],
        )
    assert exc_conflict.value.code == "board_conflict"
    assert exc_conflict.value.status == 409

    # Run plan
    active = board.move_plan(p["id"], "run", is_owner=True)
    s1_id = active["item_ids"][0]

    # D3: cannot verify a step that is still 'ready' (not working) even if file exists
    out_file = ws / "out.md"
    out_file.write_text("pre-existing\n", encoding="utf-8")
    with pytest.raises(BoardError) as exc_ready:
        complete_project_step(board, s1_id, workspace=ws, summary="Done")
    assert exc_ready.value.code == "board_bad_move"

    # Claim step (working), then pause plan -> D3 rejects verification on paused plan
    board.move(s1_id, "take", bot_id="systems_principal")
    board.move_plan(p["id"], "pause", is_owner=True)
    with pytest.raises(BoardError) as exc_paused:
        complete_project_step(board, s1_id, workspace=ws, summary="Done while paused")
    assert exc_paused.value.code == "board_plan_paused"
    board.move_plan(p["id"], "resume", is_owner=True)

    # D3: stale file predating holder_since is rejected using server-derived started_at
    old_ts = time.time() - 3600
    os.utime(out_file, (old_ts, old_ts))
    with pytest.raises(BoardError) as exc_stale:
        complete_project_step(board, s1_id, workspace=ws, summary="Done with stale file")
    assert exc_stale.value.code == "board_deliverable_failed"
    assert "predates job start" in str(exc_stale.value)

    # D10: symlink inside workspace is rejected
    real_file = ws / "real.md"
    real_file.write_text("real\n", encoding="utf-8")
    link_file = ws / "link.md"
    link_file.symlink_to(real_file)
    chk = verify_step_deliverables(ws, {"artifacts": ["link.md"]})
    assert not chk.ok
    assert "symlink" in chk.error


def test_d4_d8_d11_project_plan_cap_and_scoping(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path / "state")
    # D4: create 1 plan for proj_old, then 65 plans for proj_other (exceeding 60-row global list_plans cap)
    old_plan = create_project_plan(
        board,
        project_id="proj_old",
        title="Old Plan",
        owner="systems_principal",
        plan_key="old_1",
        steps=[{"key": "a", "title": "A", "brief": "Write a.md", "deliverables": ["a.md"]}],
        auto_run=True,
    )
    for i in range(65):
        board.suggest_plan(
            source={"kind": "project", "project_id": "proj_other", "plan_key": f"other_{i}"},
            title=f"Other {i}",
            reason="fill",
            items=[{"key": "x", "title": "X", "brief": "Write x", "for_bot": "systems_principal", "completion": {"artifacts": [f"o_{i}.md"]}}],
        )
        # Keep suggested count below 30 by dismissing
        if i % 20 == 19:
            for pl in board.list_plans(limit=60):
                if pl["state"] == "suggested" and pl["source"].get("project_id") == "proj_other":
                    board.move_plan(pl["id"], "dismiss", is_owner=True)

    found = list_project_plans(board, "proj_old")
    assert [p["id"] for p in found] == [old_plan["id"]]

    # D8 & D11: scoped audit and scoped reclaim do not leak across projects
    other_active = create_project_plan(
        board,
        project_id="proj_b",
        title="Project B",
        owner="systems_principal",
        plan_key="b_1",
        steps=[{"key": "b", "title": "B", "brief": "Write b.md", "deliverables": ["b.md"]}],
        auto_run=True,
    )
    a_id = old_plan["item_ids"][0]
    b_id = other_active["item_ids"][0]
    now = time.time()
    board.move(a_id, "take", bot_id="systems_principal", now=now - 200)
    board.move(b_id, "take", bot_id="systems_principal", now=now - 200)

    scoped_audit = audit_goal_continuation(board, active_item_ids=[], goal_ids=[old_plan["id"]], stale_after_s=60.0, now=now)
    assert scoped_audit["open_goal_count"] == 1
    assert [g["goal_id"] for g in scoped_audit["goals"]] == [old_plan["id"]]

    scoped_reclaim = reclaim_stale_board_claims(board, active_item_ids=[], goal_ids=[old_plan["id"]], stale_after_s=60.0, now=now)
    assert scoped_reclaim["reclaimed"] == [a_id]
    assert board.get(a_id).state == "ready"
    assert board.get(b_id).state == "working"  # Project B untouched!


def test_f021_simultaneous_manual_vs_background_and_cold_restart_zero_replay(tmp_path: Path) -> None:
    """F-021 Section 5: simultaneous manual vs background dispatch (zero duplicate side effects) & cold restart (zero replay)."""
    state = tmp_path / "state"
    ws = tmp_path / "ws"
    ws.mkdir()
    board = TaskBoard(state)
    plan = create_project_plan(
        board,
        project_id="proj_f021_live",
        title="F021 Live",
        owner="systems_principal",
        steps=[
            {"key": "s1", "title": "Step 1", "brief": "Write s1.md", "deliverables": ["s1.md"]},
            {"key": "s2", "title": "Step 2", "brief": "Write s2.md", "depends_on": ["s1"], "deliverables": ["s2.md"]},
        ],
        auto_run=True,
    )
    s1_id, s2_id = plan["item_ids"]
    launched: list[str] = []

    def _start(item, bot, note=""):
        launched.append(item.item_id)
        return True

    # Simultaneous manual claim + background dispatcher tick: s1 must execute at most once (zero duplicate side effects)
    board.move(s1_id, "take", bot_id="systems_principal")
    dispatcher = TaskBoardDispatcher(
        board=board,
        list_bots=lambda: ["systems_principal"],
        is_bot_free=lambda bot: True,
        is_item_active=lambda iid: iid == s1_id,
        start_item=_start,
        can_dispatch=lambda: True,
    )
    tick1 = dispatcher.tick_once()
    assert tick1["started"] == 0
    assert launched == []
    assert tick1["continuation"]["ok"] is True

    # Complete s1 with fresh deliverable -> unlocks s2
    f1 = ws / "s1.md"
    f1.write_text("s1 done\n", encoding="utf-8")
    os.utime(f1, (time.time() + 2.0, time.time() + 2.0))
    complete_project_step(board, s1_id, workspace=ws, summary="Completed s1", mutating_tool_calls=1)

    # Cold restart: new TaskBoard + new Dispatcher on same state dir -> s1 is NEVER replayed, only s2 dispatches
    board2 = TaskBoard(state)
    restarted_launched: list[str] = []
    dispatcher2 = TaskBoardDispatcher(
        board=board2,
        list_bots=lambda: ["systems_principal"],
        is_bot_free=lambda bot: True,
        is_item_active=lambda iid: False,
        start_item=lambda item, bot, note="": (restarted_launched.append(item.item_id) or True),
        can_dispatch=lambda: True,
    )
    tick2 = dispatcher2.tick_once()
    assert tick2["started"] == 1
    assert restarted_launched == [s2_id]  # s1 never replayed!
    assert s1_id not in restarted_launched


def test_audit_goal_continuation_handles_more_than_200_board_items(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path / "state")
    # Insert 215 unrelated items so any 200-row cap would miss the goal item
    for start in range(0, 215, 15):
        end = min(start + 15, 215)
        batch = board.add_batch(
            [{"key": f"n{i}", "title": f"Noise item {i}", "brief": "noise"} for i in range(start, end)],
            created_by="owner",
        )
        for it in batch:
            board.move(it.item_id, "cancel", actor_kind="owner")
    goal_items = board.add_batch(
        [{"key": "deep", "title": "Deep goal step", "brief": "beyond 200-row window", "goal_id": "goal_beyond_200"}],
        created_by="owner",
    )
    goal_item = goal_items[0]
    audit = audit_goal_continuation(board, active_item_ids=[], stale_after_s=60.0)
    assert audit["ok"] is True
    by_id = {g["goal_id"]: g for g in audit["goals"]}
    assert by_id["goal_beyond_200"]["route"] == "ready_for_dispatch"
    assert by_id["goal_beyond_200"]["ready_items"] == 1
    assert goal_item.item_id


def test_dispatcher_tick_reclaims_stale_claims_and_prevents_duplicate_restart_work(tmp_path: Path) -> None:
    from jaeger_orchestration.task_board import TaskBoardDispatcher

    board = TaskBoard(tmp_path / "state")
    plan = create_project_plan(
        board,
        project_id="proj_disp",
        title="Dispatcher Restart Plan",
        steps=[{"key": "s1", "title": "Build", "brief": "Write out.txt", "owner": "swe", "deliverables": ["out.txt"]}],
        auto_run=True,
    )
    item_id = plan["item_ids"][0]
    active: set[str] = set()
    started_runs: list[tuple[str, str]] = []

    def _start(item, bot_id: str, note: str) -> bool:
        if item.item_id in active:
            return False
        active.add(item.item_id)
        started_runs.append((item.item_id, bot_id))
        return True

    dispatcher = TaskBoardDispatcher(
        board=board,
        list_bots=lambda: ["swe"],
        is_bot_free=lambda b: len(active) == 0,
        is_item_active=lambda iid: iid in active,
        start_item=_start,
        lease_grace_s=30.0,
    )

    # Initial tick starts the item once
    out1 = dispatcher.tick_once(now=1000.0)
    assert out1["started"] == 1
    assert len(started_runs) == 1

    # Simultaneous tick while active must NOT duplicate work
    out2 = dispatcher.tick_once(now=1005.0)
    assert out2["started"] == 0
    assert out2["reconciled"] == 0
    assert len(started_runs) == 1

    # Simulate crash/restart: active set cleared, lease expires -> tick_once reclaims & re-dispatches
    active.clear()
    out3 = dispatcher.tick_once(now=1050.0)
    assert item_id in out3["reclaimed"]
    assert out3["reconciled"] == 1
    assert out3["started"] == 1
    assert len(started_runs) == 2

    # Crash again past attempt 2 -> reclaimed & re-dispatched (attempt 3)
    active.clear()
    out4 = dispatcher.tick_once(now=1100.0)
    assert item_id in out4["reclaimed"]
    assert out4["started"] == 1

    # Crash on attempt 3 -> bounded retry exhausts claim to 'failed', no infinite loop
    active.clear()
    out5 = dispatcher.tick_once(now=1150.0)
    assert item_id in out5["exhausted"]
    assert out5["started"] == 0
    assert board.get(item_id).state == "failed"


def _dispatcher_for(board: TaskBoard) -> TaskBoardDispatcher:
    return TaskBoardDispatcher(
        board=board,
        list_bots=lambda: ["swe"],
        is_bot_free=lambda b: True,
        is_item_active=lambda iid: False,
        start_item=lambda item, bot_id, note: True,
        lease_grace_s=30.0,
    )


def _orphan_notes(board: TaskBoard) -> list[dict]:
    return [n for n in board.list_notifications(recipient="owner") if n.get("event_type") == "goal.orphaned_blocker"]


def test_dispatcher_surfaces_stranded_waiting_dependency_as_visible_blocker(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path / "state")
    plan = create_project_plan(
        board,
        project_id="proj_strand",
        title="Stranded dependency",
        owner="swe",
        steps=[
            {"key": "s1", "title": "First", "brief": "Write a.txt", "owner": "swe", "deliverables": ["a.txt"]},
            {
                "key": "s2",
                "title": "Second",
                "brief": "Write b.txt",
                "owner": "swe",
                "deliverables": ["b.txt"],
                "depends_on": ["s1"],
            },
        ],
        auto_run=True,
    )
    s1, s2 = plan["item_ids"]
    board.move(s1, "take", actor_kind="dispatcher", bot_id="swe")
    board.move(s1, "failed", actor_kind="dispatcher", text="step failed")
    assert board.get(s1).state == "failed"
    assert board.get(s2).state == "waiting"

    dispatcher = _dispatcher_for(board)
    out = dispatcher.tick_once(now=3000.0)
    blockers = out["continuation"]["orphaned_blockers"]
    assert any(b["goal_id"] == plan["id"] and b["route"] == "orphaned" for b in blockers)
    notes = _orphan_notes(board)
    assert len(notes) == 1
    assert plan["id"] in notes[0]["title"]

    # Reading the notification must not cause the next tick to create it again.
    board.ack_notification(notes[0]["notification_id"])
    dispatcher.tick_once(now=3010.0)
    assert len(_orphan_notes(board)) == 1

    # Resolve the strand by reopening the failed dependency, then strand it again.
    board.move(s1, "reopen", actor_kind="owner")
    dispatcher.tick_once(now=3020.0)
    if board.get(s1).state == "ready":
        board.move(s1, "take", actor_kind="dispatcher", bot_id="swe")
    board.move(s1, "failed", actor_kind="dispatcher", text="step failed again")
    dispatcher.tick_once(now=3030.0)
    assert len(_orphan_notes(board)) == 2


def test_dispatcher_surfaces_authorized_plan_with_failed_remaining_steps(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path / "state")
    plan = create_project_plan(
        board,
        project_id="proj_failed_plan",
        title="All remaining failed",
        owner="swe",
        steps=[{"key": "s1", "title": "Only", "brief": "Write only.txt", "owner": "swe", "deliverables": ["only.txt"]}],
        auto_run=True,
    )
    item_id = plan["item_ids"][0]
    board.move(item_id, "take", actor_kind="dispatcher", bot_id="swe")
    board.move(item_id, "failed", actor_kind="dispatcher", text="could not finish")
    assert board.get(item_id).state == "failed"
    assert plan["id"] not in board.list_open_goal_ids()

    dispatcher = _dispatcher_for(board)
    out = dispatcher.tick_once(now=4000.0)
    assert any(b["goal_id"] == plan["id"] for b in out["continuation"]["orphaned_blockers"])
    assert len(_orphan_notes(board)) == 1


def test_cancelled_dismissed_and_done_plans_are_not_orphaned(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path / "state")
    cancelled = create_project_plan(
        board,
        project_id="proj_cancel",
        title="Cancelled plan",
        owner="swe",
        steps=[{"key": "s1", "title": "C", "brief": "Write c.txt", "owner": "swe", "deliverables": ["c.txt"]}],
        auto_run=True,
    )
    board.move_plan(cancelled["id"], "cancel", is_owner=True)

    dismissed = create_project_plan(
        board,
        project_id="proj_dismiss",
        title="Dismissed plan",
        owner="swe",
        steps=[{"key": "s1", "title": "D", "brief": "Write d.txt", "owner": "swe", "deliverables": ["d.txt"]}],
        auto_run=False,
    )
    board.move_plan(dismissed["id"], "dismiss", is_owner=True)

    done = create_project_plan(
        board,
        project_id="proj_done",
        title="Done plan",
        owner="swe",
        steps=[{"key": "s1", "title": "E", "brief": "Write e.txt", "owner": "swe", "deliverables": ["e.txt"]}],
        auto_run=True,
    )
    done_id = done["item_ids"][0]
    board.move(done_id, "take", actor_kind="dispatcher", bot_id="swe")
    board.move(done_id, "done", actor_kind="owner", verification={"status": "verified"})

    audit = audit_goal_continuation(board, active_item_ids=[], stale_after_s=30.0)
    orphan_ids = {b["goal_id"] for b in audit["orphaned_blockers"]}
    assert cancelled["id"] not in orphan_ids
    assert dismissed["id"] not in orphan_ids
    assert done["id"] not in orphan_ids


def test_dispatcher_releases_working_item_with_zero_holder_since(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path / "state")
    items = board.add_batch(
        [{"key": "z", "title": "Zero lease", "brief": "lease missing"}],
        created_by="owner",
    )
    item_id = items[0].item_id
    board.move(item_id, "take", actor_kind="dispatcher", bot_id="swe")
    with board._connect() as conn:
        conn.execute("UPDATE board_items SET holder_since = 0 WHERE item_id = ?", (item_id,))
        conn.commit()
    dispatcher = _dispatcher_for(board)
    out = dispatcher.tick_once(now=time.time() + 120.0)
    assert item_id in out["reclaimed"]


def test_unaccounted_goal_warning_logs_only_when_the_set_changes(tmp_path: Path, caplog) -> None:
    import logging

    board = TaskBoard(tmp_path / "state")
    plan = create_project_plan(
        board,
        project_id="proj_warn",
        title="Warn once",
        owner="swe",
        steps=[{"key": "s1", "title": "Only", "brief": "Write only.txt", "owner": "swe", "deliverables": ["only.txt"]}],
        auto_run=True,
    )
    item_id = plan["item_ids"][0]
    board.move(item_id, "take", actor_kind="dispatcher", bot_id="swe")
    board.move(item_id, "failed", actor_kind="dispatcher", text="could not finish")
    dispatcher = _dispatcher_for(board)
    with caplog.at_level(logging.WARNING, logger="jaeger_orchestration.task_board"):
        dispatcher.tick_once(now=6000.0)
        dispatcher.tick_once(now=6008.0)
        dispatcher.tick_once(now=6016.0)
    warnings = [rec for rec in caplog.records if "Goal continuation unaccounted goals" in rec.getMessage()]
    assert len(warnings) == 1

    board.move(item_id, "reopen", actor_kind="owner")
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="jaeger_orchestration.task_board"):
        dispatcher.tick_once(now=6024.0)
        if board.get(item_id).state == "ready":
            board.move(item_id, "take", actor_kind="dispatcher", bot_id="swe")
        board.move(item_id, "failed", actor_kind="dispatcher", text="failed again")
        dispatcher.tick_once(now=6032.0)
        dispatcher.tick_once(now=6040.0)
    warnings = [rec for rec in caplog.records if "Goal continuation unaccounted goals" in rec.getMessage()]
    assert len(warnings) == 1


def test_suggested_project_plan_summary_includes_stored_steps(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path / "state")
    plan = create_project_plan(
        board,
        project_id="proj_suggested",
        title="Suggested steps",
        owner="swe",
        steps=[
            {"key": "s1", "title": "Design", "brief": "Write design.md", "owner": "swe", "deliverables": ["design.md"]},
            {
                "key": "s2",
                "title": "Build",
                "brief": "Write build.txt",
                "owner": "swe",
                "deliverables": ["build.txt"],
                "depends_on": ["s1"],
            },
        ],
        auto_run=False,
    )
    assert plan["state"] == "suggested"
    assert plan["item_ids"] == []
    summary = get_project_execution_summary(board, "proj_suggested")
    steps = summary["plans"][0]["steps"]
    assert [step["key"] for step in steps] == ["s1", "s2"]
    assert steps[0]["title"] == "Design"
    assert steps[1]["depends_on"] == ["s1"]
    assert steps[0]["deliverables"]
    assert all(step["state"] == "suggested" for step in steps)
    assert "swe" in summary["owners"]

    dismissed = create_project_plan(
        board,
        project_id="proj_suggested",
        title="Dismissed steps",
        owner="qa",
        plan_key="dismissed_steps",
        steps=[{"key": "d1", "title": "Discarded", "brief": "Write discarded.txt", "owner": "qa", "deliverables": ["discarded.txt"]}],
        auto_run=False,
    )
    board.move_plan(dismissed["id"], "dismiss", is_owner=True)
    summary = get_project_execution_summary(board, "proj_suggested")
    by_id = {plan["plan_id"]: plan for plan in summary["plans"]}
    dismissed_view = by_id[dismissed["id"]]
    assert dismissed_view["state"] == "dismissed"
    assert dismissed_view["steps"]
    assert all(step["state"] == "dismissed" for step in dismissed_view["steps"])
    assert dismissed_view["steps"][0]["key"] == "d1"
    assert "qa" not in summary["owners"]
    assert "swe" in summary["owners"]


def test_owner_can_dismiss_failed_board_item(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    item = board.add_item(title="Check release")
    board.move(item.item_id, "take", bot_id="swe")
    board.move(item.item_id, "failed", text="NO-GO")
    with pytest.raises(BoardError):
        board.move(item.item_id, "cancel", actor_kind="bot", actor_id="swe")
    archived = board.move(item.item_id, "cancel", actor_kind="owner", text="Dismiss")
    assert archived.state == "cancelled"
    assert archived.result == "NO-GO"


def test_resolved_goal_clears_only_its_unread_warning(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    for gid in ("old", "active"):
        board.record_orphan_blocker(gid, "missing")
    board.resolve_cleared_orphan_blockers(["active"])
    assert {n["item_id"] for n in _orphan_notes(board) if not n["read"]} == {"goal:active"}
    assert len(_orphan_notes(board)) == 2
