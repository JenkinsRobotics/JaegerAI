"""Read-only workbench diagnostics against fresh Gateway stores."""

from contextlib import asynccontextmanager

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import (
    GatewayAuthPolicy,
    GatewayStore,
    RunCoordinator,
    SessionEventHub,
    create_gateway_app,
)
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_memory.learning import PersistentLearningStore
from jaeger_memory.store import SqliteStateMemory

pytestmark = pytest.mark.asyncio
LOCAL = {"Sec-Fetch-Site": "same-origin"}


@asynccontextmanager
async def gateway(tmp_path, **kwargs):
    store, hub = GatewayStore(tmp_path / "gateway.sqlite3"), SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *_: pytest.fail("unexpected run"))
    try:
        app = create_gateway_app(store=store, hub=hub, coordinator=coordinator, **kwargs)
        async with TestClient(TestServer(app), headers=LOCAL) as client:
            yield store, client
    finally:
        coordinator.close()


async def test_usage_counts_only_recorded_calls_for_selected_profile(tmp_path):
    async with gateway(tmp_path) as (store, client):
        url = "/v1/tools/usage?days=30"
        assert (await (await client.get(url)).json())["tools"] == []
        for metadata in ({}, {"bot_id": "builder"}, {"restricted": True}):
            sid = store.create_session(metadata=metadata)["session_id"]
            req, _ = store.admit_request(sid, "private prompt")
            calls = [{"tool": "mcp__docs__read", "ok": True, "arguments": {"secret": "private"}}]
            if not metadata:
                calls.append({"tool": "mcp__docs__read", "ok": False})
            store.settle_request(req["request_id"], "completed", {"tool_calls": calls})
        for profile, count in (("default", 2), ("builder", 1)):
            response = await client.get(url + "&profile=" + profile)
            assert response.status == 200
            assert response.headers["Cache-Control"] == "no-store"
            assert await response.json() == {
                "days": 30, "profile": profile, "tools": [{"tool": "mcp__docs__read", "count": count}]
            }
        for days in ("0", "invalid", "366"):
            assert (await client.get("/v1/tools/usage?days=" + days)).status == 400
        assert store.tool_usage(profile="default", since=10**11) == []


async def test_status_counts_and_event_headings_omit_private_payloads(tmp_path):
    memory, learning = SqliteStateMemory(tmp_path), PersistentLearningStore(tmp_path)
    bus = GlobalEventBus()
    async with gateway(tmp_path, memory_store=memory, learning_store=learning, global_bus=bus) as (_, client):
        assert await (await client.get("/v1/memory/summary")).json() == {"facts": 0, "learning": 0}
        memory.remember("private", "private")
        assert await (await client.get("/v1/memory/summary")).json() == {"facts": 1, "learning": 0}
        bus.publish("approval.requested", {"prompt": "private"})
        report = await (await client.get("/v1/events/recent?summary=1")).json()
        assert report["available"] is True
        assert report["events"][0]["event"] == "approval.requested"
        assert "private" not in str(report)
        full = await (await client.get("/v1/events/recent")).json()
        assert full["events"][0]["payload"]["prompt"] == "private"


async def test_unavailable_and_unauthorized_are_not_empty_stats(tmp_path):
    async with gateway(tmp_path) as (_, client):
        assert await (await client.get("/v1/memory/summary")).json() == {"facts": None, "learning": None}
        assert (await (await client.get("/v1/events/recent?summary=1")).json())["available"] is False
    async with gateway(tmp_path, auth=GatewayAuthPolicy(tokens={"test": "viewer"})) as (_, client):
        for path in ("/v1/tools/usage", "/v1/memory/summary", "/v1/events/recent?summary=1"):
            assert (await client.get(path, headers={"Authorization": "Bearer test"})).status == 403
