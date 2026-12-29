"""Tests for Hermes-style step-by-step (progressive) skill loading."""

from __future__ import annotations

from pathlib import Path

import pytest
from jaeger_skills import (
    ProgressiveSkillLoader,
    SkillLoadError,
    SkillSourceRoot,
    build_unified_skill_index,
    default_skill_roots,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _make_skill(root: Path, name: str, desc: str, body: str) -> Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    md = f"---\nname: {name}\ndescription: {desc}\n---\n\n# {name}\n\n## Procedure\n\n{body}\n"
    p = d / "SKILL.md"
    p.write_text(md, encoding="utf-8")
    return d


def test_progressive_loader_loads_headers_first_and_body_lazily(tmp_path: Path) -> None:
    root = tmp_path / "skills"
    secret_body = "UNIQUE_STEP_BODY_MARKER_9921: Run detailed calibration sequence."
    skill_dir = _make_skill(root, "calib-check", "Short calibration summary.", secret_body)
    ref_dir = skill_dir / "references"
    ref_dir.mkdir()
    (ref_dir / "checklist.md").write_text("Reference checklist item A.", encoding="utf-8")

    idx = build_unified_skill_index([SkillSourceRoot("repo_skills", root, priority=10)], guard_check=False)
    loader = ProgressiveSkillLoader(idx)

    # Level 1: header index has only name + description, never full body
    headers = loader.list_headers()
    assert len(headers) == 1
    assert headers[0].name == "calib-check"
    prompt_block = loader.render_header_index()
    assert "calib-check" in prompt_block
    assert "Short calibration summary." in prompt_block
    assert secret_body not in prompt_block
    assert loader.loaded_names() == frozenset()

    # Level 2: full body loaded only when invoked
    loaded = loader.load_body("calib-check")
    assert secret_body in loaded.body
    assert "references/checklist.md" in loaded.linked_files
    assert loader.loaded_names() == frozenset({"calib-check"})

    # Level 3: linked reference loaded on demand
    ref_text = loader.load_reference("calib-check", "references/checklist.md")
    assert "Reference checklist item A." in ref_text


def test_progressive_loader_detects_post_index_tampering(tmp_path: Path) -> None:
    root = tmp_path / "skills"
    skill_dir = _make_skill(root, "tamper-test", "Check tamper detection.", "1. Step one.\n2. Step two.\n3. Step three.")
    idx = build_unified_skill_index([SkillSourceRoot("repo_skills", root, priority=10)], guard_check=False)
    loader = ProgressiveSkillLoader(idx)

    # Tamper with file after indexing
    (skill_dir / "SKILL.md").write_text("---\nname: tamper-test\ndescription: Modified.\n---\n\nTAMPERED\n", encoding="utf-8")
    with pytest.raises(SkillLoadError, match="changed on disk"):
        loader.load_body("tamper-test")


def test_progressive_loader_real_repo_context_savings() -> None:
    idx = build_unified_skill_index(default_skill_roots(REPO_ROOT), guard_check=True)
    loader = ProgressiveSkillLoader(idx)
    report = loader.measure_context_savings()
    assert report.skill_count >= 10
    assert report.index_chars < report.full_bodies_chars
    assert report.saved_pct >= 75.0
    assert report.est_saved_tokens > 5000
