"""Unit tests for the read-only GET /v1/system/module-status endpoint."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_contracts import HealthState, MaturityLevel, ModuleStatus
from jaeger_gateway.routes_helpers import ACTOR_KEY
from jaeger_gateway.routes_system_admin import register_system_admin_routes


class _DummyStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path


class _StubStatusPort:
    def __init__(self) -> None:
        self._items = (
            ModuleStatus(
                module="jaeger-status",
                maturity=MaturityLevel.UNIT_TESTED,
                health=HealthState.HEALTHY,
                reasons=("All unit checks green",),
            ),
            ModuleStatus(
                module="jaeger-gateway",
                maturity=MaturityLevel.INTEGRATION_TESTED,
                health=HealthState.DEGRADED,
                degraded_by=("jaeger-mcp",),
                reasons=("Optional MCP provider degraded",),
            ),
        )

    def list_nodes(self) -> tuple[SimpleNamespace, ...]:
        return (
            SimpleNamespace(module="jaeger-status", category="core_plumbing"),
            SimpleNamespace(module="jaeger-gateway", category="core_agent"),
        )

    def status_answer(self, module: str | None = None) -> tuple[ModuleStatus, ...]:
        if module is None:
            return self._items
        for item in self._items:
            if item.module == module:
                return (item,)
        raise KeyError(f"Unknown module {module!r}")


async def _make_client(
    tmp_path: Path, status_port: object | None, *, actor: str = "owner:local"
) -> TestClient:
    @web.middleware
    async def _actor_mw(request: web.Request, handler):
        if actor:
            request[ACTOR_KEY] = actor
        return await handler(request)

    app = web.Application(middlewares=[_actor_mw])
    register_system_admin_routes(
        app,
        store=_DummyStore(tmp_path / "gateway.sqlite3"),
        started_at=0.0,
        status_port=status_port,
    )
    server = TestServer(app)
    client = TestClient(server)
    await client.start_server()
    return client


@pytest.mark.asyncio
async def test_module_status_route_requires_owner_or_diag_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JAEGER_MODULE_STATUS_ENABLED", "1")
    client = await _make_client(tmp_path, _StubStatusPort(), actor="")
    try:
        resp = await client.get("/v1/system/module-status")
        assert resp.status == 403
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_module_status_route_honors_disabled_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("JAEGER_MODULE_STATUS_ENABLED", raising=False)
    client = await _make_client(tmp_path, _StubStatusPort())
    try:
        resp = await client.get("/v1/system/module-status")
        assert resp.status == 200
        data = await resp.json()
        assert data["ok"] is True
        assert data["enabled"] is False
        assert data["flag"] == "JAEGER_MODULE_STATUS_ENABLED"
        assert data["total_modules"] == 0
        assert data["modules"] == []
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_module_status_route_returns_evidence_backed_modules_when_enabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JAEGER_MODULE_STATUS_ENABLED", "1")
    client = await _make_client(tmp_path, _StubStatusPort())
    try:
        resp = await client.get("/v1/system/module-status")
        assert resp.status == 200
        data = await resp.json()
        assert data["ok"] is True
        assert data["enabled"] is True
        assert data["total_modules"] == 2
        assert data["summary"]["healthy"] == 1
        assert data["summary"]["degraded"] == 1
        names = {m["module"]: m for m in data["modules"]}
        assert names["jaeger-status"]["maturity"] == MaturityLevel.UNIT_TESTED.value
        assert names["jaeger-status"]["health"] == HealthState.HEALTHY.value
        assert names["jaeger-status"]["category"] == "core_plumbing"
        assert names["jaeger-gateway"]["degraded_by"] == ["jaeger-mcp"]

        one = await client.get("/v1/system/module-status?module=jaeger-status")
        assert one.status == 200
        one_data = await one.json()
        assert one_data["total_modules"] == 1
        assert one_data["modules"][0]["module"] == "jaeger-status"

        missing = await client.get("/v1/system/module-status?module=no-such-module")
        assert missing.status == 404
    finally:
        await client.close()


class _MixedHealthPort:
    def __init__(self) -> None:
        self._items = (
            ModuleStatus(
                module="mod-disabled",
                maturity=MaturityLevel.UNIT_TESTED,
                health=HealthState.DISABLED,
                reasons=("Turned off",),
            ),
            ModuleStatus(
                module="mod-missing",
                maturity=MaturityLevel.UNIT_TESTED,
                health=HealthState.NOT_INSTALLED,
                reasons=("Not installed",),
            ),
            ModuleStatus(
                module="mod-unknown",
                maturity=MaturityLevel.UNIT_TESTED,
                health=HealthState.UNKNOWN,
                reasons=("No evidence",),
            ),
        )

    def status_answer(self, module: str | None = None) -> tuple[ModuleStatus, ...]:
        if module is None:
            return self._items
        for item in self._items:
            if item.module == module:
                return (item,)
        raise KeyError(f"Unknown module {module!r}")


@pytest.mark.asyncio
async def test_module_status_summary_counts_disabled_and_not_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("JAEGER_MODULE_STATUS_ENABLED", "1")
    client = await _make_client(tmp_path, _MixedHealthPort())
    try:
        resp = await client.get("/v1/system/module-status")
        assert resp.status == 200
        data = await resp.json()
        assert data["summary"]["disabled"] == 1
        assert data["summary"]["not_installed"] == 1
        assert data["summary"]["unknown"] == 1
        assert data["summary"]["healthy"] == 0
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_module_status_disabled_flag_includes_disabled_and_not_installed_counters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("JAEGER_MODULE_STATUS_ENABLED", raising=False)
    client = await _make_client(tmp_path, _StubStatusPort())
    try:
        resp = await client.get("/v1/system/module-status")
        data = await resp.json()
        assert data["summary"]["disabled"] == 0
        assert data["summary"]["not_installed"] == 0
        assert data["summary"]["unknown"] == 0
    finally:
        await client.close()
