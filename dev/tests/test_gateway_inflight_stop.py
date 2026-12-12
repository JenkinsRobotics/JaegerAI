"""Stop a real in-flight HTTP request without releasing the stalled fixture."""

import asyncio
import json
from uuid import uuid4

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway import ModularGatewayRuntime
from jaeger_models.omlx import OmlxLocalModel

from dev.scripts.gateway_turn_timeout import stop_timed_out


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "prompt"),
    [
        ("headers", "Summarize the project."),
        ("tool", "Find the sample data."),
        ("partial", "Describe this file."),
    ],
)
async def test_inflight_stop_releases_next_request(tmp_path, monkeypatch, path, prompt):
    for key in ("JAEGER_MODEL", "JAEGER_GATEWAY_TOKEN", "OMLX_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    for key in ("ALL_OPTIONAL_WORKERS", "EMBODIMENT", "INTEGRATIONS"):
        monkeypatch.setenv("JAEGER_DISABLE_" + key, "1")
    monkeypatch.setenv("HOME", str(tmp_path))
    started, release, disconnected = asyncio.Event(), asyncio.Event(), asyncio.Event()
    calls = []

    async def provider(request):
        body = await request.json()
        calls.append(body["messages"][-1]["content"])
        assert body["stream"] is True
        if len(calls) > 1:
            frame = json.dumps({"choices": [{"delta": {"content": "Next reply"}}]})
            return web.Response(
                text=f"data: {frame}\n\ndata: [DONE]\n\n",
                content_type="text/event-stream",
            )
        peer = request.transport
        response = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        if path != "headers":
            await response.prepare(request)
            delta = (
                {"content": "Draft"}
                if path == "partial"
                else {
                    "tool_calls": [
                        {
                            "index": 0,
                            "function": {"name": "write_file", "arguments": '{"path":'},
                        }
                    ]
                }
            )
            frame = json.dumps({"choices": [{"delta": delta}]})
            await response.write(f'data: {frame}\n\ndata: {{"choices":'.encode())
        started.set()
        try:
            while not release.is_set() and not peer.is_closing():
                await asyncio.sleep(0.01)
            if peer.is_closing():
                disconnected.set()
            return response
        finally:
            if peer.is_closing():
                disconnected.set()

    server = web.Application()
    server.router.add_post("/v1/chat/completions", provider)
    async with TestServer(server) as upstream:
        runtime = ModularGatewayRuntime(
            state_dir=tmp_path / "state", workspace=tmp_path / "project"
        )
        runtime.model = OmlxLocalModel(
            "fixture", base_url=str(upstream.make_url("/")).rstrip("/"), timeout_s=8
        )
        try:
            async with TestClient(
                TestServer(runtime.build_app(serve_ui=False))
            ) as client:
                sid = runtime.store.main_chat_session()["session_id"]
                base = f"/v1/sessions/{sid}"
                rid = uuid4().hex
                try:
                    reply = await client.post(
                        base + "/runs", json={"request_id": rid, "prompt": prompt}
                    )
                    assert reply.status == 202
                    await asyncio.wait_for(started.wait(), 4)
                    queued = await client.post(
                        base + "/runs",
                        json={"prompt": "Next", "multitask_strategy": "enqueue"},
                    )
                    assert queued.status == 202
                    second = (await queued.json())["request_id"]
                    if path == "partial":
                        response = await client.post(base + "/cancel", json={})
                        assert (await response.json())["active_request_id"] == rid
                    else:
                        assert await asyncio.to_thread(
                            stop_timed_out,
                            str(client.make_url("/")).rstrip("/"),
                            sid,
                            rid,
                            {},
                            2,
                        )
                    await asyncio.wait_for(disconnected.wait(), 2)
                    async with asyncio.timeout(3):
                        while (
                            runtime.store.get_request(second)["status"] != "completed"
                        ):
                            await asyncio.sleep(0.02)
                    assert runtime.store.get_request(rid)["status"] == "interrupted"
                    rows = (
                        await (await client.get(base + "/messages?page=latest")).json()
                    )["messages"]
                    answers = [m for m in rows if m["role"] == "assistant"]
                    assert [m["metadata"]["request_id"] for m in answers] == [
                        rid,
                        second,
                    ]
                    assert [m["content"] for m in answers] == [
                        "Aborted: Stopped by owner",
                        "Next reply",
                    ]
                    assert len(calls) == 2 and calls[1].endswith("Next")
                finally:
                    release.set()
        finally:
            runtime.close()
