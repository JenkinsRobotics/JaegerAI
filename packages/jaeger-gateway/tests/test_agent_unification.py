"""Regression tests for unified agent registry, session creation, and turn parity."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request

from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.client_controls import offline_model
from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
from jaeger_gateway.navigation_agents import read_agents
from jaeger_gateway.routes_agent_profiles import register_agent_profile_routes
from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.routes_nexus_v1 import register_nexus_v1_routes
from jaeger_gateway.runtime_modules.bot_dm_service import get_bot_messages, resolve_specialist_bot
from jaeger_gateway.runtime_modules.character_catalog_service import list_specialist_agents
from jaeger_gateway.runtime_modules.subagent_delegator import worker_specialist
from jaeger_models import OllamaModel, ReplayModel, StickyFallbackModel
from jaeger_models.llama_server import WarmLlamaServer, WarmLlamaServerModel


async def _call_app(app: web.Application, method: str, url: str, body: dict | None = None) -> tuple[int, dict]:
    raw = json.dumps(body).encode("utf-8") if body is not None else b""
    chunks = [raw, b""] if raw else [b""]

    async def _readany() -> bytes:
        return chunks.pop(0) if chunks else b""

    payload = Mock(readexactly=AsyncMock(return_value=raw), readany=AsyncMock(side_effect=_readany))
    payload.at_eof.return_value = not raw
    headers = {"Content-Type": "application/json", "Content-Length": str(len(raw))} if body is not None else {}
    req = make_mocked_request(method, url, headers=headers, payload=payload, app=app)
    req[ACTOR_KEY] = "owner:loopback"
    req[SCOPES_KEY] = frozenset({"*"})
    resp = await app._handle(req)
    return resp.status, json.loads(resp.body)


@pytest.mark.asyncio
async def test_get_agents_deduplicates_nexus_profiles_and_navigation_includes_them(tmp_path, monkeypatch):
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    ws = tmp_path / "ws"
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        app = web.Application()
        async def _agents_handler(_req):
            return web.json_response(list_specialist_agents(rt))

        app.router.add_get("/v1/agents", _agents_handler)
        register_agent_profile_routes(app, rt.store)
        app.freeze()

        status, created = await _call_app(app, "POST", "/v1/agent-profiles", {"name": "Nova"})
        assert status == 201
        pid = created["agent"]["agent_id"]

        status, listed = await _call_app(app, "GET", "/v1/agents")
        assert status == 200
        matches = [a for a in listed["agents"] if a.get("agent_id") == pid]
        assert len(matches) == 1

        nav = read_agents(rt.store, {}, runtime=rt)
        assert any(a["id"] == pid for a in nav["agents"])

        # Profile resolves through bot DM & subagent delegation without 'Unknown bot'
        assert resolve_specialist_bot(rt, pid) is not None
        dm = get_bot_messages(rt, pid)
        assert dm["ok"] is True and dm["bot"]["bot_id"] == pid
        assert worker_specialist(rt, pid) is not None
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_with_agent_jaeger_and_alias_sessions_execute_cleanly(tmp_path, monkeypatch):
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    ws = tmp_path / "ws"
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        app = web.Application()
        register_nexus_v1_routes(app, store=rt.store, state_dir=tmp_path / "state")
        app.freeze()

        # 1. Non-home session with primary agent ("jaeger") must execute cleanly
        st, created_jaeger = await _call_app(app, "POST", "/v1/sessions/with-agent", {"agent_id": "jaeger"})
        assert st == 201
        assert created_jaeger["session"]["agent_id"] == "jaeger"
        sid_jaeger = created_jaeger["session"]["session_id"]

        rt.model = ReplayModel([{"content": "Primary reply OK."}])
        gen = rt.hub.open_generation(sid_jaeger, request_id="req-jaeger")
        tok = ACTIVE_RUN_CONTEXT.set({})
        try:
            ans = rt._execute_turn(sid_jaeger, "Hello Jaeger", gen, rt.hub)
        finally:
            ACTIVE_RUN_CONTEXT.reset(tok)
        assert ans.get("error") is None
        assert ans["content"] == "Primary reply OK."

        # 2. Alias ("rivet") canonicalizes to systems_principal and echoes requested_agent_id
        st, created_alias = await _call_app(app, "POST", "/v1/sessions/with-agent", {"agent_id": "rivet"})
        assert st == 201
        assert created_alias["session"]["agent_id"] == "systems_principal"
        assert created_alias["session"]["requested_agent_id"] == "rivet"
        sid_alias = created_alias["session"]["session_id"]

        rt.model = ReplayModel([{"content": "Systems principal OK."}])
        gen2 = rt.hub.open_generation(sid_alias, request_id="req-rivet")
        tok2 = ACTIVE_RUN_CONTEXT.set({"agent_id": "rivet"})
        try:
            ans2 = rt._execute_turn(sid_alias, "Status check", gen2, rt.hub)
        finally:
            ACTIVE_RUN_CONTEXT.reset(tok2)
        assert ans2.get("error") is None
        assert ans2["content"] == "Systems principal OK."
    finally:
        rt.close()


def test_readonly_specialist_enforces_read_only_tools_in_turn_runner(tmp_path, monkeypatch):
    monkeypatch.setenv("JAEGER_DISABLE_INTEGRATIONS", "1")
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    ws = tmp_path / "ws"
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        sid = rt.store.create_session(
            title="Audit",
            workspace=str(ws),
            metadata={"kind": "agent_chat", "agent_id": "reliability_auditor"},
        )["session_id"]
        model = ReplayModel([
            {"tool_calls": [{"id": "w1", "name": "write_file", "arguments": {"path": "x.txt", "content": "nope"}}]},
            {"content": "Blocked write."},
        ])
        rt.model = model
        gen = rt.hub.open_generation(sid, request_id="req-ro")
        tok = ACTIVE_RUN_CONTEXT.set({})
        try:
            ans = rt._execute_turn(sid, "Write a file", gen, rt.hub)
        finally:
            ACTIVE_RUN_CONTEXT.reset(tok)
        assert not (ws / "x.txt").exists()
        assert not any(c.get("ok") for c in ans.get("tool_calls") or [] if c.get("tool") == "write_file")
    finally:
        rt.close()


def test_offline_model_recognizes_warm_llama_and_local_sticky_fallback():
    warm = WarmLlamaServerModel(base_url="http://127.0.0.1:8091/v1", model_id="gguf:tiny")
    assert offline_model(warm) is True
    remote_warm = WarmLlamaServerModel(base_url="https://api.example.com/v1", model_id="gguf:tiny")
    assert offline_model(remote_warm) is False

    local_chain = StickyFallbackModel(
        primary=OllamaModel(model="qwen3:8b", base_url="http://127.0.0.1:11434"),
        fallbacks=[warm],
    )
    assert offline_model(local_chain) is True

    from jaeger_models import OpenAICompatModel

    mixed_chain = StickyFallbackModel(
        primary=OllamaModel(model="qwen3:8b", base_url="http://127.0.0.1:11434"),
        fallbacks=[OpenAICompatModel(model="gpt-6", base_url="https://api.openai.com/v1", api_key="test")],
    )
    assert offline_model(mixed_chain) is False
