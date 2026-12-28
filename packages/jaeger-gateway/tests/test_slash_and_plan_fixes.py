"""Regression tests for BUG-110 (dead catalog slash commands), BUG-111 (Phone RPC workflow expansion), and BUG-114 (plan_cancel)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest


def test_bug110_tool_workspace_catalog_omits_dead_terminal_commands(tmp_path: Path) -> None:
    from jaeger_gateway.runtime_modules.slash_catalog import SLASH_COMMAND_SPECS
    from jaeger_gateway.tool_workspace import SLASH_COMMANDS, ToolWorkspace

    dead = {"/droid", "/identity", "/goals", "/open", "/quit"}
    ws = ToolWorkspace(tmp_path)
    catalog = ws.catalog()
    names = {row["name"] for row in catalog["slash_commands"]}
    canonical_names = {spec["name"] for spec in SLASH_COMMAND_SPECS}

    assert names.isdisjoint(dead), f"Dead commands still in catalog: {names & dead}"
    assert {name for name, _ in SLASH_COMMANDS}.isdisjoint(dead)
    assert names == canonical_names


@pytest.mark.parametrize(
    "raw_cmd",
    [
        "/fix broken auth test",
        "/ship release notes",
        "/audit gateway routes",
        "/debug flaky ws reconnect",
        "/qa checkout flow",
        "/teamwork audit routes",
        "/swarm benchmark search",
        "/boost refactor scheduler",
        "/grill-me new cache design",
        "/review latest diff",
        "/schedule daily backup",
        "/learn prefer concise diffs",
        "/goal finish phase 2 parity",
        "/plan build caching layer",
    ],
)
def test_bug111_execute_phone_slash_command_expands_all_14_workflows(raw_cmd: str) -> None:
    from jaeger_gateway.runtime_modules.slash_commands import (
        execute_phone_slash_command,
    )

    res = execute_phone_slash_command(raw_cmd, session_id="sess_phone_test")
    assert res["ok"] is True
    assert res["type"] == "send"
    assert res["command"] == raw_cmd
    assert res["message"] == raw_cmd
    assert res["display"] == raw_cmd
    assert res["session_id"] == "sess_phone_test"
    assert res["workflow"] is True
    assert isinstance(res["directive"], str) and len(res["directive"]) > 10
    assert isinstance(res["workflow_meta"], dict)
    # Must be strictly JSON-serializable for Phone WS RPC framing.
    json.dumps(res)


def test_bug111_execute_phone_slash_command_still_rejects_unknown() -> None:
    from jaeger_gateway.runtime_modules.slash_commands import (
        execute_phone_slash_command,
    )

    res = execute_phone_slash_command("/definitely_unknown_cmd_xyz")
    assert res["ok"] is False
    assert "Unknown slash command" in res["error"]


def test_bug114_project_board_update_supports_plan_cancel(tmp_path: Path) -> None:
    from jaeger_gateway.projects_repo import ProjectsRepository
    from jaeger_gateway.runtime_modules.predictive_synthesis import (
        _TRUSTED_SUPERVISED_SESSION,
        ACTIVE_RUN_CONTEXT,
        resolve_dispatch_session_id,
    )
    from jaeger_gateway.runtime_modules.project_plan_tools import (
        _PROJECT_PLAN_MOVES,
        project_board_update,
    )
    from jaeger_gateway.store import GatewayStore
    from jaeger_orchestration import TaskBoard, create_project_plan

    assert "plan_cancel" in _PROJECT_PLAN_MOVES

    store = GatewayStore(tmp_path / "state" / "gateway.db")
    ws = tmp_path / "ws"
    ws.mkdir()
    proj = ProjectsRepository(store).create_project(name="CancelProj", root_path=str(ws))
    board = TaskBoard(tmp_path / "state")
    plan = create_project_plan(
        board,
        project_id=proj["project_id"],
        title="Cancelable Plan",
        owner="swe",
        steps=[{"key": "s1", "title": "Step 1", "brief": "Write a.txt", "deliverables": ["a.txt"]}],
        auto_run=True,
    )
    assert plan["state"] == "active"

    events: list[tuple[str, dict]] = []
    rt = SimpleNamespace(
        workspace=ws,
        _workspace_for_session=lambda _sid: ws,
        store=store,
        projects=ProjectsRepository(store),
        task_board=board,
        _active_board_items={},
        _task_board_list=lambda state="": {"ok": True, "items": []},
        _task_board_update=lambda **kw: {"ok": False, "error": "should not fall through"},
        board_dispatcher=SimpleNamespace(poke=lambda: None, last_continuation_audit=None),
        global_bus=SimpleNamespace(publish=lambda name, payload: events.append((name, payload))),
        authorized_grants=SimpleNamespace(get_settings=lambda: SimpleNamespace(owner_autonomy=True)),
    )

    sid = resolve_dispatch_session_id(rt)
    tok1 = ACTIVE_RUN_CONTEXT.set({"owner_local": True, "session_id": sid, "owner_prompt": "cancel the plan"})
    tok2 = _TRUSTED_SUPERVISED_SESSION.set(sid)
    try:
        cancelled = project_board_update(
            rt,
            move="plan_cancel",
            project_id=proj["project_id"],
            plan_id=plan["id"],
        )
        assert cancelled["ok"] is True
        assert cancelled["project_id"] == proj["project_id"]
        assert cancelled["plan"]["id"] == plan["id"]
        assert any(name == "work_plan.updated" and p.get("plan_id") == plan["id"] for name, p in events)
        items = [board.get(iid) for iid in plan["item_ids"]]
        assert items and all(i is not None and i.state == "cancelled" for i in items)
    finally:
        ACTIVE_RUN_CONTEXT.reset(tok1)
        _TRUSTED_SUPERVISED_SESSION.reset(tok2)
