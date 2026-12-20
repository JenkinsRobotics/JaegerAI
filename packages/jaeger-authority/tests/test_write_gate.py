"""Unit tests for jaeger_authority.write_gate (write-approval staging & diff queue)."""

from __future__ import annotations

from pathlib import Path

import pytest

from jaeger_contracts import ActionProposal, DecisionKind
from jaeger_authority import (
    MEMORY,
    SKILLS,
    PolicyEngine,
    SmartApprover,
    WriteGate,
    WriteGateInspector,
    classify_write_subsystem,
    render_pending_diff,
)
from jaeger_authority.write_gate import normalize_enabled


def test_normalize_enabled() -> None:
    assert normalize_enabled(True) is True
    assert normalize_enabled(False) is False
    for truthy in ("on", "true", "YES", "1", "approve", "enabled"):
        assert normalize_enabled(truthy) is True
    for falsy in ("off", "false", "no", "0", "", None, 123):
        assert normalize_enabled(falsy) is False


def test_write_gate_disabled_allows_without_staging(tmp_path: Path) -> None:
    gate = WriteGate(pending_root=tmp_path / "pending")
    assert gate.is_enabled(MEMORY) is False
    assert gate.is_enabled(SKILLS) is False
    dec = gate.evaluate_gate(MEMORY, payload={"action": "edit", "content": "hi"})
    assert dec.allow is True and dec.stage is False and dec.blocked is False
    assert gate.pending_count(MEMORY) == 0


def test_write_gate_staging_listing_approval_and_discard(tmp_path: Path) -> None:
    gate = WriteGate(
        pending_root=tmp_path / "pending",
        enabled_subsystems={MEMORY: True, SKILLS: "on"},
    )
    # Skills always stage (never inline-prompted)
    dec = gate.evaluate_gate(
        SKILLS,
        origin="foreground",
        inline_summary="Create skill alpha",
        payload={"action": "create", "name": "alpha", "content": "# Alpha\nBody\n"},
    )
    assert dec.stage is True and dec.record is not None
    assert gate.pending_count(SKILLS) == 1

    rec = gate.get_pending(SKILLS, dec.record.id)
    assert rec is not None and rec.summary == "Create skill alpha"

    # Corrupt JSON file in pending dir is skipped safely
    (gate.pending_dir(SKILLS) / "corrupt.json").write_text("{not json", encoding="utf-8")
    listed = gate.list_pending(SKILLS)
    assert len(listed) == 1 and listed[0].id == dec.record.id

    # Path traversal pending_id rejected
    assert gate.get_pending(SKILLS, "../../etc/passwd") is None
    assert gate.discard_pending(SKILLS, "../escape") is False

    # approve_pending is fail-closed when apply_fn raises (keeps record on disk!)
    with pytest.raises(RuntimeError, match="disk full"):
        gate.approve_pending(SKILLS, dec.record.id, apply_fn=lambda _r: (_ for _ in ()).throw(RuntimeError("disk full")))
    assert gate.get_pending(SKILLS, dec.record.id) is not None

    # approve_pending succeeds and removes pending record
    applied: list[str] = []
    approved = gate.approve_pending(SKILLS, dec.record.id, apply_fn=lambda r: applied.append(r.id))
    assert approved is not None and applied == [dec.record.id]
    assert gate.get_pending(SKILLS, dec.record.id) is None


def test_write_gate_memory_inline_prompter_and_background_origin(tmp_path: Path) -> None:
    # Foreground + inline prompter approves -> allow
    gate_allow = WriteGate(
        pending_root=tmp_path / "p1",
        enabled_subsystems=[MEMORY],
        inline_prompter=lambda _s, _d: True,
    )
    assert gate_allow.evaluate_gate(MEMORY, origin="foreground").allow is True

    # Foreground + inline prompter denies -> blocked
    gate_deny = WriteGate(
        pending_root=tmp_path / "p2",
        enabled_subsystems=[MEMORY],
        inline_prompter=lambda _s, _d: False,
    )
    dec_deny = gate_deny.evaluate_gate(MEMORY, origin="foreground")
    assert dec_deny.blocked is True and not dec_deny.allow

    # Background origin ALWAYS stages even when inline prompter would approve
    dec_bg = gate_allow.evaluate_gate(
        MEMORY,
        origin="background_review",
        payload={"action": "edit", "content": "bg update"},
    )
    assert dec_bg.stage is True and dec_bg.record is not None
    assert gate_allow.pending_count(MEMORY) == 1


