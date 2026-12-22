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
    list_mcp_server_tools,
    mcp_manage_tool,
    mcp_oauth_clear,
    mcp_oauth_complete,
    patch_mcp_server,
    patch_mcp_tool_policy,
    upsert_mcp_server,
)


class _DummyOAuthStore:
    def __init__(self) -> None:
        self.tokens: dict[str, dict] = {}

    def list_public(self) -> dict[str, dict]:
        return dict(self.tokens)

    def delete(self, name: str) -> bool:
        return self.tokens.pop(name, None) is not None

    def known_secrets(self) -> set[str]:
        return {"secret-oauth-token-xyz"}


def _make_runtime(tmp_path: Path):
    return SimpleNamespace(
        _mcp_config_path=tmp_path / "mcp_servers.json",
        mcp=LiveMCPManager(),
        mcp_oauth=SimpleNamespace(
            store=_DummyOAuthStore(),
            list_flows=lambda: [],
            complete_callback_url=lambda *, flow_id="", callback_url="": (
                {"ok": True, "message": "Authorized", "flow": {"flow_id": flow_id or "f1", "status": "completed"}}
                if "code=good" in callback_url
                else {"ok": False, "error": "Invalid callback URL", "flow": None}
            ),
        ),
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
        mcp_oauth_complete=lambda body: mcp_oauth_complete(rt, body),
        mcp_oauth_clear=lambda name: mcp_oauth_clear(rt, name),
        mcp_server_tools=lambda name: list_mcp_server_tools(rt, name),
        mcp_tool_policy_patch=lambda name, body, **kw: patch_mcp_tool_policy(rt, name, body, **kw),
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


def test_p22_mcp_auth_state_oauth_complete_clear_and_tool_policy_routes(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    rt.mcp._oauth = rt.mcp_oauth
    app = _build_app(rt, owner=True)

    async def _run():
        async with TestClient(TestServer(app)) as client:
            # Install a server with an Authorization header
            r_up = await client.post(
                "/v1/mcp/servers",
                json={
                    "name": "notion",
                    "transport": "streamable_http",
                    "url": "https://mcp.notion.com/mcp",
                    "headers": {"Authorization": "Bearer secret-oauth-token-xyz"},
                    "connect": False,
                },
            )
            assert r_up.status == 201

            # Simulate a 401 error containing a secret to verify auth_state == needs_auth & redaction
            rt.mcp._health["notion"].error = "HTTP 401 Unauthorized for secret-oauth-token-xyz"
            r_list = await client.get("/v1/mcp/servers")
            assert r_list.status == 200
            srv = (await r_list.json())["servers"][0]
            assert srv["auth_state"] == "needs_auth"
            assert "secret-oauth-token-xyz" not in srv["error"]

            # Simulate discovered tools on notion
            rt.mcp._discovered_tools = [
                {"server": "notion", "original_name": "search_pages", "name": "mcp__notion__search_pages", "description": "Search"},
                {"server": "notion", "original_name": "delete_page", "name": "mcp__notion__delete_page", "description": "Delete"},
            ]
            r_tools = await client.get("/v1/mcp/servers/notion/tools")
            assert r_tools.status == 200
            tools_body = await r_tools.json()
            assert {t["name"]: t["permission"] for t in tools_body["tools"]} == {
                "search_pages": "ask",
                "delete_page": "ask",
            }

            # Patch per-tool policy: allow search_pages, block delete_page
            r_pol = await client.patch(
                "/v1/mcp/servers/notion/policy",
                json={"permissions": {"search_pages": "allow", "delete_page": "block"}, "gated": True},
            )
            assert r_pol.status == 200
            pol_body = await r_pol.json()
            assert pol_body["policy"]["read_only"] == ["search_pages"]
            assert pol_body["policy"]["exclude"] == ["delete_page"]
            assert pol_body["policy"]["gated"] is True
            assert {t["name"]: t["permission"] for t in pol_body["tools"]} == {
                "search_pages": "allow",
                "delete_page": "block",
            }
            # Blocked tool is excluded from filter_tools
            cfg = rt.mcp._configs["notion"]
            assert cfg.tool_policy.filter_tools(["search_pages", "delete_page"]) == ["search_pages"]

            # Callback-paste fallback route
            r_cb_bad = await client.post("/v1/mcp/oauth/complete", json={"callback_url": "http://127.0.0.1/cb?error=denied"})
            assert r_cb_bad.status == 400
            r_cb_ok = await client.post("/v1/mcp/oauth/complete", json={"flow_id": "f1", "callback_url": "http://127.0.0.1/cb?code=good&state=s"})
            assert r_cb_ok.status == 200
            assert (await r_cb_ok.json())["ok"] is True

            # Clear OAuth clears stored token and strips Authorization header
            rt.mcp_oauth.store.tokens["notion"] = {"server_name": "notion"}
            r_clr = await client.delete("/v1/mcp/oauth/notion")
            assert r_clr.status == 200
            clr_body = await r_clr.json()
            assert clr_body["cleared"] is True
            assert "Authorization" not in rt.mcp._configs["notion"].headers

            # Unknown server -> 404 on tools & policy
            assert (await client.get("/v1/mcp/servers/missing/tools")).status == 404
            assert (await client.patch("/v1/mcp/servers/missing/policy", json={"gated": True})).status == 404

    asyncio.run(_run())


def test_p22_mcp_oauth_and_policy_routes_require_owner(tmp_path: Path):
    rt = _make_runtime(tmp_path)
    app = _build_app(rt, owner=False)

    async def _run():
        async with TestClient(TestServer(app)) as client:
            assert (await client.post("/v1/mcp/oauth/complete", json={"callback_url": "http://127.0.0.1/cb?code=good"})).status == 403
            assert (await client.delete("/v1/mcp/oauth/notion")).status == 403
            assert (await client.get("/v1/mcp/servers/notion/tools")).status == 403
            assert (await client.patch("/v1/mcp/servers/notion/policy", json={"gated": True})).status == 403

    asyncio.run(_run())
