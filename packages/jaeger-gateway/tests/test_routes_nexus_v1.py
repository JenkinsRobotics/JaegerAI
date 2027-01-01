"""Tests for Nexus WebUI v1 REST routes (models selection/options, groups, pins, cwd, approval mode)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.routes_nexus_v1 import register_nexus_v1_routes
from jaeger_gateway.routes_system_admin import register_system_admin_routes
from jaeger_gateway.runtime_modules.session_lifecycle import (
    archive_session,
    unarchive_session,
)
from jaeger_gateway.store import GatewayStore


@web.middleware
async def _owner_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    request[ACTOR_KEY] = "owner:loopback"
    request[SCOPES_KEY] = frozenset({"*"})
    return await handler(request)


@pytest.mark.asyncio
async def test_nexus_v1_routes_roundtrip(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    selected: list[str] = []
    routing_state: dict[str, Any] = {"active": "codex:gpt-6-sol", "routing": {"primary": "codex:gpt-6-sol", "reasoning_effort": "medium"}}

    def _select(model_id: str) -> dict[str, Any]:
        selected.append(model_id)
        routing_state["active"] = model_id
        routing_state["routing"]["primary"] = model_id
        return {"active": model_id}

    def _update_routing(patch: dict[str, Any]) -> dict[str, Any]:
        routing_state["routing"].update(patch)
        return routing_state

    app = web.Application(middlewares=[_owner_middleware])
    register_nexus_v1_routes(
        app,
        store=store,
        model_selector=_select,
        routing_provider=lambda: routing_state,
        routing_updater=_update_routing,
        state_dir=tmp_path,
    )
    register_system_admin_routes(app, store=store, started_at=0.0)

    async with TestClient(TestServer(app)) as client:
        # 1. Create group + list groups
        resp = await client.post("/v1/sessions/groups", json={"title": "Design Team", "agent_ids": ["jaeger", "coder"]})
        assert resp.status == 201
        created = await resp.json()
        assert created["ok"] is True
        sid = created["session"]["session_id"]

        resp = await client.get("/v1/sessions/groups")
        assert resp.status == 200
        groups_body = await resp.json()
        assert any(g["title"] == "Design Team" for g in groups_body["groups"])

        room = next(g for g in groups_body["groups"] if g["session_id"] == sid)
        archive_session(store, sid)
        hidden = await (await client.get("/v1/sessions/groups")).json()
        assert all(g["session_id"] != sid for g in hidden["groups"])
        unarchive_session(store, sid)
        restored = await (await client.get("/v1/sessions/groups")).json()
        assert [g for g in restored["groups"] if g["session_id"] == sid] == [room]

        # 2. Pin session
        resp = await client.put(f"/v1/sessions/{sid}/pin", json={"pinned": True})
        assert resp.status == 200
        assert (await resp.json())["pinned"] is True

        # 3. Create chat with agent (fresh chat vs persistent home session)
        resp = await client.post("/v1/sessions/with-agent", json={"agent_id": "coder"})
        assert resp.status == 201
        assert (await resp.json())["session"]["agent_id"] == "coder"

        p_jaeger_1 = await client.post("/v1/sessions/with-agent", json={"agent_id": "jaeger", "persistent": True})
        assert p_jaeger_1.status == 200
        pj1 = (await p_jaeger_1.json())["session"]
        assert pj1["session_id"] == store.dispatch_id
        assert pj1["is_dispatcher"] is True and pj1["is_home"] is True

        p_spec_1 = await client.post("/v1/sessions/with-agent", json={"agent_id": "systems_principal", "persistent": True})
        assert p_spec_1.status == 200
        ps1 = (await p_spec_1.json())["session"]
        assert ps1["session_id"] == "sess_phone_home_systems_principal"
        assert ps1["is_home"] is True

        p_spec_2 = await client.post("/v1/sessions/with-agent", json={"agent_id": "systems_principal", "persistent": True})
        assert p_spec_2.status == 200
        assert (await p_spec_2.json())["session"]["session_id"] == ps1["session_id"]
        assert ps1["session_id"] not in store.auto_archive_sessions(now=9_000_000_000)

        # 4. Composer model selection (session-scoped preserves global primary; global updates primary)
        resp = await client.put(
            "/v1/models/selection",
            json={"session_id": sid, "provider": "grok", "model": "grok:grok-4.20"},
        )
        assert resp.status == 200
        body = await resp.json()
        assert body["session_model"] == "grok:grok-4.20"
        assert body["active"] == "grok:grok-4.20"
        assert body["routing"]["primary"] == "codex:gpt-6-sol"

        resp_global = await client.put(
            "/v1/models/selection",
            json={"session_id": None, "provider": "grok", "model": "grok:grok-4.20"},
        )
        assert resp_global.status == 200
        gbody = await resp_global.json()
        assert gbody["routing"]["primary"] == "grok:grok-4.20"
        assert selected[-1] == "grok:grok-4.20"

        resp = await client.put(
            "/v1/models/options",
            json={"provider": "grok", "model": "grok:grok-4.20", "patch": {"effort": "high", "fast": True}},
        )
        assert resp.status == 200
        opt_body = await resp.json()
        assert opt_body["options"]["effort"] == "high"
        assert opt_body["options"]["fast"] is True
        assert routing_state["routing"]["reasoning_effort"] == "high"

        resp = await client.post("/v1/models/follow-default", json={"session_id": sid})
        assert resp.status == 200
        assert (await resp.json())["follow_default"] is True

        # 5. Workspace cwd + home/root rejection + reset + approval mode + /health confirmation
        resp = await client.put("/v1/workspace/cwd", json={"session_id": sid, "path": str(Path.home())})
        assert resp.status == 400
        assert "home directory" in (await resp.json())["error"].lower()

        resp = await client.put("/v1/workspace/cwd", json={"session_id": sid, "path": "/"})
        assert resp.status == 400

        resp = await client.put("/v1/workspace/cwd", json={"session_id": sid, "path": str(tmp_path)})
        assert resp.status == 200
        assert (await resp.json())["cwd"] == str(tmp_path.resolve())

        resp = await client.put("/v1/workspace/cwd", json={"session_id": sid, "path": ""})
        assert resp.status == 200
        assert (await resp.json())["cwd"] == ""

        resp = await client.put("/v1/approvals/mode", json={"mode": "safe"})
        assert resp.status == 200
        assert (await resp.json())["mode"] == "safe"

        health_resp = await client.get("/health")
        assert health_resp.status == 200
        assert (await health_resp.json())["approval_mode"] == "safe"
