"""Tests for OpenMausBot-inspired AssignmentRuntime, DAG TaskBoard, Dispatcher, CheckBackStore & BotRoster."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from jaeger_orchestration import (
    AssignmentRuntime,
    BoardError,
    BotRoster,
    CheckBackStore,
    TaskBoard,
    TaskBoardDispatcher,
    TurnEvidence,
    parse_check_back_when,
)


def test_assignment_runtime_lifecycle_auto_continue_stall_guard_and_parent_wake(tmp_path: Path) -> None:
    wakes: list[tuple[str, list[dict]]] = []
    rt = AssignmentRuntime(
        tmp_path,
        max_continuations=4,
        on_wake=lambda parent, items: wakes.append((parent.assignment_id, items)),
    )

    # 1. Root parent hands out a child assignment -> parent waits -> child finishes -> parent wakes!
    p = rt.enqueue(assignee="chief", title="Ship Aether render", brief="Coordinate video pipeline")["assignment"]
    rt.start_execution(p["assignment_id"])
    c = rt.enqueue(
        assignee="ops",
        title="Run Wan 2.1 smoke render",
        brief="Submit render on rackpc-lan",
        parent_id=p["assignment_id"],
    )["assignment"]
    # Duplicate active brief under same parent dedupes cleanly
    c_dup = rt.enqueue(
        assignee="ops",
        title="Run Wan 2.1 smoke render",
        brief="Submit render on rackpc-lan",
        parent_id=p["assignment_id"],
    )
    assert c_dup["deduped"] is True
    assert c_dup["assignment"]["assignment_id"] == c["assignment_id"]

    # Parent finishes turn while child is still open -> waiting
    p_end = rt.record_execution_end(p["assignment_id"], verdict="complete", content="Delegated to ops.")
    assert p_end["assignment"]["status"] == "waiting"

    # Child starts, hits step cap WITH real tool progress -> auto-continues in place!
    rt.start_execution(c["assignment_id"])
    c_cont = rt.record_execution_end(
        c["assignment_id"],
        verdict="budget_exhausted",
        content="Submitted render job 3414f342",
        evidence=TurnEvidence(ok_tool_calls=5, steps=20),
        hit_step_cap=True,
    )
    assert c_cont["assignment"]["status"] == "queued"
    assert c_cont["assignment"]["outcome"] == "continue"
    assert c_cont["assignment"]["no_progress_streak"] == 0

    # Child completes on continuation -> parent wakes automatically with verified evidence!
    rt.start_execution(c["assignment_id"])
    c_done = rt.record_execution_end(
        c["assignment_id"],
        verdict="complete",
        content="MP4 verified at /tmp/aether_smoke.mp4",
        evidence=TurnEvidence(ok_tool_calls=2, artifacts=["/tmp/aether_smoke.mp4"], steps=4),
    )
    assert c_done["assignment"]["status"] == "completed"
    assert c_done["woke_parent"] is True
    assert len(wakes) == 1
    assert wakes[0][0] == p["assignment_id"]
    assert wakes[0][1][0]["payload"]["evidence"]["artifacts"] == ["/tmp/aether_smoke.mp4"]
    assert rt.get(p["assignment_id"]).status == "resume"

    # 2. Stall guard: 2 continuations with 0 successful tool calls -> failed(stalled)
    s = rt.enqueue(assignee="coder", title="Stalled check", brief="Do work")["assignment"]
    rt.start_execution(s["assignment_id"])
    r1 = rt.record_execution_end(
        s["assignment_id"], verdict="budget_exhausted", content="Verified ready", evidence=TurnEvidence(ok_tool_calls=0), hit_step_cap=True
    )
    assert r1["assignment"]["status"] == "queued"
    rt.start_execution(s["assignment_id"])
    r2 = rt.record_execution_end(
        s["assignment_id"], verdict="budget_exhausted", content="Still ready", evidence=TurnEvidence(ok_tool_calls=0), hit_step_cap=True
    )
    assert r2["assignment"]["status"] == "failed"
    assert r2["assignment"]["outcome"] == "stalled"
    assert "without successful tool progress" in r2["assignment"]["outcome_detail"]

    # 3. Restart reconciliation: clean cut reruns once; outward-acted NEVER reruns!
    clean_job = rt.enqueue(assignee="coder", title="Clean build", brief="Run pytest")["assignment"]
    rt.start_execution(clean_job["assignment_id"])
    outward_job = rt.enqueue(assignee="ops", title="Push release", brief="Push tag")["assignment"]
    rt.start_execution(outward_job["assignment_id"])
    rt.record_outward_action(outward_job["assignment_id"], "git push")

    rec = rt.reconcile_on_boot()
    assert clean_job["assignment_id"] in rec["rerun"]
    assert outward_job["assignment_id"] in rec["interrupted"]
    assert rt.get(clean_job["assignment_id"]).status == "queued"
    assert rt.get(outward_job["assignment_id"]).status == "failed"
    assert rt.verify_invariants() == []


def test_task_board_dag_dispatcher_later_and_question_resume(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    items = board.add_batch(
        [
            {"key": "render", "title": "Submit Wan 2.1 smoke render", "for_bot": "ops", "priority": 1},
            {"key": "verify", "title": "Download MP4 & run smoke test", "needs": ["render"], "for_bot": "coder", "priority": 1},
        ],
        created_by="chief",
    )
    assert items[0].state == "ready"
    assert items[1].state == "waiting"

    # Cycle detection
    with pytest.raises(BoardError) as exc_info:
        board.add_batch([
            {"key": "a", "title": "A", "needs": ["b"]},
            {"key": "b", "title": "B", "needs": ["a"]},
        ])
    assert exc_info.value.code == "board_cycle"

    started_log: list[tuple[str, str, str]] = []
    active_ids: set[str] = set()

    def _start(item, bot_id, wake_note):
        started_log.append((item.item_id, bot_id, wake_note))
        active_ids.add(item.item_id)
        return True

    disp = TaskBoardDispatcher(
        board=board,
        list_bots=lambda: ["coder", "ops", "researcher"],
        is_bot_free=lambda _b: True,
        is_item_active=lambda iid: iid in active_ids,
        start_item=_start,
        max_concurrent=2,
        lease_grace_s=5.0,
    )

    t0 = 1000.0
    out1 = disp.tick_once(now=t0)
    assert out1["started"] == 1
    assert started_log[0][0] == items[0].item_id
    assert started_log[0][1] == "ops"

    # Ops sets render aside for 5 minutes (later) -> frees ops, wakes at t0 + 305s
    active_ids.discard(items[0].item_id)
    later_item = board.move(items[0].item_id, "later", actor_kind="bot", actor_id="ops", minutes=5, text="Poll prompt_id 3414f342")
    assert later_item.state == "working"
    assert later_item.later_at is not None
    assert "Check back in" in later_item.human_status(now=t0)

    # Tick before due -> nothing woken
    out2 = disp.tick_once(now=t0 + 60.0)
    assert out2["woken"] == 0

    # Tick after due -> wakes ops with note!
    out3 = disp.tick_once(now=later_item.later_at + 1.0)
    assert out3["woken"] == 1
    assert started_log[-1] == (items[0].item_id, "ops", "Poll prompt_id 3414f342")

    # Ops finishes render -> automatically unlocks `verify` (waiting -> ready) and dispatches coder!
    active_ids.discard(items[0].item_id)
    board.move(items[0].item_id, "done", actor_kind="bot", actor_id="ops", text="MP4 rendered OK")
    assert board.get(items[1].item_id).state == "ready"
    out4 = disp.tick_once(now=later_item.later_at + 2.0)
    assert out4["started"] == 1
    assert started_log[-1][0] == items[1].item_id
    assert started_log[-1][1] == "coder"

    # Coder asks owner a question -> needs_person -> owner answers -> ready -> dispatches again!
    active_ids.discard(items[1].item_id)
    asked = board.move(items[1].item_id, "ask", actor_kind="bot", actor_id="coder", text="Keep 832x480 or switch to 720p?")
    assert asked.state == "needs_person"
    assert asked.human_status() == "Needs you"
    answered = board.move(items[1].item_id, "answer", actor_kind="owner", text="Keep 832x480 for smoke tests.")
    assert answered.state == "ready"
    assert "Keep 832x480" in answered.brief


def test_check_back_store_and_bot_roster(tmp_path: Path) -> None:
    now = 1_800_000_000.0
    assert abs(parse_check_back_when("in 10 minutes", now=now) - (now + 600.0)) < 1.0
    assert abs(parse_check_back_when("in 2 hours", now=now) - (now + 7200.0)) < 1.0

    cb = CheckBackStore(tmp_path)
    item = cb.schedule(when="in 5 minutes", note="Check ComfyUI render output", now=now)
    assert item.status == "pending"
    assert cb.claim_due(now=now + 60.0) == []
    fired = cb.claim_due(now=now + 305.0)
    assert len(fired) == 1 and fired[0].check_id == item.check_id
    assert cb.claim_due(now=now + 400.0) == []

    roster = BotRoster(tmp_path)
    bots = roster.list_bots()
    assert {b.bot_id for b in bots} >= {"coder", "ops", "researcher", "creator"}
    assert roster.pick_best_bot("Check ComfyUI VRAM on rackpc-lan via SSH").bot_id == "ops"
    assert roster.pick_best_bot("Fix pytest failure in runtime.py").bot_id == "coder"
    custom = roster.upsert(name="Video Engineer", specialty="Wan 2.1 and LTX-2.5 pipelines")
    assert custom.bot_id == "video-engineer"
    assert roster.get("video-engineer") is not None


def test_check_back_semantic_dedupe_chain_cap_backoff_and_goal_cancel(tmp_path: Path) -> None:
    now = 1_800_000_000.0
    cb = CheckBackStore(tmp_path)

    # Rephrased polls against the same ComfyUI endpoint collapse onto ONE pending check-back
    c1 = cb.schedule(
        when="in 2 minutes",
        note="Poll http://127.0.0.1:8188/history/26d94616-5702-4949-a1a1-45b783779dc2 pending #257",
        goal_id="aether_video_build",
        now=now,
    )
    c2 = cb.schedule(
        when="in 3 minutes",
        note="Re-poll http://127.0.0.1:8188/history/7417b046-4db8-4933-bc1e-0ee9fa13c51d pending #258, #261",
        goal_id="aether_video_build",
        now=now + 5.0,
    )
    assert c2.check_id == c1.check_id
    assert len(cb.list_items(status="pending")) == 1

    # Chain cap + exponential backoff: firing 3 times (max_attempts=3) blocks the 4th re-schedule
    t = now
    for attempt_idx in range(1, 4):
        item = cb.schedule(
            when="in 1 minute",
            note=f"Poll http://127.0.0.1:8188/queue attempt {attempt_idx}",
            goal_id="g_cap",
            max_attempts=3,
            now=t,
        )
        assert item.attempt == attempt_idx
        if attempt_idx == 2:
            assert item.due_at >= t + 300.0  # >= 5m backoff floor
        if attempt_idx == 3:
            assert item.due_at >= t + 900.0  # >= 15m backoff floor
        t = item.due_at + 1.0
        fired = cb.claim_due(now=t, limit=5)
        assert any(f.check_id == item.check_id for f in fired)

    with pytest.raises(ValueError, match="chain cap reached"):
        cb.schedule(
            when="in 1 minute",
            note="Poll http://127.0.0.1:8188/queue attempt 4",
            goal_id="g_cap",
            max_attempts=3,
            now=t + 1.0,
        )

    # Goal cascade cancellation cancels all pending check-backs for that goal
    cb.schedule(when="in 10 minutes", note="Watch rack render", goal_id="g_stop", now=t)
    assert cb.cancel_for_goal("g_stop") == 1
    assert cb.cancel_for_goal("g_stop") == 0


def test_assignment_runtime_readonly_poll_stall_and_goal_cancel(tmp_path: Path) -> None:
    rt = AssignmentRuntime(tmp_path, max_continuations=5)
    a = rt.enqueue(assignee="ops", title="Poll dead queue", brief="curl queue", goal_id="g_poll")["assignment"]

    # Two read-only polling continuations stall even though ok_tool_calls > 0
    rt.start_execution(a["assignment_id"])
    r1 = rt.record_execution_end(
        a["assignment_id"],
        verdict="budget_exhausted",
        content="Queue still running #56",
        evidence=TurnEvidence(ok_tool_calls=6, mutating_tool_calls=0, readonly_poll_only=True, steps=10),
        hit_step_cap=True,
    )
    assert r1["assignment"]["status"] == "queued"
    assert r1["assignment"]["no_progress_streak"] == 1

    rt.start_execution(a["assignment_id"])
    r2 = rt.record_execution_end(
        a["assignment_id"],
        verdict="budget_exhausted",
        content="Queue still running #56",
        evidence=TurnEvidence(ok_tool_calls=6, mutating_tool_calls=0, readonly_poll_only=True, steps=10),
        hit_step_cap=True,
    )
    assert r2["assignment"]["status"] == "failed"
    assert r2["assignment"]["outcome"] == "stalled"
    assert "read-only polling" in r2["assignment"]["outcome_detail"]

    # cancel_for_goal cancels active queued assignments linked to a goal
    q = rt.enqueue(assignee="coder", title="Queued work", brief="Do thing", goal_id="g_cancel")["assignment"]
    cancelled = rt.cancel_for_goal("g_cancel", reason="Goal paused")
    assert q["assignment_id"] in cancelled
    assert rt.get(q["assignment_id"]).status == "cancelled"
