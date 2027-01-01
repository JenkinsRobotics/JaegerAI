"""Regression checks for the Nexus catalog, saved chat effort and agent precedence."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayAuthPolicy, GatewayStore, create_gateway_app
from jaeger_gateway.routes_models import _decorate_session_routing
from jaeger_gateway.runtime_modules.turn_chat_model_selection import resolve_chat_turn_model
from jaeger_models import CliSubscriptionModel


@pytest.mark.asyncio
async def test_catalog_gates_scoped_selection_and_effort(tmp_path):
    store = GatewayStore(tmp_path / "test.sqlite3")
    a, b = [store.create_session(title=n)["session_id"] for n in ("A", "B")]
    mid = "grok:grok-4.7"
    model = {"id": mid, "chat_capable": True, "provider": "grok", "available": True,
             "capabilities": {"reasoning_efforts": ["low", "high"]}}
    route = {"primary": "codex:gpt-6-sol", "reasoning_effort": "medium"}
    app = create_gateway_app(
        store=store, coordinator=Mock(), hub=Mock(), auth=GatewayAuthPolicy(tokens={"owner": "owner:loopback"}),
        routing_provider=lambda: {"active": route["primary"], "routing": route},
        models_provider=lambda: {"models": [model, dict(model, id="offline", available=False)]},
    )
    choice = {"scope": "chat", "session_id": a, "provider": "grok", "model": mid, "effort": "high"}
    async with TestClient(TestServer(app), headers={"Authorization": "Bearer owner"}) as client:
        for invalid in (dict(session_id=None), dict(provider="codex"), dict(effort="max"), dict(model="offline")):
            res = await client.put("/v1/models/selection", json={**choice, **invalid})
            assert res.status in (400, 422)
        assert not store.get_session(a)["metadata"].get("model")
        res = await client.put("/v1/models/selection", json=choice)
        assert res.status == 200
        for sid in (a, b):
            r = await client.get("/v1/models/routing", params={"session_id": sid})
            info = (await r.json())["routing"]
            assert info["primary"] == route["primary"] and info["reasoning_effort"] == "medium"
            assert info["session_model"] == (mid if sid == a else "")
            assert info.get("session_effort") == ("high" if sid == a else None)
        res = await client.post("/v1/models/follow-default", json={"session_id": a})
        assert (await res.json())["routing"]["session_model"] == ""
        assert "model_effort" not in store.get_session(a)["metadata"]


@pytest.mark.asyncio
async def test_direct_chat_inherits_roster_until_pinned():
    store = Mock()
    store.get_session.return_value = {"metadata": {"bot_id": "teammate", "kind": "bot_dm"}}
    roster = {"teammate": SimpleNamespace(enabled=True, model_override="team")}
    for override in ("", "chat"):
        store.get_session.return_value["metadata"]["model"] = override
        result = await _decorate_session_routing({"routing": {"primary": "global"}}, store=store, session_id="dm", roster=roster)
        assert result["active"] == (override or "team")
        assert result["routing"]["agent_model"] == "team"


@pytest.mark.parametrize("source", ["session_override", "client", "other"])
def test_exact_chat_effort_reaches_dedicated_subscription_adapter(monkeypatch, source):
    from jaeger_gateway.runtime_modules import turn_runner

    mid = "codex:gpt-6-sol"
    adapter = CliSubscriptionModel(mid)
    monkeypatch.setattr(turn_runner, "resolve_model_or_tier", lambda *args, **kwargs: (adapter, "override"))
    rt = SimpleNamespace(model=CliSubscriptionModel(mid, reasoning_effort="medium"))
    rt._build_active_model = lambda **kwargs: adapter
    override = {"session_override": "", "client": mid, "other": "codex:gpt-6-astra"}[source]
    model, route, exact = resolve_chat_turn_model(
        rt, "hello", client_controls=SimpleNamespace(model=override), session_model_override=mid,
        bot_override="", direct_bot=None, sensitive_local_required=False, routing_cfg=None, session_effort="high",
    )
    assert exact and route == ("client" if override else "session_override")
    assert model.reasoning_effort == ("" if source == "other" else "high")
    assert rt.model.reasoning_effort == "medium"
