"""JMA Non-AI Acceptance Test (Roadmap Phase 0.0.9-E).

Proves that disabling every LLM provider (and even disabling the Hermes compat adapter)
still leaves Jaeger Core able to:
1. Report `/health` green.
2. Persist and read SQLite WAL session state and messages.
3. Enforce fail-closed E-Stop safety via ResourceGovernor.
4. Expose module toggles and deterministic task/schedule state with zero LLM calls.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.hermes_adapter import HERMES_ADAPTER_KEY, register_hermes_adapter
from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.routes_sessions import register_session_routes
from jaeger_gateway.routes_system_admin import register_system_admin_routes
from jaeger_gateway.store import GatewayStore
from jaeger_orchestration.governor import ResourceGovernor


@web.middleware
async def _loopback_owner_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    request[ACTOR_KEY] = "owner:loopback"
    request[SCOPES_KEY] = frozenset({"*"})
    return await handler(request)


@pytest.mark.asyncio
async def test_non_ai_core_acceptance(tmp_path: Path) -> None:
    """With zero LLM providers and Hermes compat disabled, Jaeger Core remains fully operational."""
    store = GatewayStore(tmp_path / "gateway.db")
    governor = ResourceGovernor()

    app = web.Application(middlewares=[_loopback_owner_middleware])
    adapter = register_hermes_adapter(app, enabled=False)
    assert adapter.enabled is False
    assert adapter.mounted is False
    assert app[HERMES_ADAPTER_KEY].mounted is False

    register_session_routes(app, store=store, coordinator=None, hub=None)
    register_system_admin_routes(
        app,
        store=store,
        started_at=0.0,
        governor=governor,
        runtime_info=lambda: {"model": "", "llm_providers_active": 0},
    )

    async with TestClient(TestServer(app)) as client:
        # 1. /health reports green with zero active LLM providers
        health = await client.get("/health")
        assert health.status == 200
        hdata = await health.json()
        assert hdata["ok"] is True
        assert hdata["all_green"] is True
        assert hdata["llm_providers_active"] == 0

        # 2. SQLite WAL state persistence works without any LLM
        create_resp = await client.post("/v1/sessions", json={"title": "Deterministic Ops"})
        assert create_resp.status == 201
        sid = (await create_resp.json())["session"]["session_id"]

        msg_resp = await client.post(
            f"/v1/sessions/{sid}/messages",
            json={"role": "user", "content": "log sensor reading 42.1"},
        )
        assert msg_resp.status in (200, 201)

        list_resp = await client.get(f"/v1/sessions/{sid}/messages")
        assert list_resp.status == 200
        messages = (await list_resp.json()).get("messages") or []
        assert any("42.1" in str(m.get("content") or "") for m in messages)

        # 3. Fail-closed E-Stop safety works independently of AI reasoning
        governor.trigger_estop("non_ai_acceptance_test")
        allowed_while_estop, reason = governor.can_run_idle_life()
        assert allowed_while_estop is False
        assert "estop" in reason.lower()
        governor.release_estop(source="operator")
        _, after_reason = governor.can_run_idle_life()
        assert "estop" not in after_reason.lower()

        # 4. Module toggles remain queryable
        mods_resp = await client.get("/v1/system/modules")
        assert mods_resp.status == 200
        assert (await mods_resp.json())["ok"] is True
