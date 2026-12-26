"""Split-brain regression tests for PhoneBridgeState delegation, CoreGroupStore, and PhoneListener cron jobs."""
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.compat.hermes.phone_api_state import PhoneBridgeState
from jaeger_gateway.compat.hermes.phone_transport import PhoneListener
from jaeger_gateway.compat.hermes.phone_ws_rpc_dispatch import dispatch_extended_phone_ws_rpc
from jaeger_gateway.core_groups_store import CoreGroupStore
from jaeger_gateway.projects_repo import ProjectsRepository
from jaeger_gateway.store import GatewayStore
from jaeger_mcp import LiveMCPManager, MCPServerConfig


def _caller() -> SimpleNamespace:
    return SimpleNamespace(actor="owner:local", is_owner=True, scopes=frozenset({"chat", "phone:specialist"}))


@pytest.mark.asyncio
async def test_phone_listener_cron_jobs_returns_real_scheduled_jobs(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    sess = store.create_session(title="Cron Test")
    sid = str(sess["session_id"])
    created = store.create_scheduled_job(
        session_id=sid,
        prompt="Check nightly build status",
        due_at=time.time() + 1800.0,
        metadata={"name": "Nightly Build", "schedule": "0 2 * * *"},
    )
    listener = PhoneListener(store, handler=lambda _req: web.Response(text="ok"))
    listener.sessions["tok-valid"] = ("dev-1", "bind-1", time.time() + 3600, None)
    # Bypass device binding DB check for this unit test
    store.valid_chat = lambda *_args, **_kwargs: True  # type: ignore[method-assign]

    app = web.Application()
    app.router.add_get("/api/cron/jobs", listener.cron_jobs)
    async with TestClient(TestServer(app)) as client:
        resp = await client.get("/api/cron/jobs", headers={"Authorization": "Bearer tok-valid"})
        assert resp.status == 200
        jobs = await resp.json()
        assert isinstance(jobs, list)
        assert len(jobs) == 1
        assert jobs[0]["id"] == created["job_id"]
        assert jobs[0]["prompt"] == "Check nightly build status"
        assert jobs[0]["name"] == "Nightly Build"
        assert jobs[0]["enabled"] is True


def test_approval_pending_reads_real_gateway_store_approvals(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    sess = store.create_session(title="Approvals")
    sid = str(sess["session_id"])
    appr = store.create_approval(sid, "shell_exec", "Run deployment script?")
    state = PhoneBridgeState(tmp_path / "phone_state.json")

    res = dispatch_extended_phone_ws_rpc(
        "approval.pending",
        {},
        store=store,
        authority=None,
        caller=_caller(),
        state=state,
        workspace_root=tmp_path,
    )
    assert res is not None
    assert res["count"] == 1
    assert res["approvals"][0]["id"] == appr["approval_id"]
    assert res["approvals"][0]["approval_id"] == appr["approval_id"]
    assert res["approvals"][0]["tool_name"] == "shell_exec"


def test_config_set_approval_mode_and_yolo_invokes_execution_mode_setter(tmp_path: Path) -> None:
    state = PhoneBridgeState(tmp_path / "phone_state.json")
    calls: list[str] = []

    def fake_setter(*, mode: str) -> dict[str, Any]:
        calls.append(mode)
        return {"ok": True, "autonomy_mode": mode}

    res_yolo = dispatch_extended_phone_ws_rpc(
        "config.set",
        {"key": "yolo", "value": True},
        store=None,
        authority=None,
        caller=_caller(),
        state=state,
        workspace_root=tmp_path,
        execution_mode_setter=fake_setter,
    )
    assert res_yolo is not None and res_yolo["ok"] is True
    assert res_yolo["autonomy_mode"] == "full_access"

    res_mode = dispatch_extended_phone_ws_rpc(
        "config.set",
        {"key": "approval_mode", "value": "manual"},
        store=None,
        authority=None,
        caller=_caller(),
        state=state,
        workspace_root=tmp_path,
        runtime=SimpleNamespace(set_execution_mode=fake_setter),
    )
    assert res_mode is not None and res_mode["ok"] is True
    assert res_mode["autonomy_mode"] == "ask_on_write"
    assert calls == ["full_access", "ask_on_write"]


def test_groups_create_list_get_backed_by_core_group_store(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    core_groups = CoreGroupStore(store)
    # Seed a group directly in CoreGroupStore (as Nexus HTTP API would)
    seeded = core_groups.create_group(
        name="Ops Room",
        group_id="grp_ops_1",
        members=[{"member_id": "jaeger", "display_name": "Jaeger", "kind": "agent", "role": "owner"}],
    )
    state = PhoneBridgeState(tmp_path / "phone_state.json")

    listed = dispatch_extended_phone_ws_rpc(
        "groups.list",
        {},
        store=store,
        authority=None,
        caller=_caller(),
        state=state,
        workspace_root=tmp_path,
        core_groups=core_groups,
    )
    assert listed is not None
    rooms = listed["rooms"]
    assert any(
        r["id"] == seeded["group_id"]
        and r["group_id"] == seeded["group_id"]
        and r["title"] == "Ops Room"
        and r["status"] == "active"
        and len(r["members"]) == 1
        for r in rooms
    )

    fetched = dispatch_extended_phone_ws_rpc(
        "groups.get",
        {"group_id": "grp_ops_1"},
        store=store,
        authority=None,
        caller=_caller(),
        state=state,
        workspace_root=tmp_path,
        core_groups=core_groups,
    )
    assert fetched is not None
    assert fetched["room"]["id"] == "grp_ops_1"
    assert fetched["room"]["group_id"] == "grp_ops_1"
    assert fetched["room"]["title"] == "Ops Room"

    created = dispatch_extended_phone_ws_rpc(
        "groups.create",
        {"name": "Phone Room", "members": ["jaeger"]},
        store=store,
        authority=None,
        caller=_caller(),
        state=state,
        workspace_root=tmp_path,
        core_groups=core_groups,
    )
    assert created is not None and created["ok"] is True
    new_gid = created["room"]["group_id"]
    persisted = core_groups.get_group(new_gid)
    assert persisted is not None
    assert persisted["name"] == "Phone Room"


def test_session_cwd_projects_and_mcp_delegate_to_authoritative_stores(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    sess = store.create_session(title="Workspace Sync")
    sid = str(sess["session_id"])
    subdir = tmp_path / "repo_a"
    subdir.mkdir()
    state = PhoneBridgeState(tmp_path / "phone_state.json")

    cwd_res = dispatch_extended_phone_ws_rpc(
        "session.cwd.set",
        {"session_id": sid, "cwd": str(subdir)},
        store=store,
        authority=None,
        caller=_caller(),
        state=state,
        workspace_root=tmp_path,
    )
    assert cwd_res is not None and cwd_res["ok"] is True
    assert store.get_session(sid)["workspace"] == str(subdir.resolve())

    projects_repo = ProjectsRepository(store)
    proj_create = dispatch_extended_phone_ws_rpc(
        "projects.create",
        {"name": "Alpha", "path": "repo_a"},
        store=store,
        authority=None,
        caller=_caller(),
        state=state,
        workspace_root=tmp_path,
        projects_repo=projects_repo,
    )
    assert proj_create is not None and proj_create["ok"] is True
    pid = proj_create["project"]["id"]
    assert projects_repo.get_project(pid) is not None

    proj_list = dispatch_extended_phone_ws_rpc(
        "projects.list",
        {},
        store=store,
        authority=None,
        caller=_caller(),
        state=state,
        workspace_root=tmp_path,
        projects_repo=projects_repo,
    )
    assert proj_list is not None
    assert any(p["id"] == pid for p in proj_list["projects"])

    mcp = LiveMCPManager([MCPServerConfig(name="github", transport="streamable_http", url="http://127.0.0.1:9999/mcp")])
    runtime = SimpleNamespace(mcp=mcp)
    mcp_list = dispatch_extended_phone_ws_rpc(
        "mcp.servers.list",
        {},
        store=store,
        authority=None,
        caller=_caller(),
        state=state,
        workspace_root=tmp_path,
        runtime=runtime,
    )
    assert mcp_list is not None
    assert any(s["name"] == "github" for s in mcp_list["servers"])

    mcp_status = dispatch_extended_phone_ws_rpc(
        "mcp.servers.status",
        {},
        store=store,
        authority=None,
        caller=_caller(),
        state=state,
        workspace_root=tmp_path,
        runtime=runtime,
    )
    assert mcp_status is not None
    assert any(s["name"] == "github" for s in mcp_status["servers"])
