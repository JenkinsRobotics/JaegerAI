"""Focused tests for H14 OpenAI-compatible API server (/v1/chat/completions, /v1/responses, /v1/runs)."""

from __future__ import annotations

from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import ModularGatewayRuntime
from jaeger_models import ReplayModel


@pytest.mark.asyncio
async def test_openai_responses_crud_chaining_and_streaming(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.model = ReplayModel(
        [
            {"content": "First response"},
            {"content": "Chained response"},
            {"content": "Ephemeral response"},
            {"content": "Streamed response text"},
        ],
        model_id="local/test",
    )
    try:
        app = rt.build_app(serve_ui=False)
        async with TestClient(TestServer(app)) as client:
            custom = await client.post("/v1/sessions", json={"title": "API Thread"})
            assert custom.status == 201
            custom_sid = (await custom.json())["session"]["session_id"]

            # 1. Create stored response targeting explicit session
            r1 = await client.post(
                "/v1/responses",
                json={
                    "model": "jaeger",
                    "session_id": custom_sid,
                    "instructions": "Be concise.",
                    "input": "Hello world",
                    "metadata": {"source": "test"},
                },
            )
            assert r1.status == 200
            d1 = await r1.json()
            assert d1["id"].startswith("resp_")
            assert d1["object"] == "response"
            assert d1["status"] == "completed"
            assert d1["session_id"] == custom_sid
            assert d1["output_text"] == "First response"
            assert d1["output"][0]["content"][0]["text"] == "First response"
            assert d1["metadata"] == {"source": "test"}

            # 2. GET /v1/responses/{id} and list
            g1 = await client.get(f"/v1/responses/{d1['id']}")
            assert g1.status == 200
            assert (await g1.json())["output_text"] == "First response"

            lst = await client.get(f"/v1/responses?session_id={custom_sid}")
            assert lst.status == 200
            lst_json = await lst.json()
            assert lst_json["count"] == 1
            assert lst_json["data"][0]["id"] == d1["id"]

            # 3. Chain with previous_response_id (inherits custom_sid automatically) + list input
            r2 = await client.post(
                "/v1/responses",
                json={
                    "model": "jaeger",
                    "previous_response_id": d1["id"],
                    "input": [{"role": "user", "content": [{"type": "input_text", "text": "Follow up"}]}],
                },
            )
            assert r2.status == 200
            d2 = await r2.json()
            assert d2["previous_response_id"] == d1["id"]
            assert d2["session_id"] == custom_sid
            assert d2["output_text"] == "Chained response"

            # 4. Unknown previous_response_id -> 404
            bad_prev = await client.post(
                "/v1/responses",
                json={"model": "jaeger", "previous_response_id": "resp_doesnotexist", "input": "Hi"},
            )
            assert bad_prev.status == 404

            # 5. store=False does not persist
            r3 = await client.post(
                "/v1/responses",
                json={"model": "jaeger", "input": "No store", "store": False},
            )
            assert r3.status == 200
            d3 = await r3.json()
            assert d3["output_text"] == "Ephemeral response"
            assert (await client.get(f"/v1/responses/{d3['id']}")).status == 404

            # 6. Streaming SSE emits canonical Responses events
            r4 = await client.post(
                "/v1/responses",
                json={"model": "jaeger", "input": "Stream it", "stream": True},
            )
            assert r4.status == 200
            assert "text/event-stream" in r4.headers.get("Content-Type", "")
            sse = await r4.text()
            for ev in (
                "event: response.created",
                "event: response.in_progress",
                "event: response.output_item.added",
                "event: response.content_part.added",
                "event: response.output_text.delta",
                "event: response.output_text.done",
                "event: response.output_item.done",
                "event: response.completed",
                "data: [DONE]",
            ):
                assert ev in sse, f"missing SSE event: {ev}"
            assert "Streamed response text" in sse

            # 7. DELETE /v1/responses/{id}
            del_r = await client.delete(f"/v1/responses/{d1['id']}")
            assert del_r.status == 200
            assert await del_r.json() == {"id": d1["id"], "object": "response.deleted", "deleted": True}
            assert (await client.get(f"/v1/responses/{d1['id']}")).status == 404
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_top_level_runs_api_and_chat_completions_usage(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.model = ReplayModel(
        [
            {"content": "Sync run reply"},
            {"content": "Queued run reply"},
            {"content": "Chat with system"},
        ],
        model_id="local/test",
    )
    try:
        app = rt.build_app(serve_ui=False)
        async with TestClient(TestServer(app)) as client:
            # 1. POST /v1/runs with wait=True
            r_sync = await client.post(
                "/v1/runs",
                json={"prompt": "Run now", "wait": True, "request_id": "run_sync_01"},
            )
            assert r_sync.status == 200
            d_sync = await r_sync.json()
            assert d_sync["ok"] is True
            assert d_sync["run_id"] == "run_sync_01"
            assert d_sync["result"]["content"] == "Sync run reply"

            # 2. GET /v1/runs/{run_id} and GET /v1/runs
            g_sync = await client.get("/v1/runs/run_sync_01")
            assert g_sync.status == 200
            assert (await g_sync.json())["run_id"] == "run_sync_01"
            assert (await client.get("/v1/runs/run_missing")).status == 404

            lst = await client.get("/v1/runs?limit=10")
            assert lst.status == 200
            lst_json = await lst.json()
            assert any(item["run_id"] == "run_sync_01" for item in lst_json["runs"])

            # 3. POST /v1/runs async (202) and cancel on settled run (no error)
            r_async = await client.post("/v1/runs", json={"input": "Run async", "request_id": "run_async_02"})
            assert r_async.status == 202
            d_async = await r_async.json()
            assert d_async["run_id"] == "run_async_02"
            assert d_async["status"] == "queued"

            c_res = await client.post("/v1/runs/run_sync_01/cancel")
            assert c_res.status == 200
            assert (await c_res.json())["ok"] is True

            # 4. POST /v1/chat/completions with system message + usage field
            r_chat = await client.post(
                "/v1/chat/completions",
                json={
                    "model": "jaeger",
                    "messages": [
                        {"role": "system", "content": "Reply briefly."},
                        {"role": "user", "content": "Hello"},
                    ],
                },
            )
            assert r_chat.status == 200
            c_json = await r_chat.json()
            assert c_json["choices"][0]["message"]["content"] == "Chat with system"
            assert "usage" in c_json and "total_tokens" in c_json["usage"]
    finally:
        rt.close()
