"""Regression tests for workspace decoupling, arbitrary folder access, and subagent folder scoping."""

from __future__ import annotations

from pathlib import Path

import pytest

from jaeger_contracts import AutonomyMode, SandboxProfile
from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.projects_repo import ProjectsRepository
from jaeger_gateway.routes_workspace import _roots
from jaeger_gateway.runtime_modules.subagent_delegator import _resolve_delegate_workspace
from jaeger_gateway.runtime_modules.subagent_loop_builder import build_subagent_loop
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.tool_workspace import ToolWorkspace


def test_workspace_routes_include_registered_projects_and_session_workspaces(tmp_path: Path):
    base_ws = tmp_path / "jaeger-workspace"
    other_proj = tmp_path / "my-app"
    sess_dir = tmp_path / "notes-folder"
    for d in (base_ws, other_proj, sess_dir):
        d.mkdir()

    store = GatewayStore(tmp_path / "modular_gateway.sqlite3")
    ProjectsRepository(store).create_project(name="My App", root_path=str(other_proj))
    store.create_session(title="Notes", workspace=str(sess_dir))

    roots = _roots(ToolWorkspace(base_ws), None, store=store)
    assert base_ws.resolve() in roots
    assert other_proj.resolve() in roots
    assert sess_dir.resolve() in roots


def test_delegate_workspace_supports_explicit_folder_and_rejects_home_root_and_secrets(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    default_ws = tmp_path / "default-ws"
    target_dir = tmp_path / "focused-folder"
    secret_dir = tmp_path / ".ssh"
    for d in (default_ws, target_dir, secret_dir):
        d.mkdir()

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=default_ws, portable_core=True)
    try:
        proj, target, _, _ = _resolve_delegate_workspace(
            rt,
            supervised=None,
            clean_role="worker",
            task_title="Edit focused folder",
            isolate_worktree=False,
            resume_worktree=None,
            explicit_workspace=target_dir,
        )
        assert proj == target_dir.resolve()
        assert target == target_dir.resolve()

        with pytest.raises(ValueError, match="home directory or root"):
            _resolve_delegate_workspace(
                rt,
                supervised=None,
                clean_role="worker",
                task_title="Bad home",
                isolate_worktree=False,
                resume_worktree=None,
                explicit_workspace=Path.home(),
            )

        with pytest.raises(ValueError, match="restricted credential"):
            _resolve_delegate_workspace(
                rt,
                supervised=None,
                clean_role="worker",
                task_title="Bad secret",
                isolate_worktree=False,
                resume_worktree=None,
                explicit_workspace=secret_dir,
            )
    finally:
        rt.close()


def test_interactive_subagent_capped_at_workspace_sandbox_even_when_main_agent_is_full_access(
    tmp_path: Path, monkeypatch,
):
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    default_ws = tmp_path / "default-ws"
    child_dir = tmp_path / "child-folder"
    default_ws.mkdir()
    child_dir.mkdir()

    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=default_ws, portable_core=True)
    try:
        rt._autonomy_mode = AutonomyMode.FULL_ACCESS
        profile = SandboxProfile(workspace=child_dir, allow_network=True, read_only_default=False)
        loop = build_subagent_loop(
            rt,
            child_id="sub_test_scope",
            role="worker",
            effective_profile=profile,
            is_autonomous=False,
        )
        assert loop._tools._autonomy_mode == AutonomyMode.WORKSPACE_SANDBOX
        assert loop._tools._workspace == child_dir.resolve()
    finally:
        rt.close()


def test_routine_profile_honors_owner_autonomy_and_smart_approvals_instead_of_hardcoded_readonly(
    tmp_path: Path, monkeypatch,
):
    from jaeger_gateway.runtime_modules.grokbot_team_service import _routine_profile

    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    ws = tmp_path / "ws"
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        # With owner_autonomy enabled + smart approvals (workspace_sandbox), scheduled routines can write
        rt.authorized_grants.update_settings(owner_autonomy=True)
        rt._autonomy_mode = AutonomyMode.WORKSPACE_SANDBOX
        p_sched = _routine_profile(rt, "", trigger_type="schedule")
        assert p_sched.read_only_default is False
        assert p_sched.allow_network is True

        # Untrusted external webhooks stay fail-closed read-only
        p_hook = _routine_profile(rt, "", trigger_type="webhook")
        assert p_hook.read_only_default is True
        assert p_hook.allow_network is False

        # ask_on_write stays read-only
        rt._autonomy_mode = AutonomyMode.ASK_ON_WRITE
        p_ask = _routine_profile(rt, "", trigger_type="schedule")
        assert p_ask.read_only_default is True
    finally:
        rt.close()


