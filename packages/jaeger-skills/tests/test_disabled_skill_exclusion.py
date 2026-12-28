"""Regression tests for F-028 disabled-skill exclusion helpers."""

from __future__ import annotations

from pathlib import Path

from jaeger_skills import (
    WorkspaceSkillStore,
    is_skill_disabled,
    normalize_skill_exclusions,
    retrieve_relevant_skills,
)


def _write_skill(root: Path, name: str, description: str) -> None:
    WorkspaceSkillStore(root).save(
        name=name,
        markdown=f"---\nname: {name}\ndescription: {description}\n---\n# {name}\n\n1. Run check.\n",
    )


def test_normalize_and_is_skill_disabled_handles_all_forms() -> None:
    disabled_all, excluded = normalize_skill_exclusions(
        exclude_names=["My_Skill"],
        disabled_ids=["skill:Accessibility-Engineering", "bare-skill"],
    )
    assert not disabled_all
    assert "accessibility-engineering" in excluded
    assert "bare-skill" in excluded
    assert is_skill_disabled("accessibility-engineering", disabled_ids=["skill:accessibility-engineering"])
    assert is_skill_disabled("Accessibility-Engineering", disabled_ids=["skill:accessibility-engineering"])
    assert is_skill_disabled("bare-skill", disabled_ids=["bare-skill"])
    assert not is_skill_disabled("other-skill", disabled_ids=["skill:accessibility-engineering"])
    assert is_skill_disabled("anything", disabled_ids=["skills:index"])
    assert is_skill_disabled("anything", disabled_ids=["skills:auto"])


def test_retrieve_relevant_skills_excludes_disabled_skills(tmp_path: Path) -> None:
    _write_skill(tmp_path, "accessibility-engineering", "WCAG accessibility audit contrast focus visible remediation")
    _write_skill(tmp_path, "python-testing", "Pytest unit testing fixtures and assertions")

    res = retrieve_relevant_skills(
        query="Run a WCAG accessibility audit and fix contrast and focus-visible issues",
        stores=[("state", tmp_path, False)],
        disabled_ids=["skill:accessibility-engineering"],
        limit=3,
    )
    assert not any(m.name == "accessibility-engineering" for m in res.matches)
    assert res.excluded_count >= 1
