"""Tests for P1-6 WorktreePool Gateway runtime wiring and owner-local HTTP routes."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.routes_helpers import ACTOR_KEY
from jaeger_gateway.routes_worktree_pool import WORKTREE_POOL_KEY
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub
from jaeger_tools.worktree_pool import WorktreePool


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-b", "main")
    _git(path, "config", "user.email", "test@jaeger.local")
    _git(path, "config", "user.name", "Jaeger Test")
    (path / "README.md").write_text("hello\n")
    _git(path, "add", "README.md")
    _git(path, "commit", "-m", "init")
    return path


def _make_app(tmp_path: Path, *, pool: WorktreePool | None = None, auth: GatewayAuthPolicy | None = None):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    coord = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda sid, prompt, gen, hub, images=None: {"ok": True, "content": prompt},
    )
    app = create_gateway_app(store=store, coordinator=coord, hub=hub, auth=auth, worktree_pool=pool)
    return app, coord


def test_runtime_lazy_worktree_pool(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state")
    try:
        pool = rt.worktree_pool
        assert isinstance(pool, WorktreePool)
        assert pool.base_dir == (tmp_path / "state" / "worktree-pool").resolve()
        assert rt.worktree_pool is pool
    finally:
        rt.close()


def test_worktree_pool_routes_owner_local_only(tmp_path: Path) -> None:
    pool = WorktreePool(base_dir=tmp_path / "pool", min_free_ratio=0.0, min_free_bytes=0)
    app, coord = _make_app(tmp_path, pool=pool)

    @web.middleware
    async def _force_guest(req: web.Request, handler: Any) -> web.StreamResponse:
        req[ACTOR_KEY] = "guest:remote"
        return await handler(req)

    app.middlewares.append(_force_guest)

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            for method, url in (
                ("GET", "/v1/system/worktrees"),
                ("POST", "/v1/system/worktrees"),
                ("GET", "/v1/system/worktrees/wt_missing"),
                ("POST", "/v1/system/worktrees/wt_missing/snapshot"),
                ("POST", "/v1/system/worktrees/wt_missing/restore"),
                ("POST", "/v1/system/worktrees/wt_missing/merge-back"),
                ("POST", "/v1/system/worktrees/wt_missing/release"),
                ("POST", "/v1/system/worktrees/gc"),
            ):
                resp = await client.request(method, url)
                assert resp.status == 403, f"{method} {url} -> {resp.status}"

    try:
        asyncio.run(_run())
    finally:
        coord.close()


def test_worktree_pool_routes_lifecycle_and_errors(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    pool = WorktreePool(base_dir=tmp_path / "pool", min_free_ratio=0.0, min_free_bytes=0)
    lease = pool.acquire(repo, owner_run="run-1", name="feature-a")
    wt_path = Path(lease.path)
    (wt_path / "note.txt").write_text("draft change\n")

    app, coord = _make_app(tmp_path, pool=pool)
    assert app[WORKTREE_POOL_KEY] is pool

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            # List + counts
            resp = await client.get("/v1/system/worktrees")
            assert resp.status == 200
            data = await resp.json()
            assert data["ok"] is True
            assert data["total"] == 1
            assert data["counts"]["active"] == 1
            assert data["leases"][0]["lease_id"] == lease.lease_id

            # Validation errors
            assert (await client.get("/v1/system/worktrees?state=bogus")).status == 400
            assert (await client.get("/v1/system/worktrees?limit=abc")).status == 400
            assert (await client.get("/v1/system/worktrees/wt_missing")).status == 404

            # Single lease + diff
            resp = await client.get(f"/v1/system/worktrees/{lease.lease_id}?include_diff=1")
            assert resp.status == 200
            detail = await resp.json()
            assert detail["ok"] is True
            assert detail["lease"]["lease_id"] == lease.lease_id
            assert "diff" in detail
            assert "note.txt" in str(detail["diff"])

            # Snapshot
            resp = await client.post(
                f"/v1/system/worktrees/{lease.lease_id}/snapshot",
                json={"message": "pre-crash checkpoint"},
            )
            assert resp.status == 200
            snap = await resp.json()
            assert snap["ok"] is True
            assert snap["snapshot_ref"].startswith("refs/jaeger/worktrees/")

            # Commit change in worktree and merge-back via cherry-pick
            _git(wt_path, "add", "note.txt")
            _git(wt_path, "commit", "-m", "add note")

            # Invalid strategy -> 400
            bad_strat = await client.post(
                f"/v1/system/worktrees/{lease.lease_id}/merge-back",
                json={"strategy": "magic"},
            )
            assert bad_strat.status == 400

            resp = await client.post(
                f"/v1/system/worktrees/{lease.lease_id}/merge-back",
                json={"strategy": "cherry-pick"},
            )
            assert resp.status == 200
            merged = await resp.json()
            assert merged["ok"] is True
            assert merged["result"]["ok"] is True
            assert (repo / "note.txt").read_text() == "draft change\n"

            # Release (discard)
            resp = await client.post(
                f"/v1/system/worktrees/{lease.lease_id}/release",
                json={"discard": True, "delete_branch": True},
            )
            assert resp.status == 200
            rel = await resp.json()
            assert rel["ok"] is True
            assert rel["outcome"]["removed"] is True

            # Restore from snapshot ref
            resp = await client.post(
                f"/v1/system/worktrees/{lease.lease_id}/restore",
                json={"owner_run": "run-2"},
            )
            assert resp.status == 200
            restored = await resp.json()
            assert restored["ok"] is True
            assert restored["lease"]["state"] == "active"
            assert Path(restored["lease"]["path"]).exists()

            # GC removes active restored lease under idle_days=0 / keep_max=0
            restored_id = restored["lease"]["lease_id"]
            resp = await client.post(
                "/v1/system/worktrees/gc",
                json={"idle_days": 0.0, "keep_max": 0},
            )
            assert resp.status == 200
            gc_data = await resp.json()
            assert gc_data["ok"] is True
            assert restored_id in gc_data["removed_ids"]
            assert gc_data["removed_count"] >= 1

    try:
        asyncio.run(_run())
    finally:
        coord.close()


def test_worktree_pool_acquire_route_creates_isolated_worktree(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    pool = WorktreePool(base_dir=tmp_path / "pool", min_free_ratio=0.0, min_free_bytes=0)
    app, coord = _make_app(tmp_path, pool=pool)

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            resp = await client.post(
                "/v1/system/worktrees",
                json={"repo": str(repo), "name": "ui-picker", "session_id": "sess_test_wt"},
            )
            assert resp.status == 201
            body = await resp.json()
            assert body["ok"] is True
            lease = body["lease"]
            assert lease["state"] == "active"
            assert lease["owner_run"] == "sess_test_wt"
            assert Path(lease["path"]).is_dir()

    try:
        asyncio.run(_run())
    finally:
        coord.close()


def test_worktree_pool_merge_back_conflict_returns_409(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "repo")
    pool = WorktreePool(base_dir=tmp_path / "pool", min_free_ratio=0.0, min_free_bytes=0)
    lease = pool.acquire(repo, owner_run="run-conflict", name="conflict-wt")
    wt_path = Path(lease.path)

    (repo / "README.md").write_text("main version\n")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "main edit")

    (wt_path / "README.md").write_text("branch version\n")
    _git(wt_path, "add", "README.md")
    _git(wt_path, "commit", "-m", "branch edit")

    app, coord = _make_app(tmp_path, pool=pool)

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            resp = await client.post(
                f"/v1/system/worktrees/{lease.lease_id}/merge-back",
                json={"strategy": "cherry-pick"},
            )
            assert resp.status == 409
            body = await resp.json()
            assert body["ok"] is False
            assert body["result"]["ok"] is False
            assert "README.md" in body["result"]["conflicts"]

    try:
        asyncio.run(_run())
    finally:
        coord.close()


def test_workbench_project_accepts_managed_worktree_extra_roots(tmp_path: Path) -> None:
    from jaeger_gateway.routes_workspace import workbench_project
    from jaeger_gateway.tool_workspace import ToolWorkspace

    repo = _init_repo(tmp_path / "repo")
    pool_dir = tmp_path / "state" / "worktree-pool"
    pool = WorktreePool(base_dir=pool_dir, min_free_ratio=0.0, min_free_bytes=0)
    lease = pool.acquire(repo, owner_run="sess_wt_bind", name="bind-check")
    tw = ToolWorkspace(repo.resolve())

    # Without extra_roots, a worktree outside tool_workspace.root is rejected.
    with pytest.raises(ValueError, match="configured workspace"):
        workbench_project(tw, lease.path)

    # With the managed worktree pool passed in extra_roots, binding succeeds.
    bound = workbench_project(tw, lease.path, extra_roots=(pool_dir,))
    assert Path(bound).resolve() == Path(lease.path).resolve()

    # Home directory and arbitrary outside paths remain rejected even with extra_roots.
    outside = (tmp_path / "outside").resolve()
    outside.mkdir()
    with pytest.raises(ValueError, match="configured workspace"):
        workbench_project(tw, str(outside), extra_roots=(pool_dir,))
    with pytest.raises(ValueError, match="configured workspace"):
        workbench_project(tw, str(Path.home().resolve()), extra_roots=(pool_dir,))
