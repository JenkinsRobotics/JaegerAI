"""Regression tests for live Jaeger subagent scratch path & shared skill Title-Case slug loading."""

from __future__ import annotations

from pathlib import Path

import pytest

from jaeger_skills.store import SkillValidationError
from jaeger_skills.workspace import SkillStoreError, WorkspaceSkillStore


def test_shared_skill_store_loads_title_case_frontmatter_matching_dir_slug(tmp_path: Path):
    skills_root = tmp_path / "skills" / "dispatching-parallel-agents"
    skills_root.mkdir(parents=True)
    (skills_root / "SKILL.md").write_text(
        "---\n"
        "name: Dispatching Parallel Agents\n"
        "description: Investigate and fix independent problems concurrently.\n"
        "---\n\n"
        "# Dispatching Parallel Agents\n\n"
        "Run independent investigations in parallel.\n",
        encoding="utf-8",
    )

    # Shared store (allow_symlinks=True) accepts Title Case when slug matches directory name.
    shared_store = WorkspaceSkillStore(tmp_path, allow_symlinks=True)
    loaded = shared_store.load("dispatching-parallel-agents")
    assert "Dispatching Parallel Agents" in loaded

    # Strictly mismatched frontmatter name still fails lint even on shared stores.
    bad_dir = tmp_path / "skills" / "wrong-slug"
    bad_dir.mkdir(parents=True)
    (bad_dir / "SKILL.md").write_text(
        "---\n"
        "name: Completely Different Title\n"
        "description: Mismatched skill name.\n"
        "---\n\n"
        "# Body\n",
        encoding="utf-8",
    )
    with pytest.raises((SkillStoreError, SkillValidationError)):
        shared_store.load("wrong-slug")


def test_subagent_scratch_dir_never_lives_inside_protected_state_dir():
    src = (
        Path(__file__).resolve().parents[1]
        / "src/jaeger_gateway/runtime_modules/subagent_loop_builder.py"
    ).read_text(encoding="utf-8")
    assert 'rt.state_dir / "agent-workspaces"' not in src
    assert 'cache_root / "agent-workspaces"' in src
    assert "NEVER claim a file was created" in src
