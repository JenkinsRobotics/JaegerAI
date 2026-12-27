"""Deterministic Phase 3 Codex/Antigravity /plan parity & UX-01..08 regression tests."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from jaeger_gateway.compat.hermes.phone_api_kanban import _KanbanStore
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.autonomy_http_service import autonomy_subagents_http
from jaeger_gateway.runtime_modules.execution_mode_service import get_effective_session_mode, set_session_mode
from jaeger_gateway.runtime_modules.slash_catalog import extract_inline_slash_commands
from jaeger_gateway.runtime_modules.slash_commands import try_slash_command
from jaeger_orchestration import BoardError, TaskBoard


def test_unified_plan_mode_persists_across_restart_and_proceed_exits_plan(tmp_path: Path) -> None:
    """R3-01: Bare /plan persists visible PLAN mode across restart; Proceed ('run') exits PLAN -> AGENT."""
    state_dir = tmp_path / "state"
    ws = tmp_path / "ws"
    rt = ModularGatewayRuntime(workspace=ws, state_dir=state_dir)
    try:
        sid = rt.store.main_chat_session()["session_id"]
        gen = rt.hub.open_generation(sid)
        res = try_slash_command(rt, sid, "/plan", gen, rt.hub)
        assert res is not None
        assert res["mode"]["mode"] == "plan"
        assert get_effective_session_mode(rt, sid).value == "plan"

        # Simulate fresh runtime after Gateway restart (empty in-memory _session_modes).
        rt._session_modes.clear()  # noqa: SLF001
        assert get_effective_session_mode(rt, sid).value == "plan"

        # Propose a reviewable work plan tied to this session, then cancel -> mode stays plan.
        plan = rt.task_board.suggest_plan(
            title="Refactor auth",
            reason="Owner requested plan",
            source={"kind": "inferred", "session_id": sid, "request_id": "req_p1", "message_id": 1},
            items=[
                {
                    "key": "s1",
                    "title": "Update auth",
                    "brief": "Edit auth.py",
                    "for_bot": "systems_principal",
                    "completion": {"artifacts": ["reports/auth_plan.md"]},
                }
            ],
        )
        out_run = autonomy_subagents_http(rt, "plan_move", {"plan_id": plan["id"], "move": "run"})
        assert out_run["ok"] is True
        assert get_effective_session_mode(rt, sid).value == "agent"

        # Cancelling/dismissing a plan must NOT leave plan mode prematurely.
        set_session_mode(rt, sid, "plan")
        plan2 = rt.task_board.suggest_plan(
            title="Another plan",
            reason="Owner requested plan",
            source={"kind": "inferred", "session_id": sid, "request_id": "req_p2", "message_id": 2},
            items=[
                {
                    "key": "s1",
                    "title": "Step 1",
                    "brief": "Edit x.py",
                    "for_bot": "systems_principal",
                    "completion": {"artifacts": ["reports/other_plan.md"]},
                }
            ],
        )
        out_cancel = autonomy_subagents_http(rt, "plan_move", {"plan_id": plan2["id"], "move": "dismiss"})
        assert out_cancel["ok"] is True
        assert get_effective_session_mode(rt, sid).value == "plan"
    finally:
        rt.close()


@pytest.mark.parametrize(
    "prompt,expected_deferred",
    [
        ("/plan /fix repair login crash", ("/fix",)),
        ("/plan /goal ship reliable sync", ("/goal",)),
        ("/ship /plan update deployment script", ("/ship",)),
    ],
)
def test_mixed_plan_and_mutating_commands_always_plan_read_only_first(
    prompt: str, expected_deferred: tuple[str, ...]
) -> None:
    """R3-01: Mixing /plan with /fix, /goal, or /ship never silently clears read_only_turn."""
    parsed = extract_inline_slash_commands(prompt)
    assert parsed is not None
    assert parsed["read_only_turn"] is True
    assert parsed["plan_review_only"] is True
    assert parsed["force_agent_mode"] is False
    assert parsed["mixed_mutating_deferred"] == expected_deferred


def test_mobile_kanban_projects_board_labeled_items_and_propagates_transition_errors(tmp_path: Path) -> None:
    """UX-07 & UX-08: Non-default boards project matching TaskBoard items; invalid transitions raise BoardError."""
    tb = TaskBoard(tmp_path)
    item = tb.add_item(
        title="Scoped board task",
        brief="Belongs to ops board",
        for_bot="systems_principal",
        labels={"board": "ops"},
    )
    ks = _KanbanStore(tmp_path / "kanban.json")
    ks._data["boards"]["ops"] = {  # noqa: SLF001
        "slug": "ops",
        "name": "Ops",
        "columns": ["backlog", "ready", "in_progress", "review", "done"],
        "tasks": {},
    }

    snap_ops = ks.snapshot("ops")
    assert any(t["id"] == item.item_id for t in snap_ops["board"]["tasks"])

    # Create a waiting item blocked on `item`; trying to force it straight to `done` must raise BoardError, not swallow!
    blocked = tb.add_item(
        title="Dependent task",
        brief="Needs upstream",
        needs=[item.item_id],
        for_bot="systems_principal",
    )
    with pytest.raises(BoardError):
        ks.update_task(blocked.item_id, {"status": "done"})
