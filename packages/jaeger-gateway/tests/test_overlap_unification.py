"""Regression tests for Wave 3 repo-wide overlapping store unifications and path fixes."""

from __future__ import annotations

from pathlib import Path

from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.compat.hermes.phone_api_kanban import _KanbanStore
from jaeger_gateway.compat.hermes.phone_api_state import PhoneBridgeState
from jaeger_gateway.compat.hermes.phone_ws_rpc_groups_ops import handle_groups_ws_rpc
from jaeger_gateway.compat.hermes.phone_ws_rpc_sessions import handle_profiles_projects_rollback_ws_rpc
from jaeger_gateway.core_groups_store import CoreGroupStore
from jaeger_gateway.hermes_importer import HermesImporter
from jaeger_gateway.projects_repo import ProjectsRepository
from jaeger_gateway.store import GatewayStore
from jaeger_orchestration import TaskBoard


def test_group_ws_rpc_operates_on_core_group_store_without_keyerror_and_mirrors(tmp_path: Path):
    store = GatewayStore(tmp_path / "modular_gateway.sqlite3")
    cg = CoreGroupStore(store)
    created = cg.create_group(name="Core Only Room", members=[{"member_id": "jaeger", "role": "member"}])
    gid = created["group_id"]
    pstate = PhoneBridgeState(tmp_path / "phone_bridge_state.json")

    sent = handle_groups_ws_rpc(
        "groups.send",
        {"room_id": gid, "text": "Hello from phone", "sender": "user"},
        state=pstate,
        store=store,
        core_groups=cg,
        workspace_root=tmp_path,
    )
    assert sent is not None and sent["ok"] is True
    msgs = cg.list_messages(gid)
    assert any(m["content"] == "Hello from phone" for m in msgs)

    updated = handle_groups_ws_rpc(
        "groups.members.update",
        {"room_id": gid, "members": [{"id": "alpha", "role": "ops"}]},
        state=pstate,
        store=store,
        core_groups=cg,
        workspace_root=tmp_path,
    )
    assert updated is not None and updated["ok"] is True

    disbanded = handle_groups_ws_rpc(
        "groups.disband",
        {"room_id": gid},
        state=pstate,
        store=store,
        core_groups=cg,
        workspace_root=tmp_path,
    )
    assert disbanded is not None and disbanded["ok"] is True
    refreshed = cg.get_group(gid)
    assert refreshed is not None and refreshed["status"] == "archived"


def test_phone_projects_rpc_resolves_canonical_projects_repository(tmp_path: Path):
    ws = tmp_path / "repo"
    ws.mkdir()
    store = GatewayStore(tmp_path / "modular_gateway.sqlite3")
    repo = ProjectsRepository(store)
    created = repo.create_project(name="Canonical Proj", root_path=str(ws))
    pid = created["project_id"]
    pstate = PhoneBridgeState(tmp_path / "phone_bridge_state.json")

    active = handle_profiles_projects_rollback_ws_rpc(
        "projects.set_active",
        {"id": pid},
        store=store,
        state=pstate,
        workspace_root=tmp_path,
        projects_repo=repo,
    )
    assert active is not None and active["active_project_id"] == pid

    found = handle_profiles_projects_rollback_ws_rpc(
        "projects.for_cwd",
        {"cwd": str(ws)},
        store=store,
        state=pstate,
        workspace_root=tmp_path,
        projects_repo=repo,
    )
    assert found is not None and found["project"] is not None and found["project"]["id"] == pid

    archived = handle_profiles_projects_rollback_ws_rpc(
        "projects.archive",
        {"id": pid, "archived": True},
        store=store,
        state=pstate,
        workspace_root=tmp_path,
        projects_repo=repo,
    )
    assert archived is not None and archived["project"]["archived"] is True


def test_phone_kanban_create_task_writes_to_canonical_task_board(tmp_path: Path):
    ks = _KanbanStore(tmp_path / "kanban_boards.json")
    created = ks.create_task({"title": "Unify phone tasks", "priority": "high", "assignee": "alpha"})
    assert created["id"].startswith("tb_")

    tb = TaskBoard(tmp_path)
    items = tb.list_items(limit=20)
    assert any(it.item_id == created["id"] and it.title == "Unify phone tasks" for it in items)


def test_hermes_importer_defaults_to_modular_gateway_sqlite3(tmp_path: Path):
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    imp = HermesImporter(src, dst)
    assert imp.target_db.name == "modular_gateway.sqlite3"


def test_runtime_shares_single_cognition_graph_with_identity_store(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    ws = tmp_path / "ws"
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        assert rt.cognition_graph is rt.identity.owner_model._graph
    finally:
        rt.close()
