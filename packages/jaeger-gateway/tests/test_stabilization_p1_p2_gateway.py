"""Real-execution regression tests for P1 settlement/watchdog & P2 gateway observability.

Covers:
1. ReactiveWakeCoordinator.on_board_group_settled waking when downstream waiting items are
   blocked by a failed prerequisite (preventing silent deadlock).
2. subagent_completion downgrading unexecuted prose diffs on non-read-only workers from
   completed to failed/incomplete with honest verification_status.
3. E-Stop enforcement blocking board continuation slices in board_worker_coordinator.
4. Bounded goal watchdog nudging in assignment_reporting pausing stagnant goals after the cap.
5. worker_activity distinguishing permanent owner_agent vs temporary worker_id, global vs
   conversation scope, activity_state, and reconciling stale "running" rows.
6. live_work_wiring + live_work_sources populating session_id/scope and pruning stale
   open tools & waiting approvals on terminal events.
"""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from jaeger_events import EventBus
from jaeger_gateway.core_groups_store import CoreGroupStore
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.runtime_modules.assignment_reporting import (
    _reconcile_stalled_active_goals,
)
from jaeger_gateway.runtime_modules.board_worker_coordinator import (
    _settle_working_board_item,
)
from jaeger_gateway.runtime_modules.live_work_sources import (
    open_tools_map,
)
from jaeger_gateway.runtime_modules.live_work_sources import (
    subagents as live_work_subagents,
)
from jaeger_gateway.runtime_modules.live_work_wiring import install_live_work
from jaeger_gateway.runtime_modules.reactive_wake_coordinator import (
    ReactiveWakeCoordinator,
)
from jaeger_gateway.runtime_modules.subagent_completion import (
    _make_delegate_on_done,
    _mirror_group_handoff,
)
from jaeger_gateway.runtime_modules.worker_activity import (
    worker_activity,
    worker_detail,
)
from jaeger_gateway.store import GatewayStore
from jaeger_orchestration import CheckBackStore
from jaeger_orchestration.assignment_runtime import TurnEvidence
from jaeger_orchestration.task_board import TaskBoard


