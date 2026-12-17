"""OpenAI-compatible `GET /v1/models/{model}` (parity row H14) for ids listed in `/v1/models` `data`."""

from __future__ import annotations

from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app


def _catalog() -> dict:
    return {
        "active": "qwen3:14b",
        "models": [
            {"id": "qwen3:14b", "provider": "ollama"},
            {"id": "openai:fixture"},
            {"id": "qwen3:14b", "provider": "dup"},
        ],
    }


@pytest.mark.asyncio
async def test_retrieve_model_matches_list_entries_and_keeps_static_routes(tmp_path: Path) -> None:
    calls: list[int] = []

    def provider() -> dict:
        calls.append(1)
        return _catalog()

    store, hub = GatewayStore(tmp_path / "gateway.sqlite"), SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: {})
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub, models_provider=provider,
                             model_providers_getter=lambda: {"providers": []})
    try:
        async with TestClient(TestServer(app)) as client:
            listed = await (await client.get("/v1/models")).json()
            assert [row["id"] for row in listed["data"]] == ["jaeger", "jaeger/qwen3:14b", "jaeger/openai:fixture"]

            for row in listed["data"]:
                resp = await client.get(f"/v1/models/{row['id']}")
                assert resp.status == 200
                assert await resp.json() == row

            one = await (await client.get("/v1/models/jaeger/qwen3:14b")).json()
            assert one == {"id": "jaeger/qwen3:14b", "object": "model", "owned_by": "ollama", "default": True}

            missing = await client.get("/v1/models/jaeger/nope")
            assert missing.status == 404
            err = (await missing.json())["error"]
            assert err["code"] == "model_not_found" and err["param"] == "model"

            # Static /v1/models/* routes are not shadowed by the retrieve route.
            providers = await client.get("/v1/models/providers")
            assert providers.status == 200
            assert "providers" in await providers.json()
            assert (await client.get("/v1/models/not-a-jaeger-id")).status == 404

            # Retrieve reuses the 10 s catalog cache instead of re-querying the provider.
            assert len(calls) == 1
    finally:
        coordinator.close()
