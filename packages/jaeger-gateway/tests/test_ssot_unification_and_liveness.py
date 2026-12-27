"""Non-mocked end-to-end regression tests for SSOT unification, liveness pause/heartbeats,
reactive parent wakeup, anti-fake-diff gating, update_steps, and clickable clarifications.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from jaeger_gateway.canonical_ws_helpers import translate_hub_event
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.assignment_coordinator import (
    enabled_specialist,
    list_dispatchable_specialists,
    on_goal_status_changed,
    sync_goal_from_task_board,
)
from jaeger_gateway.runtime_modules.execution_mode_service import (
    get_effective_session_mode,
    set_session_mode,
)
from jaeger_gateway.runtime_modules.instance_lock import GatewayInstanceLock
from jaeger_gateway.runtime_modules.reactive_wake_coordinator import (
    MAX_REACTIVE_WAKE_DEPTH,
    detect_unexecuted_prose_diff,
)
from jaeger_gateway.runtime_modules.slash_catalog import (
    extract_inline_slash_commands,
    list_slash_commands,
)
from jaeger_gateway.runtime_modules.turn_model_router import infer_model_provider
from jaeger_loop import (
    ACTIVE_LIVENESS_WATCHDOG,
    AgentMode,
    TurnLivenessWatchdog,
    pause_active_liveness_watchdog,
)
from jaeger_models import ReplayModel, bind_activity_heartbeat, emit_activity_heartbeat
from jaeger_orchestration import KanbanBoard


def test_board_sqlite_ssot_migration_and_reassignment(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    legacy_db = state_dir / "board.sqlite3"
    legacy_board = KanbanBoard(legacy_db)
    card = legacy_board.create_card("Legacy backlog card", notes="Migrate cleanly", column="todo")

    ws = tmp_path / "ws"
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=state_dir, workspace=ws, portable_core=True)
    try:
        migrated = next((c for c in rt.board.list_cards() if c.card_id == card.card_id), None)
        assert migrated is not None and migrated.title == "Legacy backlog card"
        # Passive KanbanBoard migration must never pollute active DAG TaskBoard items
        assert rt.task_board.list_items() == []

        tb_item = rt.task_board.add_batch([
            {
                "title": "Audit gateway routes",
                "brief": "Inspect /v1/commands",
                "for_bot": "coder",
                "priority": 1,
            }
        ])[0]
        reassigned = rt.task_board.reassign_item(tb_item.item_id, "reliability_auditor")
        assert reassigned.for_bot == "reliability_auditor"

        # When roster has an active specialist, Tier-1 built-ins & legacy aliases resolve cleanly
        rt.bot_roster.upsert(bot_id="systems_principal", name="Rivet", specialty="Core systems engineering", enabled=True)
        assert enabled_specialist(rt, "coder") is not None
        assert enabled_specialist(rt, "systems_principal") is not None
        assert len(list_dispatchable_specialists(rt)) >= 5
    finally:
        rt.close()


def test_goal_checkpoint_preservation_and_task_board_lifecycle_sync(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        goal = rt.learning.upsert_goal(
            domain="engineering",
            title="Ship unified board",
            status="active",
            checkpoint={"phase": "step_1", "verified": True},
        )
        # Updating notes with checkpoint=None must preserve existing checkpoint_json
        updated = rt.learning.upsert_goal(
            goal_id=goal.goal_id,
            domain="engineering",
            title="Ship unified board",
            status="active",
            checkpoint=None,
            notes="Progressing well",
        )
        assert updated.checkpoint.get("phase") == "step_1"

        item = rt.task_board.add_batch([
            {
                "title": "Finish board sync",
                "goal_id": goal.goal_id,
                "for_bot": "systems_principal",
            }
        ])[0]
        rt.task_board.move(item.item_id, "take", actor_kind="dispatcher", bot_id="systems_principal")
        rt.task_board.move(item.item_id, "done", text="Verified board sync")
        assert sync_goal_from_task_board(rt, goal.goal_id) is True
        reloaded = next(g for g in rt.learning.list_goals(status=None) if g.goal_id == goal.goal_id)
        assert reloaded.status == "completed"

        # Abandoning an active goal cascade-cancels its open TaskBoard items
        goal2 = rt.learning.upsert_goal(domain="engineering", title="Obsolete spike", status="active")
        item2 = rt.task_board.add_batch([
            {"title": "Spike task", "goal_id": goal2.goal_id, "for_bot": "systems_principal"}
        ])[0]
        cascade = on_goal_status_changed(rt, goal2.goal_id, "abandoned")
        assert cascade["cancelled_board_items"] == 1
        assert rt.task_board.get(item2.item_id).state == "cancelled"
    finally:
        rt.close()


@pytest.mark.parametrize(
    "prompt_text",
    [
        "/goal Ship a verified auth configuration fix",
        "Please investigate the failing endpoint and /goal ship a verified fix",
        "Context attached — run /teamwork across backend and frontend modules",
    ],
)
def test_slash_catalog_ssot_and_inline_goal_mode_unstick(tmp_path: Path, prompt_text: str) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        catalog = list_slash_commands(rt=rt)
        names = {c["name"].lstrip("/") for c in catalog["commands"]}
        assert {"goal", "plan", "teamwork", "tools", "clear", "effort", "agents"} <= names

        parsed = extract_inline_slash_commands(prompt_text, rt=rt)
        assert parsed["force_agent_mode"] is True
        assert "update_steps" in parsed["promoted_tools"]

        sid = rt.store.main_chat_session()["session_id"]
        set_session_mode(rt, sid, "plan")
        assert get_effective_session_mode(rt, sid) == AgentMode.PLAN
        rt.model = ReplayModel([
            {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_u1",
                        "name": "update_steps",
                        "arguments": {
                            "steps": [
                                {"title": "Inspect target", "status": "done"},
                                {"title": "Write fix", "status": "in_progress"},
                            ]
                        },
                    },
                    {
                        "id": "call_w1",
                        "name": "write_file",
                        "arguments": {"path": "verified_fix.txt", "content": "fixed\n"},
                    },
                ],
            },
            {"content": "Completed and verified fix. <!-- GOAL_COMPLETE -->"},
        ])
        rid, fut = rt.coordinator.submit(sid, prompt_text)
        res = fut.result(timeout=15.0)
        assert res.get("verdict") == "complete", res
        # /goal or /teamwork automatically unstuck PLAN -> AGENT so write_file succeeded!
        assert get_effective_session_mode(rt, sid) == AgentMode.AGENT
        assert (ws / "verified_fix.txt").read_text(encoding="utf-8") == "fixed\n"

        # Verify todo.updated was published and translates cleanly to canonicaljaeger-gateway-v1 wire event
        hub_events = rt.hub.replay_after(sid)
        todo_evs = [ev for ev in hub_events if ev.get("event") == "todo.updated"]
        assert todo_evs, f"Expected todo.updated in {hub_events}"
        translated = translate_hub_event(todo_evs[-1])
        assert translated is not None and translated[0] == "todo.updated"
        assert translated[1]["steps"][1]["status"] == "in_progress"
    finally:
        rt.close()


def test_liveness_watchdog_pause_and_streaming_activity_heartbeat() -> None:
    clock = [100.0]
    fired: list[str] = []
    wd = TurnLivenessWatchdog(
        session_id="sess_test_liveness",
        timeout_s=10.0,
        poll_s=1.0,
        generation=3,
        on_timeout=lambda _snap, reason: fired.append(reason),
        awake_clock=lambda: clock[0],
    )
    tok = ACTIVE_LIVENESS_WATCHDOG.set(wd)
    try:
        with pause_active_liveness_watchdog():
            assert wd.is_paused is True
            clock[0] += 120.0
            assert wd._check_once() is None  # Human wait never triggers stall timeout!
        assert wd.is_paused is False

        touches: list[str] = []
        with bind_activity_heartbeat(touches.append):
            emit_activity_heartbeat("codex_sse:response.function_call_arguments.delta")
        assert touches == ["codex_sse:response.function_call_arguments.delta"]

        clock[0] += 15.0
        triggered = wd._check_once()
        assert triggered is not None and triggered[0].generation == 3
    finally:
        ACTIVE_LIVENESS_WATCHDOG.reset(tok)
        wd.stop()


def test_unexecuted_prose_diff_detector_and_provider_inference() -> None:
    fake_patch = (
        "Applied the fix cleanly:\n"
        "```diff\n"
        "diff --git a/app.py b/app.py\n"
        "--- a/app.py\n"
        "+++ b/app.py\n"
        "@@ -1,2 +1,2 @@\n"
        "-old\n"
        "+new\n"
        "```"
    )
    assert detect_unexecuted_prose_diff(fake_patch, read_only=False, mutating_tool_calls=0) is not None
    assert detect_unexecuted_prose_diff(fake_patch, read_only=False, mutating_tool_calls=1) is None
    assert detect_unexecuted_prose_diff(fake_patch, read_only=True, mutating_tool_calls=0) is None
    assert detect_unexecuted_prose_diff("Proposed diff (blocked on approval):\n" + fake_patch, read_only=False, mutating_tool_calls=0) is None

    assert infer_model_provider("codex:gpt-5.4") == "codex_cli"
    assert infer_model_provider("agy-acp:gemini-2.5-pro") == "antigravity_acp"
    assert infer_model_provider("claude:claude-sonnet-4-6") == "claude_cli"


def test_clarification_option_coercion_and_reactive_wake_depth_cap(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        sid = rt.store.main_chat_session()["session_id"]
        opened = rt.store.clarifications.open(
            sid,
            1,
            {
                "question": "Which database mode should we use?",
                "options": ["(Recommended) SQLite WAL", "In-memory test DB"],
            },
        )
        opts = opened["clarify"]["options"]
        assert len(opts) == 2
        assert opts[0]["recommended"] is True
        assert opts[0]["label"] == "SQLite WAL"

        # Reactive wake enforces MAX_REACTIVE_WAKE_DEPTH and resets on human turn
        rt.reactive_wake._depths[sid] = MAX_REACTIVE_WAKE_DEPTH
        assert rt.reactive_wake._can_wake(sid) is False
        rt.reactive_wake.note_turn_started(sid, is_reactive=False)
        assert rt.reactive_wake.current_depth(sid) == 0
        assert rt.reactive_wake._can_wake(sid) is True
    finally:
        rt.close()


def test_instance_lock_syncs_and_cleans_gateway_pidfile(tmp_path: Path) -> None:
    lock = GatewayInstanceLock(tmp_path, port=33418)
    pidfile = tmp_path / "run" / "gateway.pid"
    lock.acquire()
    assert pidfile.is_file()
    assert int(pidfile.read_text(encoding="utf-8").strip()) == os.getpid()
    lock.release()
    assert not pidfile.exists()


@pytest.mark.parametrize('checkpoint', [
    {'verified': False, 'remaining': ['verify restore']},
    {'verified': True, 'remaining': ['verify restore']},
    {'verified': False}, {}, {'verified': 'false'},
])
def test_board_done_is_not_goal_acceptance(tmp_path: Path, checkpoint: dict) -> None:
    ws = tmp_path / 'ws'
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / 'state', workspace=ws, portable_core=True)
    try:
        goal = rt.learning.upsert_goal(domain='engineering', title='Guide and restore',
                                       status='active', checkpoint=checkpoint)
        item = rt.task_board.add_batch([dict(title='Write guide', goal_id=goal.goal_id,
                                             for_bot='systems_principal')])[0]
        rt.task_board.move(item.item_id, 'take', actor_kind='dispatcher', bot_id='systems_principal')
        rt.task_board.move(item.item_id, 'done', text='Guide written')
        assert not sync_goal_from_task_board(rt, goal.goal_id)
        saved = next(g for g in rt.learning.list_goals(status=None) if g.goal_id == goal.goal_id)
        assert saved.status == 'active'
        assert saved.checkpoint == checkpoint
    finally:
        rt.close()


def test_unfinished_task_outside_board_page(tmp_path: Path) -> None:
    ws = tmp_path / 'ws'
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / 'state', workspace=ws, portable_core=True)
    try:
        goal = rt.learning.upsert_goal(domain='engineering', title='Large project',
                                       status='active', checkpoint={'verified': True})
        for i in range(102):
            item = rt.task_board.add_batch([dict(title=f'Step {i}', goal_id=goal.goal_id,
                                                 for_bot='systems_principal')])[0]
            if i == 0:
                continue
            rt.task_board.move(item.item_id, 'take', actor_kind='dispatcher', bot_id='systems_principal')
            rt.task_board.move(item.item_id, 'done', text='Done')
        assert not sync_goal_from_task_board(rt, goal.goal_id)
    finally:
        rt.close()
