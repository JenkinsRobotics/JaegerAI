"""Tests for Antigravity-style reviewable plan artifacts and Live Work exposure."""

from __future__ import annotations

from pathlib import Path

from jaeger_contracts.live_work import WorkPlan
from jaeger_orchestration.live_work import LiveWorkSources, build_live_work_snapshot
from jaeger_orchestration.plan_artifacts import (
    get_plan_artifacts,
    record_walkthrough_evidence,
    sanitize_artifact_text,
    upsert_plan_artifact,
)
from jaeger_orchestration.task_board import TaskBoard


def test_sanitize_artifact_text_redacts_secrets_and_home_paths() -> None:
    raw = (
        "Ran pytest in /Users/matthewjenkins/GitHub/JaegerAI with "
        "sk-secret1234567890 and api_key=supersecretvalue and Bearer abcdefghijklmno"
    )
    cleaned = sanitize_artifact_text(raw, max_len=240)
    assert "matthewjenkins" not in cleaned
    assert "sk-secret1234567890" not in cleaned
    assert "supersecretvalue" not in cleaned
    assert "abcdefghijklmno" not in cleaned
    assert "[REDACTED]" in cleaned
    assert "~/GitHub/JaegerAI" in cleaned


def test_upsert_and_walkthrough_evidence_roundtrip(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    impl = upsert_plan_artifact(
        board,
        "plan_42",
        "implementation_plan",
        title="Auth Refactor Plan",
        summary="Split token validation from route handlers",
        content={"scope": ["auth.py"], "risks": ["session expiry"]},
        updated_by="architect",
    )
    assert impl["revision"] == 1
    assert impl["artifact_type"] == "implementation_plan"

    walk = record_walkthrough_evidence(
        board,
        "plan_42",
        test_outputs=[{"label": "pytest auth", "outcome": "pass", "summary": "18 passed in 0.4s"}],
        diffs=[{"label": "auth.py (+42/-12)", "outcome": "info", "summary": "Extracted validator"}],
        receipts=[{"label": "peer_verify", "outcome": "pass", "summary": "Verified by reviewer"}],
        updated_by="verifier",
    )
    assert walk["revision"] == 1
    assert len(walk["evidence"]) == 3
    assert {e["kind"] for e in walk["evidence"]} == {"test_output", "diff", "receipt"}

    all_arts = get_plan_artifacts(
        board,
        "plan_42",
        steps=[{"item_id": "s1", "title": "Write validator", "state": "done", "owner": "coder"}],
    )
    assert set(all_arts.keys()) == {"implementation_plan", "task_list", "walkthrough"}
    assert all_arts["task_list"]["summary"] == "1/1 steps done"


def test_live_work_snapshot_exposes_safe_plan_artifacts(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    upsert_plan_artifact(
        board,
        "plan_live",
        "implementation_plan",
        title="Live Work Plan",
        summary="Expose artifacts from /Users/matthewjenkins/repo without sk-1234567890abcd",
    )
    record_walkthrough_evidence(
        board,
        "plan_live",
        test_outputs=[{"label": "pytest orchestration", "outcome": "pass", "summary": "133 passed"}],
    )

    snap = build_live_work_snapshot(
        LiveWorkSources(
            module_statuses=lambda: None,
            active_runs=lambda: [],
            subagents=lambda: [],
            open_tools=lambda _sid: [],
            plans=lambda _pid: [{
                "id": "plan_live",
                "title": "Live Work Plan",
                "state": "active",
                "steps": [{
                    "item_id": "step_1",
                    "title": "Add artifacts",
                    "state": "done",
                    "for_bot": "coder",
                    "verification": {"status": "verified"},
                }],
            }],
            receipts=lambda _limit: [],
            latest_seq=lambda: 9,
            plan_artifacts=lambda pid: get_plan_artifacts(board, pid),
        )
    )
    assert len(snap.plans) == 1
    plan = snap.plans[0]
    assert isinstance(plan, WorkPlan)
    d = plan.to_dict()
    assert len(d["artifacts"]) == 3
    by_type = {a["artifact_type"]: a for a in d["artifacts"]}
    assert "matthewjenkins" not in by_type["implementation_plan"]["summary"]
    assert "sk-1234567890abcd" not in by_type["implementation_plan"]["summary"]
    assert by_type["walkthrough"]["evidence_count"] == 1
    assert by_type["walkthrough"]["evidence_labels"] == ["pytest orchestration"]
