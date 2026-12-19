"""Tests for P1-1 / M1: output_contract.py and subagent_resume.py."""

from __future__ import annotations

from pathlib import Path

from jaeger_orchestration import (
    AssignmentRuntime,
    SubagentResumeController,
    TurnEvidence,
    append_output_contract,
    build_retry_message,
    extract_json_payload,
    validate_output,
)

SAMPLE_SCHEMA = {
    "type": "object",
    "required": ["status", "files_changed"],
    "additionalProperties": False,
    "properties": {
        "status": {"type": "string", "enum": ["ok", "blocked"]},
        "files_changed": {
            "type": "array",
            "minItems": 1,
            "items": {"type": "string", "minLength": 1},
        },
        "summary": {"type": "string"},
    },
}


def test_output_contract_extraction_and_validation() -> None:
    prompt = append_output_contract("Inspect the repo.", SAMPLE_SCHEMA)
    assert "Required Output Contract" in prompt
    assert '"files_changed"' in prompt

    res = validate_output('{"status": "ok", "files_changed": ["a.py"]}', SAMPLE_SCHEMA)
    assert res.valid is True
    assert res.parsed == {"status": "ok", "files_changed": ["a.py"]}
    assert res.errors == []

    fence = "\x60\x60\x60"
    fenced = f'Drafting...\n{fence}json\n{{"status": "ok", "files_changed": ["b.py"]}}\n{fence}'
    res2 = validate_output(fenced, SAMPLE_SCHEMA)
    assert res2.valid is True
    assert res2.parsed["files_changed"] == ["b.py"]

    prose = 'Done! Here is the result: {"status": "blocked", "files_changed": ["c.py"]} thanks.'
    parsed, raw_json, err = extract_json_payload(prose)
    assert err is None
    assert parsed["status"] == "blocked"
    assert '"blocked"' in raw_json

    bad = validate_output('{"status": "invalid", "files_changed": []}', SAMPLE_SCHEMA)
    assert bad.valid is False
    assert bad.parsed is None
    assert len(bad.errors) >= 1

    retry_msg = build_retry_message(bad, SAMPLE_SCHEMA, attempt=1, max_retries=2)
    assert "retry 1/2" in retry_msg
    assert "Validation errors:" in retry_msg


def test_resumable_checkpoint_stop_and_continue(tmp_path: Path) -> None:
    db = tmp_path / "assignments.db"
    rt = AssignmentRuntime(db)
    ctrl = SubagentResumeController(rt)

    enq = rt.enqueue(assignee="coder", title="Implement feature", brief="Build widget X")
    assert enq["ok"] is True
    aid = enq["assignment"]["assignment_id"]

    spec = ctrl.record_start(
        aid,
        output_schema=SAMPLE_SCHEMA,
        max_schema_retries=2,
        keeps_worktree=True,
        worktree_path="/tmp/wt-widget-x",
        worktree_lease_id="lease_123",
    )
    assert spec.keeps_worktree is True
    assert spec.worktree_lease_id == "lease_123"

    rt.start_execution(aid, agent_id="agent-1")
    cp = ctrl.checkpoint(
        aid,
        step=3,
        summary="Scaffolded module and wrote initial parser",
        artifacts=["src/widget.py"],
        evidence=TurnEvidence(ok_tool_calls=4, steps=3),
    )
    assert cp.checkpoint_step == 3
    assert cp.checkpoint_artifacts == ["src/widget.py"]

    bad_cont = ctrl.continue_subagent(aid, instruction="keep going")
    assert bad_cont["ok"] is False

    stop_res = ctrl.record_stop(aid, reason="owner paused", keeps_worktree=True, pause=True)
    assert stop_res["ok"] is True
    assert stop_res["keeps_worktree"] is True
    assert stop_res["worktree_path"] == "/tmp/wt-widget-x"

    with rt._lock, rt._connect() as conn:
        conn.execute("UPDATE assignments SET status = 'paused' WHERE assignment_id = ?", (aid,))

    cont = ctrl.continue_subagent(aid, instruction="Finish tests for widget X")
    assert cont["ok"] is True
    assert cont["status"] == "queued"
    assert cont["keeps_worktree"] is True
    assert cont["worktree_path"] == "/tmp/wt-widget-x"
    assert "Prior Checkpoint (step 3)" in cont["brief"]
    assert "Finish tests for widget X" in cont["brief"]
    assert "Required Output Contract" in cont["brief"]