def test_owner_approved_out_of_workspace_write_succeeds_in_workspace_sandbox(tmp_path: Path):
    from jaeger_contracts import DecisionKind, PolicyVerdict
    from jaeger_tools import ToolRegistry, register_builtin_tools

    ws = tmp_path / "workspace"
    outside = tmp_path / "desktop-folder"
    ws.mkdir()
    outside.mkdir()
    target = outside / "note.txt"

    class _RequireApprovalPolicy:
        def evaluate(self, proposal):
            return PolicyVerdict(decision=DecisionKind.REQUIRE_APPROVAL, reason="outside workspace", policy_name="test")

    reg = ToolRegistry(
        workspace=ws,
        policy=_RequireApprovalPolicy(),
        autonomy_mode=AutonomyMode.WORKSPACE_SANDBOX,
        approval_handler=lambda _p, _v: True,
    )
    register_builtin_tools(reg, workspace=ws, include_macos=False, include_process_tools=False)
    res = reg.execute("write_file", {"path": str(target), "content": "approved edit"})
    assert res.ok is True, res.error
    assert target.read_text(encoding="utf-8") == "approved edit"


def test_nexus_custom_profile_is_writable_by_default(tmp_path: Path):
    from jaeger_gateway import native_identity
    from jaeger_gateway.store import GatewayStore

    store = GatewayStore(tmp_path / "gw.db")
    with store._connect() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS nexus_agent_profiles (agent_id TEXT PRIMARY KEY, name TEXT NOT NULL)"
        )
        db.execute(
            "INSERT INTO nexus_agent_profiles (agent_id, name) VALUES (?, ?)",
            ("profile-custom1", "Builder"),
        )
    loaded = native_identity.load(store, "profile-custom1")
    assert loaded is not None
    agent, _identity = loaded
    assert agent.read_only is False


def test_grokbot_team_tools_honor_owner_autonomy_and_smart_approvals(tmp_path: Path):
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_gateway.tools.tools_grokbot_team import register_grokbot_team_tools

    ws = tmp_path / "workspace"
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        tools: dict[str, object] = {}
        register_grokbot_team_tools(rt, lambda name, _desc, _schema, fn, **_kw: tools.update({name: fn}))
        rt.authorized_grants.update_settings(owner_autonomy=True)
        rt._autonomy_mode = AutonomyMode.WORKSPACE_SANDBOX

        saved = tools["save_routine"]({
            "bot_id": "chief",
            "name": "Self Check",
            "instruction": "Inspect status",
            "trigger_type": "cron",
            "cron_expr": "0 9 * * *",
            "enabled": True,
        })
        assert saved["ok"] is True
        assert saved["routine"]["enabled"] is True

        # Editing an existing routine also succeeds under owner_autonomy
        updated = tools["save_routine"]({
            "routine_id": saved["routine"]["routine_id"],
            "bot_id": "chief",
            "name": "Self Check Updated",
            "instruction": "Inspect status v2",
            "trigger_type": "cron",
            "cron_expr": "0 9 * * *",
            "enabled": True,
        })
        assert updated["ok"] is True
        assert updated["routine"]["name"] == "Self Check Updated"

        # Switching to ask_on_write re-engages owner review gate
        rt._autonomy_mode = AutonomyMode.ASK_ON_WRITE
        blocked = tools["save_routine"]({"name": "Blocked", "instruction": "x", "enabled": True})
        assert blocked["ok"] is False
    finally:
        rt.close()


def test_direct_owner_order_can_operate_outside_workspace_while_secrets_stay_blocked(tmp_path: Path):
    from jaeger_authority import PolicyEngine
    from jaeger_tools import ToolRegistry, register_builtin_tools
    from jaeger_tools.registry import bind_direct_owner_order

    ws = tmp_path / "workspace"
    outside = tmp_path / "other-folder"
    ws.mkdir()
    outside.mkdir()
    target = outside / "direct.txt"

    reg = ToolRegistry(
        workspace=ws,
        policy=PolicyEngine(),
        autonomy_mode=AutonomyMode.WORKSPACE_SANDBOX,
    )
    register_builtin_tools(reg, workspace=ws, include_macos=False, include_process_tools=True)

    # Without direct owner order context, write outside workspace requires approval (no handler -> blocked)
    blocked = reg.execute("write_file", {"path": str(target), "content": "nope"})
    assert blocked.ok is False

    # With a direct authenticated owner order in chat, non-secret outside-workspace read/write/shell work
    with bind_direct_owner_order(True):
        wrote = reg.execute("write_file", {"path": str(target), "content": "direct order ok"})
        assert wrote.ok is True, wrote.error
        read_res = reg.execute("read_file", {"path": str(target)})
        assert read_res.ok is True and "direct order ok" in read_res.output
        sh_res = reg.execute("shell", {"command": "pwd", "cwd": str(outside)})
        assert sh_res.ok is True, sh_res.error
        assert outside.name in sh_res.output

        # Hard safety floor: protected secret stores (~/.ssh) STILL stay denied!
        secret = reg.execute("read_file", {"path": "~/.ssh/id_rsa"})
        assert secret.ok is False
        assert "denied" in (secret.error or "").lower()
