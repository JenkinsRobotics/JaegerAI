from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_cognition import BUILTIN_SPECIALIST_AGENTS
from jaeger_gateway.native_identity import defaults, for_turn
from jaeger_gateway.routes_agent_profiles import register_agent_profile_routes
from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.runtime_modules.character_catalog_service import (
    resolve_run_character_and_agent,
)
from jaeger_gateway.store import GatewayStore


def test_identity_is_opt_in():
    for agent in BUILTIN_SPECIALIST_AGENTS:
        assert defaults(agent)["callsign"] == agent.name
        assert not defaults(agent)["backstory"]
        assert for_turn(None, agent.agent_id) == agent
    assert for_turn(None, "codex") is None


@pytest.mark.asyncio
async def test_identity(tmp_path):
    store = GatewayStore(tmp_path / "test.db")

    @web.middleware
    async def auth(request, handler):
        if request.headers.get("Owner"):
            request[ACTOR_KEY] = "owner:loopback"
            request[SCOPES_KEY] = frozenset({"*"})
        return await handler(request)

    app = web.Application(middlewares=[auth])
    register_agent_profile_routes(app, store)
    root = "/v1/agent-profiles"
    headers = {"Owner": "1"}
    async with TestClient(TestServer(app)) as c:
        path = root + "/systems_principal/identity"
        assert (await c.get(path)).status == 403
        assert (await c.post(path, json={"identity": {}})).status == 403
        assert (await c.get(root + "/codex/identity", headers=headers)).status == 404
        assert (
            await c.post(
                path, json={"identity": {"tool_scope": "all"}}, headers=headers
            )
        ).status == 400
        r = await c.post(
            path, json={"identity": {"callsign": "TestRivet"}}, headers=headers
        )
        assert r.status == 200
        assert "TestRivet" in for_turn(store, "systems_principal").discipline
        assert "TestRivet" not in for_turn(store, "creative_producer").discipline
        r = await c.post(
            root,
            json={"name": "June", "identity": {"personality": "Soft-spoken"}},
            headers=headers,
        )
        assert r.status == 201
        key = (await r.json())["agent"]["agent_id"]
        rt = SimpleNamespace(store=GatewayStore(tmp_path / "test.db"))
        rt.identity = SimpleNamespace(get=lambda: None)
        _, agent = resolve_run_character_and_agent(
            rt, character_id="default", agent_id=key
        )
        assert agent.name == "June" and "Soft-spoken" in agent.discipline
        assert (
            await c.get(root + "/" + key + "/identity", headers=headers)
        ).status == 200
