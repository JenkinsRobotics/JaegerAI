"""Contract tests for the plain-HTTP routes the Nexus client (`src/gateway`) reads.

Real disposable Gateway runtime: temp state dir + workspace, TestServer on a free loopback
port, no model calls (no prompt is ever submitted). Each test asserts the status code and the
JSON fields the client translates into its SessionSummary / HistoryMessage / ModelInfo /
RoutingInfo / health types.
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any, AsyncIterator

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.runtime import ModularGatewayRuntime


@pytest.fixture
def runtime(tmp_path: Path) -> Any:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "workspace")
    yield rt
    rt.close()


@contextlib.asynccontextmanager
async def _served(rt: Any) -> AsyncIterator[TestClient]:
    async with TestClient(TestServer(rt.build_app())) as client:
        yield client


def _summary(item: dict[str, Any]) -> dict[str, Any]:
    """The fields the client maps into SessionSummary {sessionId, title, updatedAt, status?}."""
    return {
        "sessionId": item["session_id"],
        "title": item["title"],
        "updatedAt": item["updated_at"],
        "status": item.get("status"),
    }


@pytest.mark.asyncio
async def test_sessions_list_create_rename_delete_round_trip(runtime: Any) -> None:
    async with _served(runtime) as client:
        created = await client.post("/v1/sessions", json={"title": "Contract chat"})
        assert created.status == 201
        session = (await created.json())["session"]
        summary = _summary(session)
        assert summary["title"] == "Contract chat"
        assert isinstance(summary["sessionId"], str) and summary["sessionId"]
        assert isinstance(summary["updatedAt"], (int, float))

        listed = await client.get("/v1/sessions")
        assert listed.status == 200
        items = (await listed.json())["sessions"]
        assert summary["sessionId"] in {_summary(item)["sessionId"] for item in items}
        listed_item = next(item for item in items if item["session_id"] == summary["sessionId"])
        assert _summary(listed_item) == summary

        # Rename persists.
        renamed = await client.patch(f"/v1/sessions/{summary['sessionId']}", json={"title": "Renamed chat"})
        assert renamed.status == 200
        assert (await renamed.json())["session"]["title"] == "Renamed chat"
        again = await client.get("/v1/sessions")
        listed_item = next(i for i in (await again.json())["sessions"] if i["session_id"] == summary["sessionId"])
        assert listed_item["title"] == "Renamed chat"

        # Delete removes; a later read is 404.
        sid = summary["sessionId"]
        deleted = await client.delete(f"/v1/sessions/{sid}")
        assert deleted.status == 200
        assert (await deleted.json())["deleted"] == sid
        assert sid not in {i["session_id"] for i in (await (await client.get("/v1/sessions")).json())["sessions"]}
        after = await client.get(f"/v1/sessions/{sid}/messages?page=latest")
        assert after.status == 404
        assert (await after.json())["ok"] is False


@pytest.mark.asyncio
async def test_latest_messages_page_has_role_content_and_time_in_order(runtime: Any) -> None:
    async with _served(runtime) as client:
        sid = (await (await client.post("/v1/sessions", json={"title": "History"})).json())["session"]["session_id"]
        runtime.store.append_message(sid, "user", "First question")
        runtime.store.append_message(sid, "assistant", "First answer")
        runtime.store.append_message(sid, "user", "Second question")
        page = await client.get(f"/v1/sessions/{sid}/messages?page=latest")
        assert page.status == 200
        body = await page.json()
        assert body["ok"] is True
        messages = body["messages"]
        assert [m["role"] for m in messages] == ["user", "assistant", "user"]
        assert [m["content"] for m in messages] == ["First question", "First answer", "Second question"]
        # HistoryMessage {id, role, content, createdAt}: stable id, ordered, each with a time.
        ids = [m["id"] for m in messages]
        assert ids == sorted(ids) and len(set(ids)) == 3
        for m in messages:
            assert isinstance(m["created_at"], (int, float))
            assert m["role"] in ("user", "assistant")
        assert isinstance(body["after_seq"], int) and "has_older" in body


@pytest.mark.asyncio
async def test_models_list_and_routing_get_put_round_trip(runtime: Any) -> None:
    runtime.routing.update(primary="ollama:contract-fixture")
    async with _served(runtime) as client:
        models = await client.get("/v1/models")
        assert models.status == 200
        info = await models.json()
        assert info["ok"] is True
        assert isinstance(info["active"], str)
        assert isinstance(info["models"], list) and info["models"]
        for m in info["models"]:
            # ModelInfo {id, label, provider?, isCloud?}
            assert isinstance(m["id"], str) and m["id"]
            assert isinstance(m["label"], str) and m["label"]
            assert isinstance(m["is_cloud"], bool)
            assert "provider" in m

        before = await client.get("/v1/models/routing")
        assert before.status == 200
        routing_before = (await before.json())["routing"]
        assert {"primary", "fallback", "primary_pinned"} <= set(routing_before)
        # RoutingInfo {primary, fallback, primaryPinned} ← routing.{primary, fallback, primary_pinned}
        fallback = routing_before["fallback"] or "ollama:contract-fixture"

        put = await client.put("/v1/models/routing", json={"fallback": fallback})
        assert put.status == 200, await put.text()
        put_body = await put.json()
        assert put_body["ok"] is True
        assert put_body["routing"]["fallback"] == fallback

        after = await client.get("/v1/models/routing")
        routing_after = (await after.json())["routing"]
        assert routing_after["fallback"] == fallback
        # Nothing else in the routing document changed.
        changed = {k for k in routing_before if routing_before[k] != routing_after.get(k)}
        assert changed <= {"fallback"}


@pytest.mark.asyncio
async def test_health_has_ok_version_and_model(runtime: Any) -> None:
    async with _served(runtime) as client:
        response = await client.get("/health")
        assert response.status == 200
        body = await response.json()
        assert body["ok"] is True
        assert isinstance(body["version"], str) and body["version"]
        assert isinstance(body["model"], str)
        assert body["service"] == "jaeger-gateway"
