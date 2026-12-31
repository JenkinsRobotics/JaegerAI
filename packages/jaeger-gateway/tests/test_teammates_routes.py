"""Workstream F backend tests: /v1/teammates CRUD, permissions, retire, owner attribution, and identity defaults."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_agent_profiles import register_agent_profile_routes
from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.runtime_modules.bot_dm_service import list_bots_status
from jaeger_gateway.store import GatewayStore
from jaeger_orchestration.roster import BotRoster


def _make_app(tmp_path: Path, *, owner: bool = True) -> tuple[web.Application, GatewayStore, BotRoster]:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    roster = BotRoster(tmp_path)

    @web.middleware
    async def auth_mw(request: web.Request, handler):
        if owner:
            request[ACTOR_KEY] = "owner:loopback"
            request[SCOPES_KEY] = ("*",)
        else:
            request[ACTOR_KEY] = "guest:1"
            request[SCOPES_KEY] = ("read",)
        return await handler(request)

    app = web.Application(middlewares=[auth_mw])
    register_agent_profile_routes(app, store)
    return app, store, roster


@pytest.mark.asyncio
async def test_teammates_crud_permissions_and_retire(tmp_path: Path) -> None:
    app, _store, _roster = _make_app(tmp_path, owner=True)
    async with TestClient(TestServer(app)) as client:
        # 1. Create a Teammate
        resp = await client.post(
            "/v1/teammates",
            json={
                "name": "Ares",
                "role": "Systems Lead",
                "instructions": "Ship reliable code.",
                "model": "claude-sonnet",
            },
        )
        assert resp.status == 201
        created = await resp.json()
        assert created["ok"] is True
        tm = created["teammate"]
        assert tm["teammate_id"] == "ares"
        assert tm["name"] == "Ares"
        assert tm["level"] == "teammate"
        assert tm["model_override"] == "claude-sonnet"

        # 2. List includes Ares
        resp = await client.get("/v1/teammates")
        assert resp.status == 200
        listed = await resp.json()
        ids = {t["teammate_id"] for t in listed["teammates"]}
        assert "ares" in ids

        # 3. Patch name, role, instructions, model
        resp = await client.patch(
            "/v1/teammates/ares",
            json={
                "name": "Ares Prime",
                "role": "Release Architect",
                "instructions": "Verify every diff before merging.",
                "model": "gpt-5",
            },
        )
        assert resp.status == 200
        patched = (await resp.json())["teammate"]
        assert patched["name"] == "Ares Prime"
        assert patched["role"] == "Release Architect"
        assert patched["instructions"] == "Verify every diff before merging."
        assert patched["model_override"] == "gpt-5"

        # 4. Update permissions
        resp = await client.put(
            "/v1/teammates/ares/permissions",
            json={
                "approval_level": "workspace_sandbox",
                "send_policy": "allow_connected",
                "disabled_tools": ["shell_exec", "web_fetch"],
                "spending_limit_usd": 12.5,
            },
        )
        assert resp.status == 200
        perm_data = await resp.json()
        assert perm_data["ok"] is True
        assert perm_data["permissions"]["approval_level"] == "workspace_sandbox"
        assert perm_data["permissions"]["send_policy"] == "allow_connected"
        assert perm_data["permissions"]["disabled_tools"] == ["shell_exec", "web_fetch"]
        assert perm_data["permissions"]["spending_limit_usd"] == 12.5

        # Invalid approval_level rejected with 400
        bad_perm = await client.put(
            "/v1/teammates/ares/permissions",
            json={"approval_level": "yolo_root"},
        )
        assert bad_perm.status == 400

        # 5. Retire soft-disables Ares and hides from default list
        resp = await client.post("/v1/teammates/ares/retire", json={})
        assert resp.status == 200
        retired = await resp.json()
        assert retired["ok"] is True
        assert retired["retired"] is True
        assert retired["teammate"]["enabled"] is False
        assert retired["teammate"]["retired"] is True

        resp = await client.get("/v1/teammates")
        active_ids = {t["teammate_id"] for t in (await resp.json())["teammates"]}
        assert "ares" not in active_ids

        resp = await client.get("/v1/teammates?include_retired=1")
        all_ids = {t["teammate_id"] for t in (await resp.json())["teammates"]}
        assert "ares" in all_ids

        # Cannot retire Lead
        lead_retire = await client.post("/v1/teammates/jaeger/retire", json={})
        assert lead_retire.status == 400

        # Unknown teammate returns 404
        missing = await client.patch("/v1/teammates/does_not_exist", json={"name": "Ghost"})
        assert missing.status == 404


@pytest.mark.asyncio
async def test_teammates_mutations_require_owner(tmp_path: Path) -> None:
    app, _store, _roster = _make_app(tmp_path, owner=False)
    async with TestClient(TestServer(app)) as client:
        resp = await client.post("/v1/teammates", json={"name": "Rogue"})
        assert resp.status == 403
        resp = await client.put("/v1/teammates/ares/permissions", json={"approval_level": "full_access"})
        assert resp.status == 403
        resp = await client.post("/v1/teammates/ares/retire", json={})
        assert resp.status == 403


@pytest.mark.asyncio
async def test_identity_returns_editable_default_for_known_teammate_and_404_for_unknown(tmp_path: Path) -> None:
    app, _store, roster = _make_app(tmp_path, owner=True)
    roster.upsert(bot_id="ares", name="Ares", specialty="Systems Lead", instructions="Ship cleanly.")

    async with TestClient(TestServer(app)) as client:
        # Known teammate with no saved identity -> 200 editable default
        resp = await client.get("/v1/agent-profiles/ares/identity")
        assert resp.status == 200
        data = await resp.json()
        assert data["ok"] is True
        assert data["agent_id"] == "ares"
        assert data["identity"]["callsign"] == "Ares"
        assert data["identity"]["expertise"] == "Systems Lead"
        assert data["identity"]["backstory"] == ""

        # Saving edits persists
        save_resp = await client.post(
            "/v1/agent-profiles/ares/identity",
            json={"identity": {"callsign": "Ares-1", "backstory": "Built for reliability."}},
        )
        assert save_resp.status == 200
        saved = await save_resp.json()
        assert saved["identity"]["callsign"] == "Ares-1"
        assert saved["identity"]["backstory"] == "Built for reliability."

        # Unknown ID still returns 404
        unknown = await client.get("/v1/agent-profiles/totally_unknown_id/identity")
        assert unknown.status == 404


def test_bot_dm_service_owner_attribution_autonomous_worker(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    roster = BotRoster(tmp_path)
    roster.upsert(bot_id="ares", name="Ares", specialty="Systems", instructions="Build.")
    roster.upsert(bot_id="autonomous_worker", name="Auto", specialty="Worker", instructions="Run.")
    roster.upsert(bot_id="jaeger", name="Jaeger", specialty="Dispatcher", instructions="Lead.")

    running = [
        {
            "agent_id": "wrk-101",
            "role": "autonomous_worker",
            "status": "running",
            "owner_agent": "ares",
            "title": "Audit build pipeline",
        }
    ]
    fake_rt = SimpleNamespace(
        store=store,
        bot_roster=roster,
        subagents=SimpleNamespace(list_agents=lambda **kw: running),
        assignments=SimpleNamespace(list_assignments=lambda **kw: []),
        _subagent_meta={"wrk-101": {"task": "Audit build pipeline", "owner_agent": "ares"}},
    )

    res = list_bots_status(fake_rt)
    by_id = {b["bot_id"]: b for b in res["bots"]}

    # Worker with role="autonomous_worker" and owner_agent="ares" attributes to Ares, NOT autonomous_worker
    assert by_id["ares"]["presence"] == "working"
    assert by_id["ares"]["status"] == "working"
    assert by_id["ares"]["running_agent_id"] == "wrk-101"
    assert by_id["ares"]["level"] == "teammate"

    assert by_id["autonomous_worker"]["presence"] == "idle"
    assert by_id["autonomous_worker"]["status"] == "idle"
    assert by_id["autonomous_worker"]["running_agent_id"] == ""

    assert by_id["jaeger"]["level"] == "lead"


def test_bot_dm_service_owner_attribution_via_assignment_parent(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    roster = BotRoster(tmp_path)
    roster.upsert(bot_id="ares", name="Ares", specialty="Systems", instructions="Build.")
    roster.upsert(bot_id="nova", name="Nova", specialty="Research", instructions="Search.")

    running = [
        {
            "agent_id": "wrk-202",
            "role": "research",
            "status": "running",
            "title": "Gather telemetry",
        }
    ]
    asg = SimpleNamespace(
        assignment_id="asg-202",
        agent_id="wrk-202",
        assignee="ares",
        parent_agent_id="ares",
        requester="sess_bot_ares",
        status="running",
        question="",
        title="Gather telemetry",
        updated_at=100.0,
    )
    fake_rt = SimpleNamespace(
        store=store,
        bot_roster=roster,
        subagents=SimpleNamespace(list_agents=lambda **kw: running),
        assignments=SimpleNamespace(list_assignments=lambda **kw: [asg]),
        _subagent_meta={},
    )

    res = list_bots_status(fake_rt)
    by_id = {b["bot_id"]: b for b in res["bots"]}
    assert by_id["ares"]["running_agent_id"] == "wrk-202"
    assert by_id["ares"]["status"] == "working"
    assert by_id["nova"]["running_agent_id"] == ""
    assert by_id["nova"]["status"] == "idle"
