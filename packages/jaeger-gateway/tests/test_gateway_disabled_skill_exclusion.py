"""Regression tests for F-028: disabled skills must never enter model context."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from jaeger_skills import WorkspaceSkillStore
from jaeger_tools.registry import bind_tool_session

from jaeger_gateway.runtime_modules.memory_wiki_service import (
    load_unified_skill,
    skills_index_prompt_block,
)
from jaeger_gateway.runtime_modules.skill_activation_service import (
    load_unified_skill_bundle,
    search_unified_skills_impl,
)
from jaeger_gateway.runtime_modules.slash_catalog import (
    extract_inline_slash_commands,
    list_slash_commands,
)
from jaeger_gateway.specialist_workspace import specialist_context
from jaeger_gateway.specialist_workspace import workspace as init_specialist_ws


def _make_rt(tmp_path: Path) -> SimpleNamespace:
    state_dir = tmp_path / "state"
    ws_dir = tmp_path / "workspace"
    state_dir.mkdir(parents=True, exist_ok=True)
    ws_dir.mkdir(parents=True, exist_ok=True)
    WorkspaceSkillStore(state_dir).save(
        name="accessibility-engineering",
        markdown=(
            "---\nname: accessibility-engineering\n"
            "description: WCAG accessibility audit contrast focus-visible remediation\n---\n"
            "# accessibility-engineering\n\nSECRET_DISABLED_PROCEDURE\n"
        ),
    )
    WorkspaceSkillStore(state_dir).save(
        name="pytest-hygiene",
        markdown=(
            "---\nname: pytest-hygiene\n"
            "description: Pytest isolation and deterministic fixtures\n---\n"
            "# pytest-hygiene\n\nENABLED_PROCEDURE\n"
        ),
    )
    return SimpleNamespace(state_dir=state_dir, workspace=ws_dir)


def _disable_for_session(state_dir: Path, session_id: str, disabled_ids: list[str]) -> None:
    (state_dir / "session_context_overrides.json").write_text(
        json.dumps({session_id: {"disabled_ids": disabled_ids, "attached_files": []}}),
        encoding="utf-8",
    )


def _disable_globally(state_dir: Path, skill_names: list[str]) -> None:
    (state_dir / "phone_bridge_state.json").write_text(
        json.dumps({"skills_disabled": {name: True for name in skill_names}}),
        encoding="utf-8",
    )


def test_load_workspace_skill_blocks_session_disabled_skill(tmp_path: Path) -> None:
    rt = _make_rt(tmp_path)
    _disable_for_session(rt.state_dir, "sess_a11y", ["skill:accessibility-engineering"])

    with bind_tool_session("sess_a11y"):
        with pytest.raises(PermissionError, match="disabled"):
            load_unified_skill_bundle(rt, name="accessibility-engineering")
        with pytest.raises(PermissionError, match="disabled"):
            load_unified_skill(rt, name="accessibility-engineering")
        ok = load_unified_skill_bundle(rt, name="pytest-hygiene")
        assert "ENABLED_PROCEDURE" in ok["procedure_data"]


def test_load_and_search_block_globally_disabled_skill(tmp_path: Path) -> None:
    rt = _make_rt(tmp_path)
    _disable_globally(rt.state_dir, ["accessibility-engineering"])

    with pytest.raises(PermissionError, match="disabled"):
        load_unified_skill_bundle(rt, name="accessibility-engineering")

    search = search_unified_skills_impl(
        rt,
        query="WCAG accessibility audit contrast focus-visible",
        limit=5,
    )
    assert not any(m["name"] == "accessibility-engineering" for m in search["results"])
    assert "accessibility-engineering" not in search["hint"]


def test_skills_index_prompt_block_excludes_session_and_global_disabled(tmp_path: Path) -> None:
    rt = _make_rt(tmp_path)
    _disable_globally(rt.state_dir, ["accessibility-engineering"])
    block = skills_index_prompt_block(rt)
    assert "accessibility-engineering" not in block
    assert "pytest-hygiene" in block

    assert skills_index_prompt_block(rt, disabled_ids=["skills:index"]) == ""
    assert skills_index_prompt_block(rt, disabled_ids=["skills:auto"]) == ""


def test_slash_catalog_never_injects_disabled_skill(tmp_path: Path) -> None:
    rt = _make_rt(tmp_path)
    _disable_for_session(rt.state_dir, "sess_slash", ["skill:accessibility-engineering"])

    with bind_tool_session("sess_slash"):
        listed = list_slash_commands(rt=rt)
        names = {s["skill_name"] for s in listed["skills"]}
        assert "accessibility-engineering" not in names
        assert "pytest-hygiene" in names

        extracted = extract_inline_slash_commands("/accessibility-engineering audit this page", rt=rt)
        assert extracted is None

        enabled = extract_inline_slash_commands("/pytest-hygiene check tests", rt=rt)
        assert enabled is not None
        assert "ENABLED_PROCEDURE" in enabled["directive"]


def test_specialist_context_omits_disabled_assigned_skills(tmp_path: Path) -> None:
    rt = _make_rt(tmp_path)
    _disable_globally(rt.state_dir, ["accessibility-engineering"])
    bot = SimpleNamespace(
        bot_id="auditor",
        name="Auditor",
        kind="agent",
        skills=["accessibility-engineering", "pytest-hygiene"],
    )
    init_specialist_ws(rt.state_dir, bot, patch={"skills": ["accessibility-engineering", "pytest-hygiene"]}, listing=False)
    ctx = specialist_context(rt, bot)
    assert "accessibility-engineering" not in ctx
    assert "pytest-hygiene" in ctx
