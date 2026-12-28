"""Regression tests for F-028: disabled skills must never enter model context."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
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
from jaeger_skills import WorkspaceSkillStore
from jaeger_tools.registry import bind_tool_session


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



def test_slash_expansion_sees_session_disable_via_active_run_context_without_tool_session(
    tmp_path: Path,
) -> None:
    """Real turn_runner.py:283 path: ACTIVE_RUN_CONTEXT is set before any tool session is bound."""
    from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
    from jaeger_gateway.routes_session_context import _save_all_overrides
    from jaeger_gateway.runtime_modules.slash_catalog import (
        expand_workflow_slash_command,
    )

    rt = _make_rt(tmp_path)
    _save_all_overrides(rt.state_dir, {"sess-turn-1": {"disabled_ids": ["skill:accessibility-engineering"]}})

    token = ACTIVE_RUN_CONTEXT.set({"session_id": "sess-turn-1"})
    try:
        expanded = expand_workflow_slash_command("Please run /accessibility-engineering on index.html", rt=rt)
        assert expanded is None
    finally:
        ACTIVE_RUN_CONTEXT.reset(token)

    token2 = ACTIVE_RUN_CONTEXT.set({"session_id": "sess-turn-other"})
    try:
        expanded_other = expand_workflow_slash_command("Please run /accessibility-engineering on index.html", rt=rt)
        assert expanded_other is not None
    finally:
        ACTIVE_RUN_CONTEXT.reset(token2)


def test_v1_commands_route_filters_global_and_session_disabled_skills(tmp_path: Path) -> None:
    """Real HTTP GET /v1/commands route enforces both global phone_bridge_state and session disables."""
    import asyncio

    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway.routes_session_context import _save_all_overrides
    from jaeger_gateway.routes_tools_skills import register_tools_skills_routes

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    (state_dir / "phone_bridge_state.json").write_text(
        json.dumps({"skills_disabled": {"global-blocked": True}}),
        encoding="utf-8",
    )
    _save_all_overrides(state_dir, {"sess-http-1": {"disabled_ids": ["skill:session-blocked"]}})

    fake_store = SimpleNamespace(db_path=state_dir / "gateway.sqlite3")
    skills_list = [
        {"name": "global-blocked", "description": "Globally disabled"},
        {"name": "session-blocked", "description": "Session disabled"},
        {"name": "allowed-skill", "description": "Allowed"},
    ]

    async def _run() -> None:
        app = web.Application()
        register_tools_skills_routes(app, skills_provider=lambda: skills_list, store=fake_store)
        async with TestClient(TestServer(app)) as client:
            r1 = await client.get("/v1/commands")
            assert r1.status == 200
            d1 = await r1.json()
            names1 = {s["skill_name"] for s in d1["skills"]}
            assert "global-blocked" not in names1
            assert "session-blocked" in names1
            assert "allowed-skill" in names1

            r2 = await client.get("/v1/commands?session_id=sess-http-1")
            assert r2.status == 200
            d2 = await r2.json()
            names2 = {s["skill_name"] for s in d2["skills"]}
            assert "global-blocked" not in names2
            assert "session-blocked" not in names2
            assert "allowed-skill" in names2

    asyncio.run(_run())


def test_subagent_inherits_parent_session_disabled_skills(tmp_path: Path) -> None:
    """Child subagent index, specialist context, and load_unified_skill_bundle inherit parent disables."""
    from jaeger_gateway.routes_session_context import _save_all_overrides
    from jaeger_gateway.runtime_modules.subagent_loop_builder import (
        _build_child_skills_index,
    )

    rt = _make_rt(tmp_path)
    _save_all_overrides(rt.state_dir, {"parent-sess-1": {"disabled_ids": ["skill:accessibility-engineering"]}})

    bot = SimpleNamespace(bot_id="bot1", name="SpecBot", kind="agent", instructions="Help.")
    init_specialist_ws(rt.state_dir, bot, patch={"skills": ["accessibility-engineering", "pytest-hygiene"]}, listing=False)

    rt.subagents = SimpleNamespace(
        get_agent=lambda aid: {"parent_id": "parent-sess-1"} if aid == "child-worker-1" else None
    )
    fake_tools = SimpleNamespace(list_tools=lambda: [{"name": "load_workspace_skill"}])

    idx = _build_child_skills_index(rt, rt.workspace, fake_tools, session_id="child-worker-1")
    assert "accessibility-engineering" not in idx
    assert "pytest-hygiene" in idx

    spec_ctx = specialist_context(rt, bot, session_id="child-worker-1")
    assert "accessibility-engineering" not in spec_ctx
    assert "pytest-hygiene" in spec_ctx

    with pytest.raises(PermissionError, match="disabled"):
        load_unified_skill_bundle(rt, name="accessibility-engineering", session_id="child-worker-1")


def test_delegated_subagent_inherits_origin_session_disabled_skills(tmp_path: Path) -> None:
    """Real subagent_delegator.py shape: parent_id is AGENT_SESSION_ID while real caller is _subagent_meta[child_id]['origin_session']."""
    from jaeger_gateway.routes_session_context import _save_all_overrides
    from jaeger_gateway.runtime_modules.subagent_loop_builder import (
        _build_child_skills_index,
    )
    from jaeger_gateway.store import AGENT_SESSION_ID

    rt = _make_rt(tmp_path)
    _save_all_overrides(rt.state_dir, {"user-chat-session-42": {"disabled_ids": ["skill:accessibility-engineering"]}})

    child_id = "sub_delegate_99"
    rt._subagent_meta = {
        child_id: {
            "agent_id": child_id,
            "role": "coder",
            "goal_id": "",
            "read_only": False,
            "origin_session": "user-chat-session-42",
            "owner_origin": {"session_id": "user-chat-session-42"},
        }
    }
    rt.subagents = SimpleNamespace(
        get_agent=lambda aid: {"agent_id": aid, "parent_id": AGENT_SESSION_ID} if aid == child_id else None
    )
    fake_tools = SimpleNamespace(list_tools=lambda: [{"name": "load_workspace_skill"}])

    # Even when session_id=child_id (as during subagent loop execution), origin_session disables apply
    idx = _build_child_skills_index(rt, rt.workspace, fake_tools, session_id=child_id)
    assert "accessibility-engineering" not in idx
    assert "pytest-hygiene" in idx

    with pytest.raises(PermissionError, match="disabled"):
        load_unified_skill_bundle(rt, name="accessibility-engineering", session_id=child_id)
