from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.runtime_modules.model_catalog_service import check_routing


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