def test_output_contract_retry_then_settle_and_exhaust(tmp_path: Path) -> None:
    db = tmp_path / "assignments.db"
    rt = AssignmentRuntime(db)
    ctrl = SubagentResumeController(rt)

    aid1 = rt.enqueue(assignee="coder", title="Schema pass", brief="Emit JSON")["assignment"]["assignment_id"]
    ctrl.record_start(aid1, output_schema=SAMPLE_SCHEMA, max_schema_retries=2)
    rt.start_execution(aid1, agent_id="agent-1")

    r1 = ctrl.validate_and_settle(aid1, result_text="not json at all")
    assert r1["valid"] is False
    assert r1["retrying"] is True
    assert r1["status"] == "queued"
    assert r1["attempt"] == 1
    assert "retry 1/2" in r1["retry_message"]

    rt.start_execution(aid1, agent_id="agent-1")
    r2 = ctrl.validate_and_settle(
        aid1,
        result_text='{"status": "ok", "files_changed": ["src/a.py"]}',
        evidence=TurnEvidence(ok_tool_calls=2, steps=2),
    )
    assert r2["ok"] is True
    assert r2["valid"] is True
    assert r2["status"] == "completed"
    assert r2["parsed_output"] == {"status": "ok", "files_changed": ["src/a.py"]}
    assert ctrl.get_resume_spec(aid1).parsed_output == {"status": "ok", "files_changed": ["src/a.py"]}

    aid2 = rt.enqueue(assignee="coder", title="Schema fail", brief="Emit JSON")["assignment"]["assignment_id"]
    ctrl.record_start(aid2, output_schema=SAMPLE_SCHEMA, max_schema_retries=1)
    rt.start_execution(aid2, agent_id="agent-2")

    f1 = ctrl.validate_and_settle(aid2, result_text='{"status": "bad"}')
    assert f1["retrying"] is True
    assert f1["status"] == "queued"

    rt.start_execution(aid2, agent_id="agent-2")
    f2 = ctrl.validate_and_settle(aid2, result_text='{"status": "still_bad"}')
    assert f2["ok"] is False
    assert f2["valid"] is False
    assert f2["retrying"] is False
    assert f2["status"] == "failed"
    rec2 = rt.get(aid2)
    assert rec2 is not None and rec2.status == "failed"
    assert "output_contract_invalid" in rec2.outcome_detail


def test_post_restart_auto_resume_safe_vs_outward_and_manual(tmp_path: Path) -> None:
    db = tmp_path / "assignments.db"
    rt1 = AssignmentRuntime(db)
    ctrl1 = SubagentResumeController(rt1)

    a_safe = rt1.enqueue(assignee="coder", title="Safe run", brief="Refactor module")["assignment"]["assignment_id"]
    ctrl1.record_start(a_safe, keeps_worktree=True, worktree_path="/tmp/wt-safe", auto_resume_enabled=True)
    rt1.start_execution(a_safe, agent_id="agent-safe")
    ctrl1.checkpoint(a_safe, step=2, summary="Halfway through refactor")

    a_out = rt1.enqueue(assignee="ops", title="Outward run", brief="Send notice")["assignment"]["assignment_id"]
    ctrl1.record_start(a_out, auto_resume_enabled=True)
    rt1.start_execution(a_out, agent_id="agent-out")
    rt1.record_outward_action(a_out, "send_email", agent_id="agent-out")

    a_manual = rt1.enqueue(assignee="coder", title="Manual run", brief="Careful migration")["assignment"]["assignment_id"]
    ctrl1.record_start(a_manual, auto_resume_enabled=False)
    rt1.start_execution(a_manual, agent_id="agent-manual")

    rt2 = AssignmentRuntime(db)
    ctrl2 = SubagentResumeController(rt2)
    dispatched: list[tuple[str, str, str]] = []

    report = ctrl2.run_post_restart_auto_resume(
        dispatch=lambda rec, spec, brief: dispatched.append((rec.assignment_id, spec.worktree_path, brief)),
    )

    assert report["resumed"] == [a_safe]
    assert report["skipped_outward"] == [a_out]
    assert report["deferred_manual"] == [a_manual]
    assert report["dispatch_errors"] == []

    assert len(dispatched) == 1
    assert dispatched[0][0] == a_safe
    assert dispatched[0][1] == "/tmp/wt-safe"
    assert "Halfway through refactor" in dispatched[0][2]

    assert rt2.get(a_out).status == "failed"
    assert rt2.get(a_manual).status == "paused"
    assert rt2.get(a_safe).status == "queued"
    assert rt2.get(a_safe).restarts == 1


def test_stdlib_validator_fallback_keywords() -> None:
    from jaeger_orchestration.output_contract import _validate_stdlib

    schema = {
        "type": "object",
        "required": ["count", "mode"],
        "additionalProperties": False,
        "properties": {
            "count": {"type": "integer", "minimum": 1, "maximum": 5},
            "mode": {"const": "fast"},
            "tags": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 2}},
        },
    }
    assert _validate_stdlib({"count": 3, "mode": "fast", "tags": ["ok"]}, schema) == []
    errs = _validate_stdlib({"count": 0, "mode": "slow", "extra": True, "tags": ["x"]}, schema)
    assert any("minimum" in e for e in errs)
    assert any("constant" in e for e in errs)
    assert any("additional property" in e for e in errs)
    assert any("minLength" in e for e in errs)
