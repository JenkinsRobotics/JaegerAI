"""Prove the Gateway remains responsive if an extension readiness probe hangs."""

from __future__ import annotations

import asyncio
from pathlib import Path
import subprocess
import sys
import threading

from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app


@pytest.mark.asyncio
async def test_hung_board_probe_does_not_stall_canonical_requests(tmp_path):
    started = threading.Event()
    release = threading.Event()
    calls = 0

    class SlowBoard:
        def summary(self):
            nonlocal calls
            calls += 1
            started.set()
            release.wait(10)
            return {}

    store = GatewayStore(tmp_path / "gateway.sqlite")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {"ok": True, "content": "done"})
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub, kanban_board=SlowBoard())
    try:
        async with TestClient(TestServer(app)) as client:
            toggle = asyncio.ensure_future(client.put("/v1/extensions/kanban", json={"enabled": True}))
            try:
                assert await asyncio.to_thread(started.wait, 1)
                concurrent = asyncio.create_task(client.put("/v1/extensions/kanban", json={"enabled": True}))
                async with client.ws_connect("/v1/rpc/ws", timeout=1) as ws:
                    ready = await ws.receive_json(timeout=1)
                    assert ready["params"]["event"] == "gateway.ready"
                    await ws.send_json({"jsonrpc": "2.0", "id": "list", "method": "session.list"})
                    response = await ws.receive_json(timeout=1)
                    assert response["id"] == "list" and "result" in response
                assert (await asyncio.wait_for(toggle, 3)).status == 503
                assert (await asyncio.wait_for(concurrent, 3)).status == 503
                assert (await client.put("/v1/extensions/kanban", json={"enabled": True})).status == 503
                assert calls == 1
                assert (await client.get("/v1/board")).status == 409
            finally:
                release.set()
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_later_disable_wins_over_inflight_enable_and_board_stays_lazy(tmp_path):
    started = threading.Event()
    release = threading.Event()

    class Board:
        def __init__(self):
            started.set()
            release.wait(5)

        def summary(self):
            return {}

    store = GatewayStore(tmp_path / "gateway.sqlite")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {"ok": True})
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub, kanban_board_provider=Board)
    try:
        async with TestClient(TestServer(app)) as client:
            assert (await client.get("/v1/board")).status == 409
            response = await client.get("/v1/extensions/kanban/health")
            assert (await response.json())["extension"]["healthy"] is None
            assert not started.is_set()
            enable = asyncio.create_task(client.put("/v1/extensions/kanban", json={"enabled": True}))
            try:
                assert await asyncio.to_thread(started.wait, 1)
                assert (await client.put("/v1/extensions/kanban", json={"enabled": False})).status == 200
            finally:
                release.set()
            assert (await asyncio.wait_for(enable, 2)).status == 409
            assert (await client.get("/v1/board")).status == 409
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_gateway_serves_core_without_business_or_minecraft(tmp_path, monkeypatch):
    from jaeger_gateway.runtime import ModularGatewayRuntime

    monkeypatch.setitem(sys.modules, "jaeger_business", None)
    monkeypatch.setitem(sys.modules, "jaeger_embodiment_minecraft", None)
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        async with TestClient(TestServer(rt.build_app())) as client:
            assert "business" not in vars(rt)
            tool_names = {tool["name"] for tool in rt.tools.list_tools()}
            assert "business_team" not in tool_names
            assert "minecraft_status" not in tool_names
            assert rt.minecraft is None
            assert (await client.get("/health")).status == 200
            response = await client.get("/v1/business/team")
            assert await response.json() == {"ok": True, "team": [], "budgets": {}}
            response = await client.post("/v1/business/projects", json={"name": "Optional project"})
            assert response.status == 501
            async with client.ws_connect("/v1/rpc/ws") as ws:
                assert (await ws.receive_json(timeout=1))["params"]["event"] == "gateway.ready"
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_gateway_reports_its_loaded_source_with_a_separate_git_workspace(tmp_path):
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_gateway.runtime_modules.runtime_config_helpers import runtime_source_root

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=workspace, check=True)
    subprocess.run([
        "git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
        "commit", "-q", "--allow-empty", "-m", "Independent workspace",
    ], cwd=workspace, check=True)
    (workspace / "jaeger.toml").write_text('[app]\nversion = "workspace-version"\n', encoding="utf-8")
    source_root = runtime_source_root()
    assert isinstance(source_root, Path)
    source_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source_root, text=True).strip()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=workspace)
    try:
        async with TestClient(TestServer(rt.build_app())) as client:
            health = await (await client.get("/health")).json()
            assert health["git_commit"] == source_commit
            assert health["version"] != "workspace-version"
            assert Path(health["workspace"]) == workspace.resolve()
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_gateway_health_reports_version_and_commit_from_installed_wheel_metadata(tmp_path, monkeypatch):
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_gateway.runtime_modules import runtime_bootstrap, runtime_config_helpers

    archive = tmp_path / "archive"
    info_file = archive / "jaeger_ai" / "_build_info.py"
    info_file.parent.mkdir(parents=True)
    commit = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
    info_file.write_text(f'BUILD_COMMIT = "{commit}"\n', encoding="utf-8")

    class FakeDist:
        def locate_file(self, rel: str) -> Path:
            return archive / rel

    # 1. Source archive without .git resolves embedded build commit directly.
    assert runtime_config_helpers.probe_git_commit(archive) == commit

    # 2. Installed wheel (runtime_source_root() is None) resolves both version and commit.
    monkeypatch.delenv("JAEGER_GIT_COMMIT", raising=False)
    monkeypatch.delenv("JAEGER_APP_VERSION", raising=False)
    monkeypatch.setattr(runtime_bootstrap, "runtime_source_root", lambda: None)
    monkeypatch.setattr(runtime_config_helpers, "version", lambda name: "0.0.8" if name == "jaeger-ai" else "")
    monkeypatch.setattr(runtime_config_helpers, "distribution", lambda name: FakeDist())
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        async with TestClient(TestServer(rt.build_app())) as client:
            health = await (await client.get("/health")).json()
            assert health["version"] == "0.0.8"
            assert health["git_commit"] == commit
    finally:
        rt.close()
