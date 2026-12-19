from __future__ import annotations

from pathlib import Path
import pytest

from jaeger_orchestration.objective_planner import (
    PermissionTier,
    PermissionTierGate,
    apply_objective_gate,
    build_objective_rollup,
    classify_step_tier,
    enqueue_objective,
    halt_objective_on_estop,
    list_objective_rollups,
    plan_objective,
)
from jaeger_orchestration.task_board import BoardError, TaskBoard


def test_plan_splits_clauses_and_rejects_cycles() -> None:
    plan = plan_objective(
        "Inspect gateway status; run pytest suite; send email summary to team; move rover motor forward",
        title="Morning check",
    )
    assert plan.objective_id.startswith("obj_")
    assert len(plan.steps) == 4
    assert plan.steps[0].needs == ()
    assert plan.steps[1].needs == ("step_1",)
    assert plan.steps[2].needs == ("step_2",)
    assert plan.steps[3].needs == ("step_3",)

    by_key = plan.decision_by_key()
    assert by_key["step_1"].tier == PermissionTier.READ_ONLY
    assert by_key["step_1"].decision == "auto_execute"
    assert by_key["step_2"].tier == PermissionTier.LOCAL_SAFE
    assert by_key["step_2"].decision == "auto_execute"
    assert by_key["step_3"].tier == PermissionTier.EXTERNAL_WRITE
    assert by_key["step_3"].decision == "require_approval"
    assert by_key["step_4"].tier == PermissionTier.ACTUATION
    assert by_key["step_4"].decision == "simulate_only"
    assert by_key["step_4"].simulation_only is True

    with pytest.raises(BoardError) as exc:
        plan_objective(
            "Cyclic test",
            steps=[
                {"key": "a", "title": "Inspect A", "needs": ["b"]},
                {"key": "b", "title": "Inspect B", "needs": ["a"]},
            ],
        )
    assert exc.value.code == "board_cycle"


def test_actuation_never_cleared_for_physical_execution() -> None:
    gate = PermissionTierGate(cleared_tiers=["read_only", "local_safe", "actuation"])
    assert PermissionTier.ACTUATION not in gate.cleared_tiers
    plan = plan_objective(
        "Test droid arm",
        steps=[{"key": "arm", "title": "Move droid servo arm", "tier": "actuation"}],
        gate=gate,
    )
    dec = plan.decision_by_key()["arm"]
    assert dec.decision == "simulate_only"
    assert dec.simulation_only is True


def test_plan_mode_and_chat_mode_and_estop(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    plan = plan_objective("Inspect repo; run pytest")

    plan_res = enqueue_objective(board, plan, mode="plan")
    assert plan_res["ok"] is True
    assert plan_res["mode"] == "plan"
    assert plan_res["enqueued"] is False
    assert board.list_items(goal_id=plan.objective_id) == []

    with pytest.raises(BoardError) as chat_exc:
        enqueue_objective(board, plan, mode="chat")
    assert chat_exc.value.code == "mode_disallowed"

    with pytest.raises(BoardError) as estop_exc:
        enqueue_objective(board, plan, mode="agent", estop_active=True)
    assert estop_exc.value.code == "estop_active"
    assert board.list_items(goal_id=plan.objective_id) == []


def test_slice4_proof_agent_mode_gate_simulation_rollup_and_estop_halt(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    plan = plan_objective(
        "Run Slice 4 proof",
        title="Slice 4 Proof",
        steps=[
            {"key": "inspect", "title": "Inspect system telemetry", "tier": "read_only"},
            {"key": "sim_arm", "title": "Test droid servo sweep", "tier": "actuation"},
            {"key": "notify", "title": "Send external status email", "tier": "external_write"},
            {"key": "followup", "title": "Deploy release bundle", "tier": "privileged", "needs": ["inspect"]},
        ],
    )

    enq = enqueue_objective(board, plan, mode="agent")
    assert enq["ok"] is True
    assert enq["enqueued"] is True

    by_step = {j["step_key"]: j for j in enq["rollup"]["jobs"]}
    assert by_step["inspect"]["state"] == "ready"
    assert by_step["sim_arm"]["state"] == "done"
    assert by_step["sim_arm"]["simulation_only"] is True
    assert "[SIMULATION ONLY]" in by_step["sim_arm"]["result"]
    assert by_step["notify"]["state"] == "needs_person"
    assert "Approval required" in by_step["notify"]["question"]
    assert by_step["followup"]["state"] == "waiting"

    board.move(by_step["inspect"]["item_id"], "take", actor_kind="dispatcher", bot_id="worker")
    board.move(by_step["inspect"]["item_id"], "done", actor_kind="dispatcher", text="Telemetry OK")
    mutated = apply_objective_gate(board, plan.objective_id)
    assert any(m.item_id == by_step["followup"]["item_id"] and m.state == "needs_person" for m in mutated)

    mid = build_objective_rollup(board, plan.objective_id)
    assert mid["status"] == "waiting_approval"
    assert mid["counts"]["done"] == 2
    assert mid["counts"]["simulated"] == 1
    assert mid["counts"]["needs_approval"] == 2
    assert "Slice 4 Proof" in mid["summary"]

    board.move(by_step["notify"]["item_id"], "answer", actor_kind="owner", text="Approved")
    board.move(by_step["notify"]["item_id"], "take", actor_kind="dispatcher", bot_id="worker")
    halted = halt_objective_on_estop(board, plan.objective_id, reason="Operator pressed E-Stop")
    assert by_step["notify"]["item_id"] in halted["halted_ids"]
    assert halted["rollup"]["counts"]["failed"] == 1

    all_rollups = list_objective_rollups(board)
    assert len(all_rollups) == 1
    assert all_rollups[0]["objective_id"] == plan.objective_id


def test_classify_step_tier_heuristics() -> None:
    assert classify_step_tier("Inspect logs") == (PermissionTier.READ_ONLY, False)
    assert classify_step_tier("Run pytest suite") == (PermissionTier.LOCAL_SAFE, False)
    assert classify_step_tier("Edit server.py route") == (PermissionTier.WORKSPACE_WRITE, False)
    assert classify_step_tier("Send email update") == (PermissionTier.EXTERNAL_WRITE, False)
    assert classify_step_tier("Deploy production release") == (PermissionTier.PRIVILEGED, False)
    assert classify_step_tier("Drive rover motor") == (PermissionTier.ACTUATION, True)
