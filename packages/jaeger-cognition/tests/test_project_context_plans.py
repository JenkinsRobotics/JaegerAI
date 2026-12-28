"""Tests for multi-step project plan rendering in project_context.py."""

from __future__ import annotations

from pathlib import Path

from jaeger_cognition.project_context import (
    compile_project_context_block,
    compile_project_plan_context,
)


def test_compile_project_plan_context_renders_owners_deliverables_dependencies_and_blockers(tmp_path: Path) -> None:
    (tmp_path / "JAEGER.md").write_text("Use pytest -q.", encoding="utf-8")
    summary = {
        "project_id": "proj_demo",
        "owners": ["robotics_architect", "systems_principal"],
        "counts": {"total": 2, "done": 1, "working": 0, "ready": 1, "waiting": 0},
        "plans": [
            {
                "plan_id": "plan_1",
                "title": "Build Demo",
                "state": "active",
                "steps": [
                    {
                        "title": "Spec",
                        "state": "done",
                        "owner": "robotics_architect",
                        "deliverables": ["docs/spec.md"],
                        "depends_on": [],
                        "verification": {"status": "verified"},
                    },
                    {
                        "title": "Implement",
                        "state": "ready",
                        "owner": "systems_principal",
                        "deliverables": ["out/result.json"],
                        "depends_on": ["tb_1"],
                        "verification": {},
                    },
                ],
            }
        ],
        "blockers": [{"state": "needs_person", "title": "Approve release", "detail": "Owner sign-off needed"}],
    }
    plan_text = compile_project_plan_context(summary)
    assert "proj_demo" in plan_text
    assert "1/2 steps verified done" in plan_text
    assert "robotics_architect" in plan_text
    assert "docs/spec.md" in plan_text
    assert "[verified]" in plan_text
    assert "deps=[tb_1]" in plan_text
    assert "Owner sign-off needed" in plan_text

    combined = compile_project_context_block(tmp_path, project_summary=summary)
    assert "Use pytest -q." in combined
    assert "Active multi-step project (proj_demo)" in combined
    assert compile_project_plan_context(None) == ""
