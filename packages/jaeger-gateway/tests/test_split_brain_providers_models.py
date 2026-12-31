"""Split-brain regression tests for Providers (#3), Approvals & Groups (#4/#2-Nexus), and Per-Model Effort (#8)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.compat.hermes.routes_hermes_parity import register_hermes_parity_routes
from jaeger_gateway.routes_groups_core import register_core_groups_routes
from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.routes_nexus_v1 import (
    APPROVAL_MODE_KEY,
    load_model_options_map,
    register_nexus_v1_routes,
)
from jaeger_gateway.runtime_modules.model_catalog_service import providers_info
from jaeger_gateway.runtime_modules.turn_model_router import (
    build_active_model,
    resolve_model_reasoning_effort,
)
from jaeger_gateway.settings_providers import handle_providers_action, read_providers_settings
from jaeger_gateway.store import GatewayStore
from jaeger_models import HybridRoutingStore, OllamaModel


@web.middleware
async def _owner_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
    request[ACTOR_KEY] = "owner:loopback"
    request[SCOPES_KEY] = frozenset({"*"})
    return await handler(request)


class _StubProviderConfig:
    def list_providers(self, *, probe_ollama: bool = True) -> list[dict[str, Any]]:
        return [
            {
                "id": "openai",
                "name": "OpenAI",
                "configured": True,
                "connected": True,
                "has_api_key": True,
                "api_key_masked": "sk-***",
                "base_url": "https://api.openai.com/v1",
                "detail": "API key configured",
                "running_models": [],
            },
            {
                "id": "anthropic",
                "name": "Anthropic",
                "configured": True,
                "connected": True,
                "has_api_key": True,
                "api_key_masked": "sk-ant-***",
                "base_url": "https://api.anthropic.com",
                "detail": "API key configured",
                "running_models": [],
            },
        ]

    def cloud_catalog(self, *, installed_ids: set[str] | None = None) -> list[dict[str, Any]]:
        return []


class _StubOllama:
    name = "stub-ollama"
    model_id = "stub-ollama"

    def list_models(self) -> list[dict[str, Any]]:
        return []


def test_providers_info_respects_disconnected_state_and_custom_endpoints(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    rt = SimpleNamespace(
        store=store,
        provider_config=_StubProviderConfig(),
        model=_StubOllama(),
    )

    # Disconnect openai and add a custom OpenAI-compatible endpoint via settings_providers
    disc_res = handle_providers_action(store, "disconnect", {"provider": "openai"})
    assert disc_res["ok"] is True

    add_res = handle_providers_action(
        store,
        "add_endpoint",
        {
            "id": "ep_local_vllm",
            "name": "Local vLLM",
            "base_url": "http://127.0.0.1:8088/v1",
            "provider": "openai_compatible",
            "enabled": True,
        },
    )
    assert add_res["ok"] is True

    info = providers_info(rt)
    assert info["ok"] is True
    by_id = {p["id"]: p for p in info["providers"]}

    # Disconnected provider is marked disconnected & unavailable
    assert by_id["openai"]["connected"] is False
    assert by_id["openai"]["available"] is False
    assert by_id["openai"]["disconnected"] is True

    # Other provider remains connected
    assert by_id["anthropic"]["connected"] is True
    assert by_id["anthropic"]["available"] is True
    assert by_id["anthropic"]["disconnected"] is False

    # Custom endpoint is surfaced in both providers and endpoints
    assert "ep_local_vllm" in by_id
    ep_entry = by_id["ep_local_vllm"]
    assert ep_entry["custom_endpoint"] is True
    assert ep_entry["base_url"] == "http://127.0.0.1:8088/v1"
    assert ep_entry["connected"] is True
    assert any(e["id"] == "ep_local_vllm" for e in info["endpoints"])

    # read_providers_settings does not duplicate custom endpoints inside providers
    settings_view = read_providers_settings(store, model_providers_getter=lambda: providers_info(rt))
    settings_prov_ids = {p["id"] for p in settings_view["providers"]}
    assert "ep_local_vllm" not in settings_prov_ids
    assert any(e["id"] == "ep_local_vllm" for e in settings_view["endpoints"])


@pytest.mark.asyncio
async def test_hermes_providers_status_delegates_to_providers_info(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    rt = SimpleNamespace(
        store=store,
        provider_config=_StubProviderConfig(),
        model=_StubOllama(),
    )
    handle_providers_action(store, "disconnect", {"provider": "openai"})
    handle_providers_action(
        store,
        "add_endpoint",
        {"id": "ep_custom_1", "name": "Custom Box", "base_url": "http://127.0.0.1:9001/v1"},
    )

    app = web.Application(middlewares=[_owner_middleware])
    register_hermes_parity_routes(
        app,
        state_dir=tmp_path,
        model_providers_getter=lambda: providers_info(rt),
    )

    async with TestClient(TestServer(app)) as client:
        resp = await client.get("/v1/providers/status")
        assert resp.status == 200
        body = await resp.json()
        assert body["ok"] is True
        by_id = {p["id"]: p for p in body["providers"]}
        assert by_id["openai"]["connected"] is False
        assert by_id["openai"]["disconnected"] is True
        assert by_id["anthropic"]["connected"] is True
        assert by_id["ep_custom_1"]["base_url"] == "http://127.0.0.1:9001/v1"


@pytest.mark.asyncio
async def test_get_approvals_mode_tracks_live_execution_mode_and_groups_sync(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    live_mode: dict[str, str] = {"autonomy_mode": "ask_on_write"}

    def _get_exec_mode() -> dict[str, Any]:
        return {"ok": True, "autonomy_mode": live_mode["autonomy_mode"]}

    def _set_exec_mode(*, mode: str | None = None, **_kwargs: Any) -> dict[str, Any]:
        if mode:
            live_mode["autonomy_mode"] = mode
        return {"ok": True, "autonomy_mode": live_mode["autonomy_mode"]}

    # Pre-seed a stale approval_mode.json to ensure GET /v1/approvals/mode ignores it
    (tmp_path / "approval_mode.json").write_text(json.dumps({"mode": "off"}), encoding="utf-8")

    app = web.Application(middlewares=[_owner_middleware])
    register_core_groups_routes(app, store, state_dir=tmp_path)
    register_nexus_v1_routes(
        app,
        store=store,
        state_dir=tmp_path,
        execution_mode_getter=_get_exec_mode,
        execution_mode_setter=_set_exec_mode,
    )

    async with TestClient(TestServer(app)) as client:
        # 1. GET /v1/approvals/mode derives from live execution_mode_getter ("ask_on_write" -> "manual")
        r1 = await client.get("/v1/approvals/mode")
        assert r1.status == 200
        b1 = await r1.json()
        assert b1["mode"] == "manual"
        assert b1["autonomy_mode"] == "ask_on_write"

        # 2. Mutate live execution mode directly (simulating set_execution_mode() without restart)
        live_mode["autonomy_mode"] = "full_access"
        app[APPROVAL_MODE_KEY]["mode"] = "manual"  # stale cached value
        r2 = await client.get("/v1/approvals/mode")
        assert r2.status == 200
        b2 = await r2.json()
        assert b2["mode"] == "off"
        assert b2["autonomy_mode"] == "full_access"

        # 3. PUT /v1/approvals/mode updates authoritative execution_mode_setter
        r3 = await client.put("/v1/approvals/mode", json={"mode": "smart"})
        assert r3.status == 200
        assert live_mode["autonomy_mode"] == "workspace_sandbox"
        r4 = await client.get("/v1/approvals/mode")
        assert (await r4.json())["mode"] == "smart"

        # 4. Groups created via /v1/groups appear in /v1/sessions/groups
        cg_resp = await client.post(
            "/v1/groups",
            json={"name": "Core Ops", "group_id": "grp_core_ops", "members": [{"member_id": "jaeger", "kind": "agent"}]},
        )
        assert cg_resp.status == 201

        sg_list = await client.get("/v1/sessions/groups")
        assert sg_list.status == 200
        sg_ids = {g["group_id"] for g in (await sg_list.json())["groups"]}
        assert "grp_core_ops" in sg_ids

        # 5. Groups created via /v1/sessions/groups appear in /v1/groups
        sg_create = await client.post(
            "/v1/sessions/groups",
            json={"title": "Nexus Squad", "agent_ids": ["jaeger", "coder"]},
        )
        assert sg_create.status == 201
        created_gid = (await sg_create.json())["group"]["group_id"]

        core_list = await client.get("/v1/groups")
        assert core_list.status == 200
        core_ids = {g["group_id"] for g in (await core_list.json())["groups"]}
        assert created_gid in core_ids


@pytest.mark.asyncio
async def test_model_options_preserves_full_effort_ladder_and_router_reads_per_model_effort(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    routing_store = HybridRoutingStore(tmp_path / "model_routing.json")
    routing_store.update(primary="ollama:qwen3:8b", reasoning_effort="medium")

    synced_efforts: list[str] = []

    def _update_routing(patch: dict[str, Any]) -> dict[str, Any]:
        if "reasoning_effort" in patch:
            synced_efforts.append(str(patch["reasoning_effort"]))
        cfg = routing_store.update(reasoning_effort=patch.get("reasoning_effort"))
        return {"routing": cfg.to_dict()}

    app = web.Application(middlewares=[_owner_middleware])
    register_nexus_v1_routes(
        app,
        store=store,
        routing_updater=_update_routing,
        state_dir=tmp_path,
    )

    async with TestClient(TestServer(app)) as client:
        for model_id, effort in (
            ("codex:gpt-6-astra", "xhigh"),
            ("anthropic:claude-opus-4", "max"),
            ("ollama:qwen3:8b", "minimal"),
            ("ollama:qwen2.5:7b", "none"),
            ("gemini:gemini-3-pro", "ultra"),
        ):
            prov = model_id.split(":", 1)[0]
            resp = await client.put(
                "/v1/models/options",
                json={"provider": prov, "model": model_id, "patch": {"effort": effort}},
            )
            assert resp.status == 200
            body = await resp.json()
            assert body["options"]["effort"] == effort

    assert synced_efforts == ["xhigh", "max", "minimal", "none", "ultra"]
    saved_map = load_model_options_map(tmp_path)
    assert saved_map["codex:gpt-6-astra"]["effort"] == "xhigh"
    assert saved_map["anthropic:claude-opus-4"]["effort"] == "max"
    assert saved_map["ollama:qwen3:8b"]["effort"] == "minimal"

    # Global routing effort is "ultra" (last synced), but per-model resolution overrides it
    rt = SimpleNamespace(state_dir=tmp_path, routing=routing_store)
    assert resolve_model_reasoning_effort(rt, "codex:gpt-6-astra") == "xhigh"
    assert resolve_model_reasoning_effort(rt, "gpt-6-astra") == "xhigh"  # base slug match
    assert resolve_model_reasoning_effort(rt, "anthropic:claude-opus-4") == "max"
    assert resolve_model_reasoning_effort(rt, "ollama:qwen3:8b") == "minimal"
    # Unconfigured model falls back to global model_routing.json["reasoning_effort"]
    assert resolve_model_reasoning_effort(rt, "openai:gpt-4o-mini") == "ultra"

    # build_active_model applies per-model effort to constructed model
    fake_ollama = OllamaModel(model="qwen3:8b", base_url="http://127.0.0.1:11434")
    monkeypatch.setattr(
        "jaeger_gateway.runtime_modules.turn_model_router.build_runtime_model",
        lambda _rt, *, model, **_kw: fake_ollama,
    )
    built = build_active_model(rt, explicit_model_id="ollama:qwen3:8b", allow_fallback=False)
    assert built is fake_ollama
    assert built.reasoning_effort == "minimal"
