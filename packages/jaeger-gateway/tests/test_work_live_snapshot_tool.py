"""work_live_snapshot returns the same snapshot JSON as GET /v1/work/live."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.runtime_modules.live_work_wiring import install_live_work
from jaeger_gateway.tools.tools_work_live import register_work_live_tools
from jaeger_loop.toolsets import DomainToolset  # noqa: F401


def test_tool_registered_in_memory_goals_schedule() -> None:
    from jaeger_loop import toolsets
    found = None
    for item in toolsets.DOMAIN_TOOLSETS if hasattr(toolsets, "DOMAIN_TOOLSETS") else ():
        if getattr(item, "name", "") == "memory_goals_schedule":
            found = item
    if found is None:
        import jaeger_loop.toolsets as mod
        for value in vars(mod).values():
            if isinstance(value, (list, tuple)):
                for item in value:
                    if getattr(item, "name", "") == "memory_goals_schedule":
                        found = item
    assert found is not None
    assert "work_live_snapshot" in found.exact_tools


@pytest.mark.asyncio
async def test_work_live_snapshot_tool_matches_route(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    bus = GlobalEventBus()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *a, **k: {"content": "ok"})
    rt = SimpleNamespace(
        store=store, hub=hub, global_bus=bus, coordinator=coordinator,
        state_dir=tmp_path, module_status=None, task_board=None, subagents=None,
        portable_core=False, tools=None,
    )
    registered: dict[str, object] = {}

    def reg(name, description, schema, fn, **kwargs):
        registered[name] = fn

    try:
        install_live_work(rt)
        register_work_live_tools(rt, reg)
        assert "work_live_snapshot" in registered
        app = create_gateway_app(
            store=store, coordinator=coordinator, hub=hub, global_bus=bus,
            auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
        )
        async with TestClient(TestServer(app)) as client:
            resp = await client.get("/v1/work/live")
            body = await resp.json()
        tool_snap = registered["work_live_snapshot"]({})
        assert tool_snap["schema"] == body["snapshot"]["schema"]
        assert tool_snap["health"] == body["snapshot"]["health"]
        assert tool_snap["runs"] == body["snapshot"]["runs"]
        assert tool_snap["plans"] == body["snapshot"]["plans"]
        assert tool_snap["receipts"] == body["snapshot"]["receipts"]
    finally:
        coordinator.close()
