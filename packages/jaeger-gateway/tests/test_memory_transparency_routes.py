"""In-process route tests for /v1/memory/records* and /v1/projects/{pid}/memory-scope (P2-6)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_helpers import ACTOR_KEY
from jaeger_gateway.routes_memory_research import register_memory_research_routes
from jaeger_memory.learning import PersistentLearningStore
from jaeger_memory.store import SqliteStateMemory
from jaeger_memory.transparency import make_fact_record_id, make_learning_record_id, make_wiki_record_id
from jaeger_memory.wiki import LocalWikiStore


class _FakeBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, Any]]] = []

    def publish(self, event: str, payload: dict[str, Any]) -> None:
        self.events.append((event, payload))


class _FakeSessionStore:
    def __init__(self) -> None:
        self.messages: dict[str, list[dict[str, Any]]] = {
            "sess_alpha": [
                {"id": "turn_1", "role": "user", "content": "Remember that Jaeger runs on 127.0.0.1:33418."},
            ]
        }

    def get_messages(self, session_id: str) -> list[dict[str, Any]]:
        return list(self.messages.get(session_id, []))


def _make_app(tmp_path: Path, *, actor: str = "owner:loopback"):
    memory_store = SqliteStateMemory(tmp_path / "state.db")
    learning_store = PersistentLearningStore(tmp_path / "learning")
    wiki_store = LocalWikiStore(tmp_path / "wiki")
    bus = _FakeBus()
    session_store = _FakeSessionStore()

    @web.middleware
    async def _auth_mw(request: web.Request, handler):
        request[ACTOR_KEY] = actor
        return await handler(request)

    app = web.Application(middlewares=[_auth_mw])
    register_memory_research_routes(
        app,
        store=session_store,
        global_bus=bus,
        memory_store=memory_store,
        learning_store=learning_store,
        wiki_store=wiki_store,
    )
    return app, bus, memory_store, learning_store, wiki_store


@pytest.mark.asyncio
async def test_memory_transparency_routes_crud_why_events_and_project_scope(tmp_path: Path) -> None:
    app, bus, memory_store, learning_store, wiki_store = _make_app(tmp_path, actor="owner:loopback")
    wiki_page = wiki_store.write_page(section="notes", name="ports", content="Gateway port is 33418.")

    async with TestClient(TestServer(app)) as client:
        # Create fact via existing /v1/memory/facts -> emits memory.updated and stores provenance
        resp = await client.post(
            "/v1/memory/facts",
            json={
                "subject": "jaeger",
                "key": "port",
                "value": "33418",
                "category": "infra",
                "session_id": "sess_alpha",
                "turn_id": "turn_1",
                "reason": "Stated by owner",
            },
        )
        assert resp.status == 201
        assert any(ev == "memory.updated" and p["action"] == "saved" for ev, p in bus.events)

        # Create learning entry -> emits memory.updated
        resp = await client.post(
            "/v1/memory/learning",
            json={"scope": "learned_knowledge", "subject": "ui", "content": "Prefer concise status pills"},
        )
        assert resp.status == 201
        entry_id = (await resp.json())["entry"]["entry_id"]

        fact_id = make_fact_record_id("jaeger", "port")
        learn_id = make_learning_record_id(entry_id)
        wiki_id = make_wiki_record_id(wiki_page["path"])

        # List all unified records
        resp = await client.get("/v1/memory/records")
        assert resp.status == 200
        data = await resp.json()
        assert data["ok"] is True
        ids = {r["id"] for r in data["records"]}
        assert {fact_id, learn_id, wiki_id}.issubset(ids)

        # Explain ("why") including source turn excerpt
        resp = await client.get(f"/v1/memory/records/{fact_id}/why")
        assert resp.status == 200
        exp = (await resp.json())["explanation"]
        assert exp["reason"] == "Stated by owner"
        assert "127.0.0.1:33418" in (exp["source_excerpt"] or "")

        # Wiki path with slash works on both GET and /why
        resp = await client.get(f"/v1/memory/records/{wiki_id}/why")
        assert resp.status == 200
        assert (await resp.json())["explanation"]["origin_store"] == "wiki"

        # PATCH record updates text and scope and emits memory.updated
        resp = await client.patch(
            f"/v1/memory/records/{fact_id}",
            json={"text": "127.0.0.1:33418", "scope": "project", "project_id": "jaeger_core"},
        )
        assert resp.status == 200
        rec = (await resp.json())["record"]
        assert rec["text"] == "127.0.0.1:33418"
        assert rec["scope"] == "project"
        assert rec["project_id"] == "jaeger_core"
        assert any(ev == "memory.updated" and p["action"] == "updated" and fact_id in p["records"] for ev, p in bus.events)

        # Project memory scope GET/PUT
        resp = await client.get("/v1/projects/jaeger_core/memory-scope")
        assert resp.status == 200
        assert (await resp.json())["mode"] == "default"

        resp = await client.put("/v1/projects/jaeger_core/memory-scope", json={"mode": "project_only"})
        assert resp.status == 200
        assert (await resp.json())["mode"] == "project_only"

        resp = await client.get("/v1/memory/records?project_id=jaeger_core&respect_project_mode=true")
        assert resp.status == 200
        scoped_ids = [r["id"] for r in (await resp.json())["records"]]
        assert scoped_ids == [fact_id]

        # Citations event
        resp = await client.post(
            "/v1/memory/citations",
            json={"session_id": "sess_alpha", "turn_id": "turn_2", "records": [fact_id]},
        )
        assert resp.status == 200
        assert any(ev == "memory.cited" and p["records"] == [fact_id] for ev, p in bus.events)

        # DELETE record forgets and emits memory.updated (forgotten)
        resp = await client.delete(f"/v1/memory/records/{fact_id}")
        assert resp.status == 200
        assert (await resp.json())["deleted"] == fact_id
        assert any(ev == "memory.updated" and p["action"] == "forgotten" and fact_id in p["records"] for ev, p in bus.events)

        resp = await client.get(f"/v1/memory/records/{fact_id}")
        assert resp.status == 404


@pytest.mark.asyncio
async def test_memory_transparency_routes_require_owner_local(tmp_path: Path) -> None:
    app, _, _, _, _ = _make_app(tmp_path, actor="guest:lan")
    async with TestClient(TestServer(app)) as client:
        for method, path, kwargs in [
            ("GET", "/v1/memory/records", {}),
            ("GET", "/v1/memory/records/fact:user:k/why", {}),
            ("PATCH", "/v1/memory/records/fact:user:k", {"json": {"text": "x"}}),
            ("DELETE", "/v1/memory/records/fact:user:k", {}),
            ("GET", "/v1/projects/p1/memory-scope", {}),
            ("PUT", "/v1/projects/p1/memory-scope", {"json": {"mode": "off"}}),
        ]:
            resp = await client.request(method, path, **kwargs)
            assert resp.status == 403, f"Expected 403 for {method} {path}, got {resp.status}"
