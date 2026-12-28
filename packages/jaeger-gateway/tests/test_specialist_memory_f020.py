"""Gateway integration tests for F-020 per-specialist memory tools and owner API."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_agent_profiles import register_agent_profile_routes
from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.runtime_modules.subagent_loop_builder import _register_specialist_memory_tools
from jaeger_gateway.store import GatewayStore
from jaeger_tools import ToolRegistry


def test_subagent_memory_tools_bound_to_own_role(tmp_path: Path):
    rt = SimpleNamespace(state_dir=tmp_path)
    coder_tools = ToolRegistry(workspace=tmp_path)
    ops_tools = ToolRegistry(workspace=tmp_path)

    sm_coder = _register_specialist_memory_tools(rt, coder_tools, "coder", read_only_child=False)
    _register_specialist_memory_tools(rt, ops_tools, "ops", read_only_child=True)

    assert sm_coder is not None
    assert "specialist_memory" in coder_tools._tools
    assert "specialist_memory" in ops_tools._tools
    assert "specialist_memory_record" not in coder_tools._tools
    assert "specialist_memory_recall" not in coder_tools._tools
    # Read-only workers get the same tool, restricted to recall.
    assert ops_tools._tools["specialist_memory"].read_only is True
    assert ops_tools._tools["specialist_memory"].schema["properties"]["mode"]["enum"] == ["recall"]
    assert coder_tools._tools["specialist_memory"].schema["properties"]["mode"]["enum"] == ["recall", "record"]
    denied = ops_tools._tools["specialist_memory"].handler({"mode": "record", "content": "should not be saved"})
    assert denied.ok is False

    rec_res = coder_tools._tools["specialist_memory"].handler(
        {"mode": "record", "content": "Keep SQLite WAL mode enabled", "key": "sqlite_mode", "tags": ["db"]}
    )
    assert rec_res.ok is True

    coder_recall = coder_tools._tools["specialist_memory"].handler({"query": "WAL"})
    assert coder_recall.ok is True
    assert coder_recall.output["count"] == 1
    assert coder_recall.output["notes"][0]["key"] == "sqlite_mode"

    ops_recall = ops_tools._tools["specialist_memory"].handler({"query": "WAL"})
    assert ops_recall.ok is True
    assert ops_recall.output["count"] == 0


@pytest.mark.asyncio
async def test_owner_agent_profile_memory_routes(tmp_path: Path):
    store = GatewayStore(tmp_path / "gateway.sqlite3")

    @web.middleware
    async def fake_owner_auth(request, handler):
        request[ACTOR_KEY] = "owner:local"
        request[SCOPES_KEY] = ("*",)
        return await handler(request)

    app = web.Application(middlewares=[fake_owner_auth])
    register_agent_profile_routes(app, store)

    async with TestClient(TestServer(app)) as client:
        r_post = await client.post(
            "/v1/agent-profiles/coder/memory",
            json={"content": "Use ruff check before commit", "key": "lint_rule", "category": "workflow"},
        )
        assert r_post.status == 201
        created = await r_post.json()
        assert created["ok"] is True
        note_id = created["note"]["note_id"]
        assert created["note"]["source"] == "owner"

        r_get = await client.get("/v1/agent-profiles/coder/memory?q=ruff")
        assert r_get.status == 200
        body = await r_get.json()
        assert len(body["notes"]) == 1
        assert body["notes"][0]["note_id"] == note_id

        r_other = await client.get("/v1/agent-profiles/researcher/memory")
        assert r_other.status == 200
        assert (await r_other.json())["notes"] == []

        r_del = await client.delete(f"/v1/agent-profiles/coder/memory/{note_id}")
        assert r_del.status == 200
        r_after = await client.get("/v1/agent-profiles/coder/memory")
        assert (await r_after.json())["notes"] == []
