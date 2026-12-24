"""Tests for first-class SQLite WAL Projects repository and `/v1/projects` HTTP CRUD routes."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway import GatewayAuthPolicy, GatewayStore, create_gateway_app
from jaeger_gateway.projects_repo import ProjectsRepository


def _make_app(db_path: Path):
    store = GatewayStore(db_path)
    app = create_gateway_app(
        store=store,
        coordinator=Mock(),
        hub=Mock(),
        auth=GatewayAuthPolicy(tokens={"owner-tok": "owner:loopback", "guest-tok": "guest:viewer"}),
    )
    return app, store


def test_projects_repo_wal_persistence_and_sessions(tmp_path: Path) -> None:
    db_path = tmp_path / "gateway.sqlite3"
    store1 = GatewayStore(db_path)
    repo1 = ProjectsRepository(store1)

    created = repo1.create_project(
        project_id="proj-alpha",
        name="Alpha Workspace",
        root_path=str(tmp_path),
        instructions="Follow strict typing and keep modules under 500 LOC.",
        pinned_files=["README.md", "pyproject.toml", "README.md"],
        memory_scope="project_only",
        session_ids=["sess_1"],
    )
    assert created["project_id"] == "proj-alpha"
    assert created["pinned_files"] == ["README.md", "pyproject.toml"]
    assert created["pinned_files_json"] == '["README.md", "pyproject.toml"]'
    assert created["memory_scope"] == "project_only"
    assert created["session_ids"] == ["sess_1"]
    assert created["created_at"] > 0 and created["updated_at"] >= created["created_at"]

    # Reopen against the same SQLite WAL database to verify durability.
    store2 = GatewayStore(db_path)
    repo2 = ProjectsRepository(store2)
    loaded = repo2.get_project("proj-alpha")
    assert loaded is not None
    assert loaded["name"] == "Alpha Workspace"
    assert loaded["instructions"] == "Follow strict typing and keep modules under 500 LOC."
    assert loaded["session_ids"] == ["sess_1"]

    linked = repo2.link_session("proj-alpha", "sess_2")
    assert linked is not None and linked["session_ids"] == ["sess_1", "sess_2"]
    assert [p["project_id"] for p in repo2.projects_for_session("sess_2")] == ["proj-alpha"]

    unlinked = repo2.unlink_session("proj-alpha", "sess_1")
    assert unlinked is not None and unlinked["session_ids"] == ["sess_2"]

    assert repo2.delete_project("proj-alpha") is True
    assert repo2.get_project("proj-alpha") is None
    assert repo2.projects_for_session("sess_2") == []


@pytest.mark.asyncio
async def test_projects_http_crud_and_session_links(tmp_path: Path) -> None:
    db_path = tmp_path / "gateway.sqlite3"
    app, _store = _make_app(db_path)
    owner = {"Authorization": "Bearer owner-tok"}
    guest = {"Authorization": "Bearer guest-tok"}

    async with TestClient(TestServer(app)) as client:
        # Auth guards
        assert (await client.get("/v1/projects")).status == 401
        assert (await client.get("/v1/projects", headers=guest)).status == 403
        assert (await client.post("/v1/projects", headers=guest, json={"name": "Nope"})).status == 403

        # Empty list
        r0 = await client.get("/v1/projects", headers=owner)
        assert r0.status == 200
        assert (await r0.json()) == {"ok": True, "projects": [], "count": 0}

        # Create
        r_create = await client.post(
            "/v1/projects",
            headers=owner,
            json={
                "project_id": "jaeger-core",
                "name": "Jaeger Core",
                "root_path": "/tmp/jaeger",
                "instructions": "Keep package layering clean.",
                "pinned_files": ["AGENTS.md", "docs/README.md"],
                "memory_scope": "project_only",
            },
        )
        assert r_create.status == 201
        created = (await r_create.json())["project"]
        assert created["project_id"] == "jaeger-core"
        assert created["pinned_files"] == ["AGENTS.md", "docs/README.md"]
        assert created["memory_scope"] == "project_only"

        # Duplicate conflict
        r_dup = await client.post(
            "/v1/projects",
            headers=owner,
            json={"project_id": "jaeger-core", "name": "Duplicate"},
        )
        assert r_dup.status == 409

        # Validation failures
        r_bad = await client.post(
            "/v1/projects",
            headers=owner,
            json={"name": "Bad Scope", "memory_scope": "global_invalid"},
        )
        assert r_bad.status == 400

        # GET single
        r_get = await client.get("/v1/projects/jaeger-core", headers=owner)
        assert r_get.status == 200
        assert (await r_get.json())["project"]["name"] == "Jaeger Core"

        # PATCH
        r_patch = await client.patch(
            "/v1/projects/jaeger-core",
            headers=owner,
            json={
                "name": "Jaeger Core v2",
                "pinned_files": ["AGENTS.md"],
                "memory_scope": "shared",
            },
        )
        assert r_patch.status == 200
        patched = (await r_patch.json())["project"]
        assert patched["name"] == "Jaeger Core v2"
        assert patched["pinned_files"] == ["AGENTS.md"]
        assert patched["memory_scope"] == "shared"

        # Link and unlink sessions
        r_link = await client.post(
            "/v1/projects/jaeger-core/sessions",
            headers=owner,
            json={"session_ids": ["sess_a", "sess_b"]},
        )
        assert r_link.status == 200
        assert (await r_link.json())["session_ids"] == ["sess_a", "sess_b"]

        r_by_sess = await client.get("/v1/projects?session_id=sess_b", headers=owner)
        assert r_by_sess.status == 200
        assert [p["project_id"] for p in (await r_by_sess.json())["projects"]] == ["jaeger-core"]

        r_unlink = await client.post(
            "/v1/projects/jaeger-core/sessions",
            headers=owner,
            json={"action": "unlink", "session_id": "sess_a"},
        )
        assert r_unlink.status == 200
        assert (await r_unlink.json())["session_ids"] == ["sess_b"]

        # Delete
        r_del = await client.delete("/v1/projects/jaeger-core", headers=owner)
        assert r_del.status == 200
        assert (await r_del.json())["deleted"] is True

        # Missing returns 404
        assert (await client.get("/v1/projects/jaeger-core", headers=owner)).status == 404
        assert (await client.delete("/v1/projects/jaeger-core", headers=owner)).status == 404
        assert (await client.patch("/v1/projects/jaeger-core", headers=owner, json={"name": "X"})).status == 404
        assert (
            await client.post("/v1/projects/jaeger-core/sessions", headers=owner, json={"session_id": "sess_z"})
        ).status == 404
