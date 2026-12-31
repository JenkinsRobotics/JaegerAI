from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.runtime_modules.model_catalog_service import check_routing


@pytest.mark.parametrize('mid', ['deepseek-v4-pro:0813-cloud', 'qwen3.5:397b-cloud'])
def test_hosted_glm_probe_budget(mid, monkeypatch):
    from jaeger_gateway.runtime_modules import model_catalog_service as catalog
    calls = []
    def complete(messages, **kwargs):
        calls.append(kwargs['max_tokens'])
        return {'content': '', 'model': mid}
    monkeypatch.setattr(catalog, 'build_default_model', lambda **kw: SimpleNamespace(complete=complete))
    monkeypatch.setattr(catalog, 'guard_local_model_port', lambda model, **kw: model)
    monkeypatch.setattr(catalog, 'check_model_route', lambda name, live_probe: dict(live_probe(name), verified=False))
    cfg = SimpleNamespace(primary=mid, fallback='', routing_mode='primary_fallback')
    rt = SimpleNamespace(routing=SimpleNamespace(load=lambda: cfg), governor=None)
    check_routing(rt, live=True, candidate=mid)
    assert calls == [1024]



@pytest.mark.asyncio
async def test_readiness_uses_observed_model_and_only_probes_when_requested(tmp_path, monkeypatch):
    requests = []

    async def complete(request):
        body = await request.json()
        requests.append(body)
        return web.json_response({"model": body["model"], "choices": [{"message": {"content": "OK"}}]})

    provider = web.Application()
    provider.router.add_post("/v1/chat/completions", complete)
    store, hub = GatewayStore(tmp_path / "gateway.sqlite"), SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {})
    route = SimpleNamespace(primary="openai:fixture", fallback="omlx:other-fixture", routing_mode="primary_fallback")
    runtime = SimpleNamespace(routing=SimpleNamespace(load=lambda: route), governor=None)
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub,
                             routing_checker=lambda *, live: check_routing(runtime, live=live))
    try:
        async with TestServer(provider) as endpoint, TestClient(TestServer(app)) as client:
            monkeypatch.setenv("OPENAI_BASE_URL", str(endpoint.make_url("/v1")))
            monkeypatch.setenv("OMLX_BASE_URL", str(endpoint.make_url("/")))
            monkeypatch.delenv("OPENAI_API_KEY", raising=False)
            path = "/v1/models/routing/check"
            assert (await client.post(path, json={"live": "true"})).status == 400
            static = await (await client.post(path, json={})).json()
            assert [row["slots"] for row in static["routes"]] == [["primary"], ["fallback"]]
            assert not any(row["verified"] for row in static["routes"])
            assert not requests
            live = await (await client.post(path, json={"live": True})).json()
            assert all(row["verified"] for row in live["routes"])
            assert [request["model"] for request in requests] == ["fixture", "other-fixture"]
            assert all(request["max_tokens"] == 32 and not request["stream"] for request in requests)
    finally:
        coordinator.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("candidate_id, wire_id", [("openai:fixture", "fixture"), ("qwen:9b", "qwen:9b")])
async def test_empty_profile_only_checks_chosen_catalog_model_before_saving(tmp_path, monkeypatch, candidate_id, wire_id):
    from jaeger_gateway.runtime_modules import model_catalog_service as catalog
    from jaeger_models import HybridRoutingStore

    requests = []
    served = "wrong"

    async def complete(request):
        body = await request.json()
        requests.append(body["model"])
        assert body["messages"][-1] == {"role": "user", "content": "Reply with OK."}
        if request.path == "/api/chat":
            return web.json_response({"model": served, "message": {"role": "assistant", "content": "OK"}})
        return web.json_response({"model": served, "choices": [{"message": {"content": "OK"}}]})

    provider = web.Application()
    provider.router.add_post("/v1/chat/completions", complete)
    provider.router.add_post("/api/chat", complete)
    store, hub = GatewayStore(tmp_path / "gateway.sqlite"), SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {})
    routing = HybridRoutingStore(tmp_path)
    assert not routing.load().primary
    routing.update(fallback="openai:unrelated")
    available = []
    local = []
    runtime = SimpleNamespace(
        state_dir=tmp_path, routing=routing, governor=None,
        model=SimpleNamespace(name="missing-default", model_id="missing-default"),
        provider_config=SimpleNamespace(cloud_catalog=lambda **_: available),
        _build_active_model=lambda explicit_model_id: SimpleNamespace(name=explicit_model_id, model_id=explicit_model_id),
    )
    monkeypatch.setattr(catalog, "ollama_client", lambda _: SimpleNamespace(list_models=lambda: local, list_running=list))
    monkeypatch.setattr(catalog, "discover_local_models", lambda _: [])
    for name in ("list_omlx_models", "list_resident_local_models", "list_resident_omlx_models"):
        monkeypatch.setattr(catalog, name, list)
    monkeypatch.setattr(catalog, "discover_cli_subscription_models", lambda *a, **kw: [])
    app = create_gateway_app(
        store=store, coordinator=coordinator, hub=hub, models_provider=lambda: catalog.models_info(runtime),
        model_selector=lambda mid: catalog.select_model(runtime, mid),
        routing_checker=lambda **kw: check_routing(runtime, **kw),
    )
    try:
        async with TestServer(provider) as endpoint, TestClient(TestServer(app)) as client:
            monkeypatch.setenv("OPENAI_BASE_URL", str(endpoint.make_url("/v1")))
            monkeypatch.delenv("OPENAI_API_KEY", raising=False)
            monkeypatch.delenv("JAEGER_GATEWAY_OLLAMA_MODEL", raising=False)
            monkeypatch.setenv("OLLAMA_HOST", str(endpoint.make_url("/")))
            initial = await (await client.get("/v1/models")).json()
            assert initial["models"][0]["available"] is False
            path = "/v1/models/routing/check"
            candidate = {"candidate": candidate_id, "live": True}
            assert (await client.post(path, json=candidate)).status == 400
            assert not requests
            if candidate_id.startswith("openai:"):
                available.append({"id": candidate_id, "provider": "openai", "provider_configured": True})
            else:
                local.append({"id": candidate_id, "provider": "ollama"})
            runtime.model.model_id = candidate_id
            detected = await (await client.get("/v1/models?refresh=1")).json()
            assert detected["active"] == candidate_id and not detected["default_configured"]
            failed = await (await client.post(path, json=candidate)).json()
            assert failed["routes"][0]["status"] == "served_model_mismatch"
            assert "reply" not in failed
            assert not routing.load().primary
            served = wire_id
            result = await (await client.post(path, json=candidate)).json()
            assert result["reply"] == "OK" and result["routes"][0]["verified"] is True
            assert requests == [wire_id, wire_id]
            assert not routing.load().primary
            selected = await (await client.post("/v1/models/select", json={"model": candidate_id})).json()
            assert selected["active"] == HybridRoutingStore(tmp_path).load().primary == candidate_id
            assert (await (await client.get("/v1/models")).json())["default_configured"]
    finally:
        coordinator.close()
