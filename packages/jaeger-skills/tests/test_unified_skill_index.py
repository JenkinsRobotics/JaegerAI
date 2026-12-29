"""Tests for the unified skill index across skills/, .agents/skills/, and extensions/."""

from __future__ import annotations

from pathlib import Path

from jaeger_skills import (
    SkillSourceRoot,
    build_unified_skill_index,
    default_skill_roots,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _write_skill(root: Path, name: str, description: str, body: str, tags: list[str] | None = None) -> Path:
    skill_dir = root / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    tag_block = ""
    if tags:
        tag_block = "tags:\n" + "".join(f"  - {t}\n" for t in tags)
    md = (
        f"---\nname: {name}\ndescription: {description}\n{tag_block}---\n\n"
        f"# {name}\n\n## Procedure\n\n{body}\n"
    )
    skill_md = skill_dir / "SKILL.md"
    skill_md.write_text(md, encoding="utf-8")
    return skill_md


def test_unified_index_discovers_across_all_three_roots_and_respects_precedence(tmp_path: Path) -> None:
    skills_root = tmp_path / "skills"
    agents_root = tmp_path / ".agents" / "skills"
    ext_skills_root = tmp_path / "extensions" / "robotics" / "rover" / "skills"
    ws_root = tmp_path / "workspace" / "skills"

    body = "1. Check telemetry state.\n2. Run calibration check.\n3. Record result."
    _write_skill(ws_root, "shared-skill", "Workspace override for shared workflow.", body)
    _write_skill(skills_root, "shared-skill", "Workspace override for shared workflow.", body)
    _write_skill(agents_root, "agent-only", "Agent-specific audit workflow.", body)
    _write_skill(ext_skills_root, "rover-calib", "Extension-provided rover calibration.", body)

    roots = default_skill_roots(tmp_path, workspace_dir=tmp_path / "workspace")
    idx = build_unified_skill_index(roots, guard_check=False)

    by_name = idx.by_name()
    assert set(by_name.keys()) == {"shared-skill", "agent-only", "rover-calib"}
    assert by_name["shared-skill"].source == "workspace"
    assert by_name["agent-only"].source == "agents_skills"
    assert by_name["rover-calib"].source == "extensions"
    assert len(idx.duplicates) == 1
    assert idx.duplicates[0].name == "shared-skill"
    assert idx.duplicates[0].winner_source == "workspace"
    assert idx.duplicates[0].shadowed_source == "repo_skills"
    assert idx.has_conflicts is False


def test_unified_index_detects_content_and_metadata_conflicts(tmp_path: Path) -> None:
    skills_root = tmp_path / "skills"
    agents_root = tmp_path / ".agents" / "skills"

    _write_skill(
        skills_root,
        "deploy-gate",
        "Primary repo deploy checklist for releases.",
        "1. Run stage-0.\n2. Run pytest.\n3. Tag release.",
        tags=["release", "ci"],
    )
    _write_skill(
        agents_root,
        "deploy-gate",
        "Legacy agent deploy checklist (diverged).",
        "1. Run old script.\n2. Push directly.\n3. Verify logs.",
        tags=["legacy"],
    )

    roots = [
        SkillSourceRoot("repo_skills", skills_root, priority=10),
        SkillSourceRoot("agents_skills", agents_root, priority=20),
    ]
    idx = build_unified_skill_index(roots, guard_check=False)

    assert len(idx.entries) == 1
    assert idx.entries[0].source == "repo_skills"
    assert idx.has_conflicts is True
    assert len(idx.conflicts) == 1
    conflict = idx.conflicts[0]
    assert conflict.name == "deploy-gate"
    assert conflict.winner_sha256 != conflict.shadowed_sha256
    assert "description" in conflict.metadata_diff
    assert "tags" in conflict.metadata_diff
    summary = idx.summary()
    assert summary["conflict_count"] == 1
    assert summary["duplicate_count"] == 0


def test_unified_index_on_real_repo_skills() -> None:
    roots = default_skill_roots(REPO_ROOT)
    idx = build_unified_skill_index(roots, guard_check=True)
    by_name = idx.by_name()
    # Real repo has skills in skills/ and .agents/skills/ with 5 exact duplicates
    assert len(by_name) >= 10
    assert "hermes-ui-parity" in by_name
    assert by_name["hermes-ui-parity"].source == "repo_skills"
    assert "jaeger-bug-defense" in by_name
    assert by_name["jaeger-bug-defense"].source == "agents_skills"
    dup_names = {d.name for d in idx.duplicates}
    assert "hermes-ui-parity" in dup_names
    assert len(idx.duplicates) >= 5
