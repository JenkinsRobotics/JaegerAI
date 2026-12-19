"""Tests for G8 Gateway MCP catalog search, install, per-connector instructions, and multi-account routes."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_mcp import LiveMCPManager

from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.routes_mcp_and_bots import register_mcp_and_bot_routes
from jaeger_gateway.runtime_modules.mcp_registry_service import (
    delete_mcp_server,
    mcp_manage_tool,
    patch_mcp_server,
    upsert_mcp_server,
)


class _DummyOAuthStore:
    def list_public(self) -> dict[str, dict]:
        return {}

    def delete(self, _name: str) -> None:
        return None


def _make_runtime(tmp_path: Path):
    return SimpleNamespace(
        _mcp_config_path=tmp_path / "mcp_servers.json",
        mcp=LiveMCPManager(),
        mcp_oauth=SimpleNamespace(store=_DummyOAuthStore()),
        tools=None,
        _session_tool_registries={},
        _session_tool_registries_lock=threading.Lock(),
        _session_pty_managers={},
    )


def _build_app(rt, *, owner: bool = True) -> web.Application:
    @web.middleware
    async def _auth_mw(request: web.Request, handler):
        if owner:
            request[ACTOR_KEY] = "owner:loopback"
            request[SCOPES_KEY] = frozenset({"*"})
        return await handler(request)

    app = web.Application(middlewares=[_auth_mw])
    register_mcp_and_bot_routes(
        app,
        is_owner_actor=lambda _req: owner,
        mcp_provider=rt.mcp.list_servers_health,
        mcp_upsert=lambda spec, **kw: upsert_mcp_server(rt, spec, **kw),
        mcp_patch=lambda name, spec, **kw: patch_mcp_server(rt, name, spec, **kw),
        mcp_delete=lambda name: delete_mcp_server(rt, name),
    )
    return app


def test_mcp_catalog_search_install_multi_account_and_patch(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    app = _build_app(rt, owner=True)

    async def _run():
        async with TestClient(TestServer(app)) as client:
            # Catalog search via /v1/mcp/catalog and /v1/mcp/presets
            resp = await client.get("/v1/mcp/catalog?q=playwright&category=qa_browser")
            assert resp.status == 200
            data = await resp.json()
            assert data["ok"] is True
            assert [p["preset_id"] for p in data["presets"]] == ["playwright"]
            assert data["query"] == "playwright"
            assert data["category"] == "qa_browser"

            # Install two accounts of the same preset with distinct instructions
            r1 = await client.post(
                "/v1/mcp/catalog/install",
                json={
                    "preset_id": "aether_studio",
                    "account_label": "Work",
                    "instructions": "Use Jenkins Robotics templates.",
                    "url": "http://127.0.0.1:8780/mcp",
                    "connect": False,
                },
            )
            assert r1.status == 201
            r2 = await client.post(
                "/v1/mcp/catalog/install",
                json={
                    "preset_id": "aether_studio",
                    "account_label": "Personal",
                    "instructions": "Hobby prototypes only.",
                    "url": "http://127.0.0.1:8781/mcp",
                    "connect": False,
                },
            )
            assert r2.status == 201
            body2 = await r2.json()
            by_name = {s["name"]: s for s in body2["servers"]}
            assert set(by_name) == {"aether_studio__work", "aether_studio__personal"}
            assert by_name["aether_studio__work"]["account_label"] == "Work"
            assert by_name["aether_studio__work"]["instructions"] == "Use Jenkins Robotics templates."
            assert by_name["aether_studio__personal"]["instructions"] == "Hobby prototypes only."

            # Patch per-connector instructions and account_label
            rp = await client.patch(
                "/v1/mcp/servers/aether_studio__work",
                json={"instructions": "Always verify tolerances before export.", "account_label": "Work CAD"},
            )
            assert rp.status == 200
            patched = {s["name"]: s for s in (await rp.json())["servers"]}
            assert patched["aether_studio__work"]["instructions"] == "Always verify tolerances before export."
            assert patched["aether_studio__work"]["account_label"] == "Work CAD"

            # Unknown server -> 404
            r404 = await client.patch("/v1/mcp/servers/does_not_exist", json={"instructions": "x"})
            assert r404.status == 404

            # Missing / unknown preset -> 400
            r400 = await client.post("/v1/mcp/catalog/install", json={"preset_id": "no_such_preset"})
            assert r400.status == 400
            r_missing = await client.post("/v1/mcp/catalog/install", json={})
            assert r_missing.status == 400

    asyncio.run(_run())

    # Tool wrapper supports presets search, patch, and instructions listing
    res_search = mcp_manage_tool(rt, {"action": "presets", "q": "wcag"})
    assert [p["preset_id"] for p in res_search["presets"]] == ["ui_ux_suite"]
    res_instr = mcp_manage_tool(rt, {"action": "instructions"})
    assert len(res_instr["instructions"]) == 2


def test_mcp_catalog_install_and_patch_require_owner(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    app = _build_app(rt, owner=False)

    async def _run():
        async with TestClient(TestServer(app)) as client:
            r_install = await client.post("/v1/mcp/catalog/install", json={"preset_id": "playwright"})
            assert r_install.status == 403
            r_patch = await client.patch("/v1/mcp/servers/playwright", json={"instructions": "no"})
            assert r_patch.status == 403

    asyncio.run(_run())
