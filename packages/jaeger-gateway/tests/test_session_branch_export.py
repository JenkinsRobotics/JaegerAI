"""Session branch lineage and export parity (H49): isolated tmp store, no live Gateway."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_sessions_ext import register_session_ext_routes
from jaeger_gateway.session_branch_export import (
    BranchIdempotency,
    next_branch_title,
    render_sessions_export,
    session_lineage,
)
from jaeger_gateway.store import GatewayStore


def _app(store: GatewayStore, *, owner: bool = True, blocked: set[str] | None = None, forker=None) -> web.Application:
    app = web.Application()
    blocked = blocked or set()

    def guard(_request: web.Request, sid: str):
        return web.json_response({"ok": False, "error": "hidden"}, status=403) if sid in blocked else None

    register_session_ext_routes(
        app, store=store, is_owner_actor=lambda _r: owner, external_session_guard=guard, session_forker=forker,
    )
    return app


async def _client(app: web.Application) -> TestClient:
    client = TestClient(TestServer(app))
    await client.start_server()
    return client


def _seed(store: GatewayStore, title: str = "Plan") -> str:
    sid = store.create_session(title=title)["session_id"]
    store.append_message(sid, "user", "first question")
    store.append_message(sid, "assistant", "first answer")
    store.append_message(sid, "user", "token sk-ant-api03-" + "A" * 40)
    return sid


def test_next_branch_title_follows_lineage() -> None:
    assert next_branch_title("Plan", []) == "Plan #2"
    assert next_branch_title("Plan", ["Plan", "Plan #2", "Other #9"]) == "Plan #3"
    assert next_branch_title("Plan #3", ["Plan", "plan #4"]) == "Plan #5"
    assert next_branch_title("", []) == "Branch #2"


def test_render_jsonl_and_prompt_filter() -> None:
    sessions = [{"session_id": "s1", "title": "A", "created_at": 1.7e9,
                 "messages": [{"id": 1, "role": "user", "content": "hi", "created_at": 1.7e9},
                              {"id": 2, "role": "assistant", "content": "yo"}]}]
    full = render_sessions_export(sessions, fmt="jsonl")
    assert json.loads(full.strip())["session_id"] == "s1"
    prompts = [json.loads(line) for line in render_sessions_export(sessions, fmt="jsonl", only="prompts").splitlines()]
    assert prompts == [{"session_id": "s1", "session_title": "A", "message_id": 1,
                        "created_at": "2023-11-14T22:13:20Z", "content": "hi"}]
    md = render_sessions_export(sessions, fmt="md", only="user-prompts")
    assert md.startswith("# User prompts for A") and "~~~" not in md and "hi" in md and "yo" not in md
    assert "_No user prompts found._" in render_sessions_export([], fmt="markdown", only="user")


def test_idempotency_ttl() -> None:
    keys = BranchIdempotency(ttl_seconds=10)
    keys.put("k", "sess_1", now=100.0)
    assert keys.get("k", now=105.0) == "sess_1"
    assert keys.get("k", now=200.0) is None


def test_branch_lineage_idempotency_and_export_routes(tmp_path: Path) -> None:
    async def run() -> None:
        store = GatewayStore(tmp_path / "gw.sqlite3")
        root = _seed(store)
        client = await _client(_app(store))
        try:
            first = await client.post(f"/v1/sessions/{root}/fork", json={"idempotency_key": "k1"})
            assert first.status == 201
            child = (await first.json())["session"]
            assert child["title"] == "Plan #2" and child["metadata"]["forked_from"] == root

            retry = await client.post(f"/v1/sessions/{root}/fork", json={"idempotency_key": "k1"})
            assert retry.status == 200
            assert (await retry.json())["session"]["session_id"] == child["session_id"]

            second = await client.post(f"/v1/sessions/{root}/fork", json={"idempotency_key": "k2"})
            assert (await second.json())["session"]["title"] == "Plan #3"

            first_child_msg = store.list_messages(child["session_id"])[0]["id"]
            grand = await client.post(f"/v1/sessions/{child['session_id']}/fork", json={"message_id": first_child_msg})
            grand_row = (await grand.json())["session"]
            assert grand_row["title"] == "Plan #4"
            assert len(store.list_messages(grand_row["session_id"])) == 1

            lineage = await (await client.get(f"/v1/sessions/{grand_row['session_id']}/lineage")).json()
            assert [a["session_id"] for a in lineage["ancestors"]] == [child["session_id"], root]
            root_lineage = await (await client.get(f"/v1/sessions/{root}/lineage")).json()
            assert len(root_lineage["children"]) == 2 and root_lineage["parent"] is None
            assert (await client.get("/v1/sessions/sess_missing/lineage")).status == 404

            bad = await client.post(f"/v1/sessions/{root}/fork", json={"message_id": "x"})
            assert bad.status == 400

            one = await client.get(f"/v1/sessions/{root}/export?format=jsonl&only=prompts")
            assert one.status == 200 and one.content_type == "application/x-ndjson"
            lines = [json.loads(x) for x in (await one.text()).splitlines()]
            assert [x["content"] for x in lines][0] == "first question"
            assert "A" * 40 not in lines[1]["content"]  # redacted by default

            md = await client.get(f"/v1/sessions/{root}/export")  # unchanged default
            assert md.content_type == "text/markdown"
            assert (await client.get(f"/v1/sessions/{root}/export?format=html&only=prompts")).status == 400

            bulk = await client.get(f"/v1/sessions/export?ids={root},{child['session_id']}")
            assert bulk.status == 200
            rows = [json.loads(x) for x in (await bulk.text()).splitlines()]
            assert [r["session_id"] for r in rows] == [root, child["session_id"]]
            assert len(rows[0]["messages"]) == 3

            recent = await client.get("/v1/sessions/export?limit=2&format=md")
            assert recent.status == 200 and (await recent.text()).startswith("# Jaeger sessions export")
            assert (await client.get("/v1/sessions/export")).status == 400
            assert (await client.get("/v1/sessions/export?ids=sess_nope")).status == 404
            assert (await client.get(f"/v1/sessions/export?ids={root}&only=bogus")).status == 400
        finally:
            await client.close()

    asyncio.run(run())


def test_export_and_fork_respect_owner_and_guard(tmp_path: Path) -> None:
    async def run() -> None:
        store = GatewayStore(tmp_path / "gw.sqlite3")
        root = _seed(store)
        guest = await _client(_app(store, owner=False))
        hidden = await _client(_app(store, blocked={root}))
        try:
            assert (await guest.get(f"/v1/sessions/export?ids={root}")).status == 403
            assert (await guest.post(f"/v1/sessions/{root}/fork", json={})).status == 403
            assert (await hidden.get(f"/v1/sessions/export?ids={root}")).status == 403
            assert (await hidden.get(f"/v1/sessions/{root}/lineage")).status == 403
        finally:
            await guest.close()
            await hidden.close()

    asyncio.run(run())


def test_runtime_forker_receives_lineage_title(tmp_path: Path) -> None:
    async def run() -> None:
        store = GatewayStore(tmp_path / "gw.sqlite3")
        root = _seed(store, title="Trip")
        seen: list[dict] = []

        def forker(sid: str, **kw):
            seen.append({"sid": sid, **kw})
            new = store.create_session(title=kw["title"], metadata={"forked_from": sid})
            return {"ok": True, "session": new, "copied_messages": 0}

        client = await _client(_app(store, forker=forker))
        try:
            res = await client.post(f"/v1/sessions/{root}/fork", json={"idempotency_key": "x"})
            assert res.status == 201
            again = await client.post(f"/v1/sessions/{root}/fork", json={"idempotency_key": "x"})
            assert again.status == 200
            assert seen == [{"sid": root, "message_id": None, "title": "Trip #2"}]
            assert session_lineage(store, root)["children"][0]["title"] == "Trip #2"
        finally:
            await client.close()

    asyncio.run(run())
