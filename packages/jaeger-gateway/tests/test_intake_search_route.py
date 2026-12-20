"""``/v1/intake/search``: local-owner-only, cited knowledge search over the intake index.

Everything here runs against a synthetic intake store under ``tmp_path``; no
source is opened, no model is reached (the lexical path needs none) and nothing
leaves the loopback test server.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_helpers import ACTOR_KEY
from jaeger_gateway.routes_intake import register_intake_routes
from jaeger_memory.intake import IntakeStore, KnowledgeIndex
from jaeger_memory.intake.index import resolve_link
from jaeger_memory.intake.readers.base import make_item


def _app(*, index: KnowledgeIndex | None = None, store: IntakeStore | None = None, actor: str = "owner:loopback") -> web.Application:
    @web.middleware
    async def actor_middleware(request: web.Request, handler):  # noqa: ANN001 - aiohttp handler signature
        request[ACTOR_KEY] = actor
        return await handler(request)

    app = web.Application(middlewares=[actor_middleware])
    register_intake_routes(app, intake_store=store, knowledge_index=index)
    return app


def _fixture_index(root: Path) -> tuple[IntakeStore, KnowledgeIndex, Path]:
    brief = root / "brief.md"
    brief.write_text("The gimbal motors need a torque check before Friday.", encoding="utf-8")
    store = IntakeStore(root / "intake" / "intake.sqlite3")
    store.commit_items(
        cursor={"n": 2},
        source="notes",
        lane="backfill",
        items=[
            make_item(source="notes", source_id="note-1", title="Droid parts", text="Jonathan said the droid parts ship on Monday.",
                      ts=1_700_000_000, link="notes://note/note-1"),
            make_item(source="documents", source_id="brief.md", title="brief.md", text="The gimbal motors need a torque check before Friday.",
                      ts=1_700_200_000, link=brief.as_uri()),
        ],
    )
    return store, KnowledgeIndex(store), brief


def test_owner_search_returns_ranked_cited_results_with_working_links(tmp_path: Path) -> None:
    _store, index, brief = _fixture_index(tmp_path)

    async def scenario() -> None:
        async with TestClient(TestServer(_app(index=index))) as client:
            response = await client.get("/v1/intake/search", params={"query": "gimbal"})
            assert response.status == 200
            body = await response.json()
            assert body["ok"] is True and body["mode"] == "lexical" and body["query"] == "gimbal"
            assert [hit["source"] for hit in body["results"]] == ["documents"], "only the file mentions the gimbal"
            hit = body["results"][0]
            assert hit["rank"] == 1 and hit["date"] == "2023-11-17" and hit["snippet"]
            assert hit["link"] == brief.as_uri() and resolve_link(hit["link"])["exists"] is True, "the link points at the real file"
            assert body["citations"] == [f"1. [brief.md]({brief.as_uri()}) — documents, 2023-11-17"]

            posted = await client.post("/v1/intake/search", json={"query": "droid parts", "sources": "notes", "limit": 5})
            assert posted.status == 200
            body = await posted.json()
            assert body["ok"] is True and [hit["source"] for hit in body["results"]] == ["notes"]
            assert body["citations"][0].startswith("1. [Droid parts](notes://note/note-1) — notes, ")

    asyncio.run(scenario())


def test_search_is_refused_outside_the_local_owner(tmp_path: Path) -> None:
    _store, index, _brief = _fixture_index(tmp_path)

    async def scenario() -> None:
        async with TestClient(TestServer(_app(index=index, actor="user:remote"))) as client:
            response = await client.get("/v1/intake/search", params={"query": "gimbal"})
            assert response.status == 403
            body = await response.json()
            assert body == {"ok": False, "error": "Knowledge search is available to the local owner only."}

    asyncio.run(scenario())


def test_bad_search_requests_are_rejected(tmp_path: Path) -> None:
    _store, index, _brief = _fixture_index(tmp_path)

    async def scenario() -> None:
        async with TestClient(TestServer(_app(index=index))) as client:
            missing = await client.get("/v1/intake/search")
            assert missing.status == 400 and (await missing.json())["error"] == "query required"
            bad_limit = await client.get("/v1/intake/search", params={"query": "gimbal", "limit": "many"})
            assert bad_limit.status == 400 and (await bad_limit.json())["error"] == "limit must be an integer"
            bad_body = await client.post("/v1/intake/search", data="not json", headers={"Content-Type": "application/json"})
            assert bad_body.status == 400

    asyncio.run(scenario())


def test_registering_the_route_opens_no_store_and_the_index_is_built_lazily(tmp_path: Path, monkeypatch) -> None:
    import jaeger_memory.intake as intake_package

    def boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("the intake store must not be opened while the Gateway starts")

    monkeypatch.setattr(intake_package, "IntakeStore", boom)
    app = _app()  # the server.py wiring: no store, no index handed in
    assert any("/v1/intake/search" in str(resource.canonical) for resource in app.router.resources())

    # With a store handed in but no index, the index is built on the first search, not at registration.
    store = IntakeStore(tmp_path / "intake" / "intake.sqlite3")
    store.commit_items(cursor={"n": 1}, source="notes", lane="backfill", items=[
        make_item(source="notes", source_id="note-9", title="Late", text="late fixture note", ts=1_700_000_000, link="notes://note/note-9"),
    ])

    async def scenario() -> None:
        async with TestClient(TestServer(_app(store=store))) as client:
            response = await client.get("/v1/intake/search", params={"query": "late fixture"})
            assert response.status == 200
            body = await response.json()
            assert body["ok"] is True and [hit["source_id" if False else "source"] for hit in body["results"]] == ["notes"]

    asyncio.run(scenario())