def test_render_pending_diff_modes(tmp_path: Path) -> None:
    gate = WriteGate(pending_root=tmp_path / "pending", enabled_subsystems=[SKILLS, MEMORY])

    # Create
    r_create = gate.stage_write(SKILLS, {"action": "create", "name": "s1", "content": "hello\n"})
    assert render_pending_diff(r_create) == "hello\n"

    # Edit unified diff against existing file
    target = tmp_path / "MEMORY.md"
    target.write_text("line1\nline2\n", encoding="utf-8")
    r_edit = gate.stage_write(
        MEMORY,
        {"action": "edit", "name": "MEMORY.md", "content": "line1\nline2-updated\n"},
        target_path=str(target),
    )
    diff_edit = render_pending_diff(r_edit)
    assert "-line2" in diff_edit and "+line2-updated" in diff_edit

    # Patch unified diff
    r_patch = gate.stage_write(
        MEMORY,
        {"action": "patch", "name": "MEMORY.md", "old_string": "line1", "new_string": "LINE_ONE"},
        target_path=str(target),
    )
    diff_patch = render_pending_diff(r_patch)
    assert "-line1" in diff_patch and "+LINE_ONE" in diff_patch

    # Delete / remove_file
    r_del = gate.stage_write(SKILLS, {"action": "delete", "name": "old_skill"})
    assert "delete: old_skill" == render_pending_diff(r_del)

    # Batch
    r_batch = gate.stage_write(
        SKILLS,
        {
            "action": "batch",
            "ops": [
                {"action": "create", "name": "a.md", "content": "A"},
                {"action": "remove_file", "file_path": "b.md"},
            ],
        },
    )
    diff_batch = render_pending_diff(r_batch)
    assert "op 1: create" in diff_batch and "remove_file: b.md" in diff_batch


def test_write_gate_inspector_and_policy_engine_integration(tmp_path: Path) -> None:
    gate = WriteGate(
        pending_root=tmp_path / "pending",
        enabled_subsystems=[MEMORY, SKILLS],
    )
    # Even with an approving SmartApprover, write_gate MUST NOT be bypassed!
    engine = PolicyEngine(
        write_gate=gate,
        smart_approver=SmartApprover(evaluator=lambda s, u, t: "APPROVE"),
    )

    # Memory tool write -> staged & REQUIRE_APPROVAL
    p_mem = ActionProposal(
        "memory_remember",
        {"action": "edit", "content": "remember X"},
        workspace=tmp_path,
    )
    assert classify_write_subsystem(p_mem) == MEMORY
    v_mem = engine.evaluate(p_mem)
    assert v_mem.decision == DecisionKind.REQUIRE_APPROVAL
    assert "pending_id=" in v_mem.reason
    assert gate.pending_count(MEMORY) == 1

    # Direct file write to SKILL.md -> staged & REQUIRE_APPROVAL
    p_skill = ActionProposal(
        "write_file",
        {"path": str(tmp_path / "SKILL.md"), "content": "# New Skill"},
        workspace=tmp_path,
        target_path=str(tmp_path / "SKILL.md"),
    )
    assert classify_write_subsystem(p_skill) == SKILLS
    v_skill = engine.evaluate(p_skill)
    assert v_skill.decision == DecisionKind.REQUIRE_APPROVAL
    assert gate.pending_count(SKILLS) == 1

    # Ordinary workspace code file is NOT gated by WriteGateInspector
    p_code = ActionProposal(
        "write_file",
        {"path": str(tmp_path / "app.py"), "content": "print(1)\n"},
        workspace=tmp_path,
        target_path=str(tmp_path / "app.py"),
    )
    v_code = engine.evaluate(p_code)
    assert v_code.decision == DecisionKind.ALLOW

    # Inline-denied memory write -> DENY
    gate_denied = WriteGate(
        pending_root=tmp_path / "pending2",
        enabled_subsystems=[MEMORY],
        inline_prompter=lambda _s, _d: False,
    )
    insp = WriteGateInspector(gate_denied)
    v_denied = insp.inspect(p_mem)
    assert v_denied is not None and v_denied.decision == DecisionKind.DENY
