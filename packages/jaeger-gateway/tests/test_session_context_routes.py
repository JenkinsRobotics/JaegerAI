"""Unit tests for the Active Context Drawer routes (`GET/PUT /v1/sessions/{id}/context`)."""

from __future__ import annotations

from pathlib import Path

from jaeger_gateway.routes_session_context import (
    build_session_context_snapshot,
    session_disabled_context_ids,
    _save_all_overrides,
)


def test_session_context_snapshot_lists_rules_skills_memory_and_respects_toggles(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "AGENTS.md").write_text("# Rules\nBe concise and direct.", encoding="utf-8")
    (ws / "README.md").write_text("Project readme", encoding="utf-8")
    skill_dir = state_dir / "skills" / "demo-skill"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("# Demo Skill\nSteps.", encoding="utf-8")

    snap = build_session_context_snapshot(session_id="sess_1", state_dir=state_dir, workspace=ws)
    assert snap["ok"] is True
    by_id = {item["id"]: item for item in snap["items"]}
    assert by_id["system:core"]["enabled"] is True
    assert by_id["rule:AGENTS.md"]["enabled"] is True
    assert by_id["memory:recall"]["enabled"] is True
    assert by_id["skill:demo-skill"]["enabled"] is True

    _save_all_overrides(
        state_dir,
        {"sess_1": {"disabled_ids": ["memory:recall", "rule:AGENTS.md"], "attached_files": ["README.md"]}},
    )
    assert session_disabled_context_ids(state_dir, "sess_1") == {"memory:recall", "rule:AGENTS.md"}
    snap2 = build_session_context_snapshot(session_id="sess_1", state_dir=state_dir, workspace=ws)
    by_id2 = {item["id"]: item for item in snap2["items"]}
    assert by_id2["memory:recall"]["enabled"] is False
    assert by_id2["rule:AGENTS.md"]["enabled"] is False
    assert by_id2["file:README.md"]["enabled"] is True
    assert by_id2["file:README.md"]["est_tokens"] > 0
