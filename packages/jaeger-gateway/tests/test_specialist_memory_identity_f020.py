"""F-020 identity: worker legacy role and owner canonical id share one memory namespace."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import jaeger_gateway.runtime_modules.subagent_loop_builder as slb
from jaeger_gateway.routes_agent_profiles import register_agent_profile_routes
from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.runtime_modules.specialist_memory_identity import canonical_specialist_id
from jaeger_gateway.runtime_modules.subagent_loop_builder import _register_specialist_memory_tools
from jaeger_gateway.store import GatewayStore
from jaeger_memory import SpecialistMemoryStore
from jaeger_tools import ToolRegistry


def _owner_app(store: GatewayStore) -> web.Application:
    @web.middleware
    async def fake_owner_auth(request, handler):
        request[ACTOR_KEY] = "owner:local"
        request[SCOPES_KEY] = ("*",)
        return await handler(request)

    app = web.Application(middlewares=[fake_owner_auth])
    register_agent_profile_routes(app, store)
    return app


def test_canonical_ids_cover_legacy_roles_and_callsigns():
    assert canonical_specialist_id("coder") == "systems_principal"
    assert canonical_specialist_id("@Rivet") == "systems_principal"
    assert canonical_specialist_id("systems_principal") == "systems_principal"
    assert canonical_specialist_id("ops") == canonical_specialist_id("vale") == "reliability_auditor"
    assert canonical_specialist_id("custom_helper") == "custom_helper"


@pytest.mark.asyncio
async def test_worker_coder_note_visible_to_owner_via_systems_principal_and_reverse(tmp_path: Path):
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    rt = SimpleNamespace(state_dir=tmp_path)
    tools = ToolRegistry(workspace=tmp_path)
    assert _register_specialist_memory_tools(rt, tools, "coder", read_only_child=False) is not None

    rec = tools._tools["specialist_memory_record"].handler(
        {"content": "Worker coder note: run ruff before commit", "key": "lint"}
    )
    assert rec.ok is True
    assert rec.output["specialist_id"] == "systems_principal"

    async with TestClient(TestServer(_owner_app(store))) as client:
        # Owner reads via canonical id
        body = await (await client.get("/v1/agent-profiles/systems_principal/memory")).json()
        assert [n["key"] for n in body["notes"]] == ["lint"]
        assert body["specialist_id"] == "systems_principal"
        # ...and via the callsign
        body = await (await client.get("/v1/agent-profiles/rivet/memory")).json()
        assert [n["key"] for n in body["notes"]] == ["lint"]
        # Other specialists stay isolated
        other = await (await client.get("/v1/agent-profiles/reliability_auditor/memory")).json()
        assert other["notes"] == []

        # Reverse: owner writes via canonical id, worker running as legacy 'coder' recalls it
        r = await client.post(
            "/v1/agent-profiles/systems_principal/memory",
            json={"content": "Owner note: prefer pathlib", "key": "paths"},
        )
        assert r.status == 201
        recalled = tools._tools["specialist_memory_recall"].handler({"query": "pathlib"})
        assert recalled.output["count"] == 1
        assert recalled.output["notes"][0]["key"] == "paths"
        assert recalled.output["specialist_id"] == "systems_principal"

        overview = await (await client.get("/v1/agent-profiles/memory")).json()
        assert overview["ok"] is True
        assert {s["specialist_id"]: s["note_count"] for s in overview["specialists"]} == {"systems_principal": 2}

        # Owner delete via legacy alias removes the canonical note
        note_id = body["notes"][0]["note_id"]
        assert (await client.delete(f"/v1/agent-profiles/coder/memory/{note_id}")).status == 200


def test_legacy_alias_notes_written_before_canonicalization_still_visible(tmp_path: Path):
    sm = SpecialistMemoryStore(tmp_path)
    sm.record("coder", "Old note stored under legacy id", key="legacy")
    rt = SimpleNamespace(state_dir=tmp_path, _specialist_memory=sm)
    tools = ToolRegistry(workspace=tmp_path)
    _register_specialist_memory_tools(rt, tools, "systems_principal", read_only_child=True)
    out = tools._tools["specialist_memory_recall"].handler({})
    assert [n["key"] for n in out.output["notes"]] == ["legacy"]
    assert "Old note stored" in slb.render_specialist_memory_block(sm, "rivet")


def test_memory_open_failure_does_not_break_registration(tmp_path: Path, monkeypatch):
    def boom(*a, **k):
        raise OSError("disk unavailable")

    monkeypatch.setattr(slb, "SpecialistMemoryStore", boom)
    rt = SimpleNamespace(state_dir=tmp_path)
    tools = ToolRegistry(workspace=tmp_path)
    assert _register_specialist_memory_tools(rt, tools, "coder", read_only_child=False) is None
    assert "specialist_memory_recall" not in tools._tools


def test_memory_read_failure_does_not_break_registration(tmp_path: Path):
    class Broken(SpecialistMemoryStore):
        def recall(self, *a, **k):
            raise RuntimeError("corrupt db")

    rt = SimpleNamespace(state_dir=tmp_path, _specialist_memory=Broken(tmp_path))
    tools = ToolRegistry(workspace=tmp_path)
    # Registration itself succeeds; prompt rendering is guarded in build_subagent_loop.
    assert _register_specialist_memory_tools(rt, tools, "coder", read_only_child=False) is not None
    with pytest.raises(RuntimeError):
        slb.render_specialist_memory_block(rt._specialist_memory, "coder")


def test_build_subagent_loop_survives_memory_failure(tmp_path: Path, monkeypatch):
    from jaeger_gateway.runtime import ModularGatewayRuntime

    ws = tmp_path / "ws"
    ws.mkdir()

    def boom(*a, **k):
        raise OSError("disk unavailable")

    monkeypatch.setattr(slb, "SpecialistMemoryStore", boom)
    monkeypatch.setattr(slb, "render_specialist_memory_block", boom)
    runtime = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws)
    try:
        loop = runtime._build_subagent_loop("sub_mem_fail", "coder", None)
        assert loop is not None
    finally:
        runtime.close()