def test_worker_handoff_mirrors_only_to_active_origin_group(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    groups = CoreGroupStore(store)
    groups.create_group(name="Origin", group_id="grp_origin", members=[
        {"member_id": "jaeger", "kind": "agent", "display_name": "Jaeger"},
        {"member_id": "alpha", "kind": "agent", "display_name": "Alpha"},
    ])
    groups.create_group(name="Other", group_id="grp_other")
    session = store.create_session(title="Origin", metadata={"kind": "group", "group_id": "grp_origin"})
    sid = session["session_id"]
    origin = SimpleNamespace(matches=lambda _rt: True)
    rt = SimpleNamespace(store=store, governor=SimpleNamespace(snapshot=lambda: {"estop_active": False}))

    def mirror() -> None:
        _mirror_group_handoff(rt, origin=origin, session_id=sid, group_id_at_launch="grp_origin", handoff_id="handoff_1",
                              role="alpha", title="Verify", summary="Checks passed",
                              verdict="complete", steps=3)

    mirror()
    mirror()  # Idempotent after a callback retry.
    assert len(groups.list_messages("grp_origin") or []) == 1
    assert groups.list_messages("grp_other") == []
    assert (groups.list_messages("grp_origin") or [])[0]["sender_id"] == "jaeger"
    groups.remove_member("grp_origin", "jaeger")
    _mirror_group_handoff(rt, origin=origin, session_id=sid, group_id_at_launch="grp_origin", handoff_id="handoff_2",
                          role="alpha", title="Verify", summary="After revocation",
                          verdict="complete", steps=3)
    assert len(groups.list_messages("grp_origin") or []) == 1
    groups.upsert_member("grp_origin", {"member_id": "jaeger", "kind": "agent", "display_name": "Jaeger"})
    rt.governor = SimpleNamespace(snapshot=lambda: {"estop_active": True})
    _mirror_group_handoff(rt, origin=origin, session_id=sid, group_id_at_launch="grp_origin", handoff_id="handoff_3",
                          role="alpha", title="Verify", summary="While stopped",
                          verdict="complete", steps=3)
    assert len(groups.list_messages("grp_origin") or []) == 1


def test_reactive_wake_fires_when_waiting_items_are_dependency_blocked(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    board = TaskBoard(tmp_path / "board.sqlite3")
    submitted: list[dict[str, Any]] = []
    store.create_session(title="Dispatch", session_id=store.dispatch_id)
    items = board.add_batch(
        [
            {"key": "a", "title": "Build module", "for_bot": "alpha", "goal_id": "goal_wake", "task_key": "a"},
            {
                "key": "b",
                "title": "Integrate module",
                "for_bot": "ares",
                "needs": ["a"],
                "goal_id": "goal_wake",
                "task_key": "b",
            },
        ]
    )
    item_a = next(i for i in items if i.task_key == "a")
    claimed = board.move(item_a.item_id, "take", actor_kind="dispatcher", bot_id="alpha")
    board.move(item_a.item_id, "failed", actor_kind="dispatcher", expected_attempt=claimed.attempts, text="Build error")

    coord = SimpleNamespace(
        _closed=False,
        submit=lambda session_id, text, **kw: submitted.append({"session_id": session_id, "text": text, **kw}),
    )
    rt = SimpleNamespace(
        _closed=False,
        store=store,
        task_board=board,
        coordinator=coord,
        governor=SimpleNamespace(snapshot=lambda: {"estop_active": False}),
        subagents=None,
        _subagent_meta={},
    )
    wake = ReactiveWakeCoordinator(rt, debounce_s=0.05)
    try:
        scheduled = wake.on_board_group_settled(
            goal_id="goal_wake",
            item_id=item_a.item_id,
            title="Build module",
            state="failed",
            summary="Build error",
        )
        assert scheduled is True
        deadline = time.monotonic() + 2.0
        while not submitted and time.monotonic() < deadline:
            time.sleep(0.02)
        assert len(submitted) == 1
        assert "blocked" in submitted[0]["text"].lower()
    finally:
        wake.close()


def test_subagent_completion_downgrades_unexecuted_prose_diff_to_failed(tmp_path: Path) -> None:
    hub_events: list[tuple[str, str, dict[str, Any]]] = []
    rt = SimpleNamespace(
        _subagent_meta={"sub_alpha_fake": {"status": "running", "role": "alpha", "title": "Patch bug"}},
        global_bus=GlobalEventBus(),
        hub=SimpleNamespace(publish=lambda sid, ev, payload: hub_events.append((sid, ev, dict(payload)))),
        events=EventBus(),
        store=None,
        reactive_wake=None,
        dossier=None,
        telemetry=None,
    )
    on_done = _make_delegate_on_done(
        rt,
        t0=time.monotonic() - 1.0,
        clean_role="alpha",
        clean_task="Fix bug in engine.py",
        read_only=False,
        wait=True,
        goal_id="goal_diff",
        task_title="Patch bug",
        target_workspace=tmp_path,
        wt_manager=None,
        worktree_info=None,
        origin=None,
        origin_session="sess_origin_1",
        origin_group_id="",
        handoff_target=None,
        handoff_id="",
        spawn_request_id="",
        can_mirror=lambda: False,
    )
    on_done(
        {
            "agent_id": "sub_alpha_fake",
            "status": "completed",
            "verdict": "complete",
            "steps": 1,
            "content": "Applied fix:\n```diff\ndiff --git a/engine.py b/engine.py\n--- a/engine.py\n+++ b/engine.py\n@@ -1,1 +1,1 @@\n-old\n+new\n```",
            "tool_results": [],
        }
    )

    assert rt._subagent_meta["sub_alpha_fake"]["status"] == "failed"
    assert rt._subagent_meta["sub_alpha_fake"]["verdict"] == "incomplete"
    done_events = [p for _sid, ev, p in hub_events if ev == "subagent.failed"]
    assert len(done_events) == 1
    ev_payload = done_events[0]
    assert ev_payload["unexecuted_diff_warning"] is True
    assert ev_payload["evidence_verified"] is False
    assert ev_payload["verification_status"] == "failed"


def test_board_worker_coordinator_respects_estop_before_continuing_slice(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path / "board.sqlite3")
    items = board.add_batch([{"key": "s1", "title": "Multi-slice task", "for_bot": "alpha", "goal_id": "g_estop"}])
    item = board.move(items[0].item_id, "take", actor_kind="dispatcher", bot_id="alpha")
    rt = SimpleNamespace(
        task_board=board,
        governor=SimpleNamespace(snapshot=lambda: {"estop_active": True}),
        _active_board_items={item.item_id: "sub_alpha_1"},
    )
    returned_early = _settle_working_board_item(
        rt,
        item,
        bot_id="alpha",
        assignment_id="asg_1",
        asg={"outcome": "continue", "status": "queued", "outcome_detail": "slice 1 done"},
        ev=TurnEvidence(ok_tool_calls=2),
        agent_id="sub_alpha_1",
        summary="slice 1 done",
        needs_q="",
    )
    assert returned_early is True
    assert item.item_id not in rt._active_board_items
    updated = board.get(item.item_id)
    assert updated is not None
    assert updated.state == "ready"
    events = board.list_events(item_id=item.item_id, limit=10)
    assert any("e-stop" in str(ev.get("summary") or "").lower() or "e-stop" in str(ev.get("payload") or "").lower() for ev in events)


def test_goal_watchdog_bounds_consecutive_nudges_and_pauses_stagnant_goal(tmp_path: Path) -> None:
    cb = CheckBackStore(tmp_path / "cb.sqlite3")

    class _Goal:
        def __init__(self, checkpoint: dict[str, Any]) -> None:
            self.goal_id = "goal_stagnant"
            self.domain = "engineering"
            self.title = "Stagnant Goal"
            self.status = "active"
            self.priority = 5
            self.checkpoint = checkpoint
            self.notes = ""
            self.updated_at = 100.0

    goal = _Goal({"last_auto_at": 100.0, "last_watchdog_nudge_at": 500.0, "watchdog_nudges_without_progress": 3})

    def _upsert(**kwargs: Any) -> None:
        goal.status = kwargs["status"]
        goal.checkpoint = dict(kwargs["checkpoint"])

    rt = SimpleNamespace(
        learning=SimpleNamespace(
            list_goals=lambda status="active", limit=16: [goal] if goal.status == "active" else [],
            upsert_goal=_upsert,
        ),
        check_backs=cb,
        assignments=SimpleNamespace(list_assignments=lambda **kw: []),
        task_board=None,
        plans=None,
        store=SimpleNamespace(dispatch_id="sess_dispatch"),
    )
    nudged = _reconcile_stalled_active_goals(rt, now=5000.0, cooldown_s=1800.0, max_watchdog_nudges=3)
    assert nudged is False
    assert goal.status == "paused"
    assert goal.checkpoint["verdict"] == "watchdog_stalled_no_progress"
    assert goal.checkpoint["needs_owner_decision"] is True
    assert cb.list_items(status="pending") == []


def test_worker_activity_separates_owner_vs_worker_id_scope_and_reconciles_stale_running(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    events = EventBus()
    conv_sid = store.create_session(title="Feature chat", session_id="sess_feature_1")["session_id"]
    # Stale running row that already emitted turn.complete
    events.publish("step.model_start", {}, session_id="sub_alpha_stale")
    events.publish("turn.complete", {}, session_id="sub_alpha_stale")
    # Live executing row in a conversation
    events.publish("tool.result", {"tool": "edit_file", "ok": True}, session_id="sub_alpha_live")
    # Live thinking row running globally (no origin_session)
    events.publish("step.model_start", {}, session_id="sub_ares_global")

    records = {
        "sub_alpha_stale": {
            "agent_id": "sub_alpha_stale",
            "role": "alpha",
            "title": "Stale run",
            "started_at": 100.0,
            "finished_at": None,
            "status": "running",
            "steps": 2,
        },
        "sub_alpha_live": {
            "agent_id": "sub_alpha_live",
            "role": "alpha",
            "title": "Live run",
            "started_at": 110.0,
            "finished_at": None,
            "status": "running",
            "steps": 1,
        },
        "sub_ares_global": {
            "agent_id": "sub_ares_global",
            "role": "ares",
            "title": "Global audit",
            "started_at": 120.0,
            "finished_at": None,
            "status": "running",
            "steps": 1,
        },
    }
    subagents = SimpleNamespace(
        list_agents=lambda include_completed=True, limit=24: list(records.values()),
        get_agent=lambda aid: records.get(aid),
        effective_profile=lambda aid: None,
        result_ready=lambda aid: aid == "sub_alpha_stale",
    )
    rt = SimpleNamespace(
        store=store,
        events=events,
        subagents=subagents,
        _subagent_meta={
            "sub_alpha_stale": {"origin_session": conv_sid},
            "sub_alpha_live": {"origin_session": conv_sid},
            "sub_ares_global": {},
        },
    )

    act = worker_activity(rt)
    by_id = {r["worker_id"]: r for r in act["subagents"]}

    stale = by_id["sub_alpha_stale"]
    assert stale["owner_agent"] == "alpha"
    assert stale["is_temporary"] is True
    assert stale["status"] == "completed"
    assert stale["activity_state"] == "completed"

    detail = worker_detail(rt, "sub_alpha_stale")
    assert detail["subagent"]["can_stop"] is False
    assert detail["subagent"]["can_resume"] is True

    live = by_id["sub_alpha_live"]
    assert live["owner_agent"] == "alpha"
    assert live["scope"] == "conversation"
    assert live["origin_session"] == conv_sid
    assert live["activity_state"] == "executing"

    glob = by_id["sub_ares_global"]
    assert glob["owner_agent"] == "ares"
    assert glob["scope"] == "global"
    assert glob["activity_state"] == "thinking"


def test_live_work_wiring_reconciles_stale_open_tools_and_preserves_scope(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    bus = GlobalEventBus()
    hub = SimpleNamespace(publish=lambda *a, **k: None)
    sid = store.create_session(title="Live work chat", session_id="sess_lw_1")["session_id"]
    active_list: list[dict[str, Any]] = [
        {
            "agent_id": "sub_alpha_lw",
            "role": "alpha",
            "status": "running",
            "title": "Check tests",
            "started_at": 100.0,
        }
    ]
    rt = SimpleNamespace(
        store=store,
        hub=hub,
        global_bus=bus,
        coordinator=None,
        state_dir=tmp_path,
        module_status=None,
        task_board=None,
        subagents=SimpleNamespace(list_agents=lambda include_completed=False, limit=64: list(active_list)),
        _subagent_meta={"sub_alpha_lw": {"origin_session": sid}},
    )
    install_live_work(rt)

    # Simulate open tool + waiting approval on the running subagent
    open_tools_map(rt)["sub_alpha_lw"] = {
        "call_1": {"call_id": "call_1", "tool": "shell", "file": "", "summary": "", "started_at": 101.0}
    }
    rt._live_work_waiting.add("sub_alpha_lw")

    runs = live_work_subagents(rt)
    assert len(runs) == 1
    assert runs[0]["session_id"] == sid
    assert runs[0]["owner_agent"] == "alpha"
    assert runs[0]["worker_id"] == "sub_alpha_lw"
    assert runs[0]["scope"] == "conversation"

    # Terminal event clears open_tools and waiting_approvals immediately
    active_list.clear()
    bus.publish("subagent.failed", {"agent_id": "sub_alpha_lw", "role": "alpha", "status": "failed"})
    assert "sub_alpha_lw" not in open_tools_map(rt)
    assert "sub_alpha_lw" not in rt._live_work_waiting

    # Even if a stale entry lingered without an event, live_work_subagents reconciles it
    open_tools_map(rt)["sub_orphan_999"] = {"c": {"call_id": "c", "tool": "read_file", "started_at": 50.0}}
    assert live_work_subagents(rt) == []
    assert "sub_orphan_999" not in open_tools_map(rt)
