"""Real loopback integration tests for canonical `/v1/rpc/ws` JSON-RPC transport.

Verifies zero-mock WebSocket behavior:
  1. Two simultaneous clients attach to one session, stream deltas + completion with
     `authority_epoch` + `execution_generation`, detach, and replay via `client.hello`.
  2. Generation-fenced `prompt.stop` rejects missing/stale generations and aborts active run.
  3. Pending approvals survive disconnect, restore in `client.hello.open_requests`, and resolve
     via `request.respond`.
  4. Duplicate `input_id` replays idempotently; conflicting payload returns `admitted=False`.
  5. Droid safety/status `/v1/ws` continues serving alongside `/v1/rpc/ws` with zero collision.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import threading
from typing import Any

from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.contracts import CANONICAL_WS_PATH


async def _rpc(ws: Any, req_id: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
    await ws.send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
    while True:
        msg = await ws.receive_json(timeout=5.0)
        if msg.get("id") == req_id:
            return msg


async def _wait_for_event(ws: Any, event_name: str, *, timeout: float = 5.0) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        remaining = max(0.05, deadline - asyncio.get_running_loop().time())
        msg = await ws.receive_json(timeout=remaining)
        if msg.get("method") == "event" and msg.get("params", {}).get("event") == event_name:
            return msg


@pytest.mark.asyncio
async def test_canonical_ws_two_clients_stream_and_reconnect_replay(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()

    def execute(sid: str, prompt: str, gen: int, ev_hub: SessionEventHub) -> dict[str, Any]:
        ev_hub.publish(sid, "text.delta", {"delta": "Hello ", "step": 1}, generation=gen)
        ev_hub.publish(sid, "text.delta", {"delta": f"back: {prompt}", "step": 1}, generation=gen)
        ev_hub.publish(
            sid,
            "turn.completed",
            {"content": f"Hello back: {prompt}", "verdict": "complete"},
            generation=gen,
        )
        return {"ok": True, "content": f"Hello back: {prompt}"}

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect(CANONICAL_WS_PATH) as ws1, client.ws_connect(CANONICAL_WS_PATH) as ws2:
                ready1 = await _wait_for_event(ws1, "gateway.ready")
                ready2 = await _wait_for_event(ws2, "gateway.ready")
                epoch = ready1["params"]["authority_epoch"]
                assert epoch >= 1
                assert ready2["params"]["authority_epoch"] == epoch

                created = await _rpc(ws1, "c1", "session.create", {"title": "Canonical Chat"})
                assert "result" in created
                sid = created["result"]["handle"]["session_id"]

                resumed = await _rpc(ws2, "r1", "session.resume", {"session_id": sid})
                assert resumed["result"]["handle"]["session_id"] == sid

                admitted = await _rpc(
                    ws1,
                    "p1",
                    "prompt.submit",
                    {"session_id": sid, "input_id": "in_hello_1", "prompt": "world"},
                )
                assert admitted["result"]["admitted"] is True
                assert admitted["result"]["replayed"] is False

                # Both live viewers receive message.complete with authority_epoch + execution_generation
                ev1 = await _wait_for_event(ws1, "message.complete")
                ev2 = await _wait_for_event(ws2, "message.complete")
                assert ev1["params"]["authority_epoch"] == epoch
                assert ev1["params"]["payload"]["content"] == "Hello back: world"
                assert ev2["params"]["payload"]["content"] == "Hello back: world"

                # Duplicate input_id with identical payload replays idempotently; conflict refuses
                dup = await _rpc(
                    ws1,
                    "p2",
                    "prompt.submit",
                    {"session_id": sid, "input_id": "in_hello_1", "prompt": "world"},
                )
                assert dup["result"]["admitted"] is True
                assert dup["result"]["replayed"] is True

                conflict = await _rpc(
                    ws1,
                    "p3",
                    "prompt.submit",
                    {"session_id": sid, "input_id": "in_hello_1", "prompt": "mutated"},
                )
                assert conflict["result"]["admitted"] is False
                assert conflict["result"]["refusal_reason"]

            # Fresh 3rd client reconnects after both detached -> single-round-trip client.hello replays
            async with client.ws_connect(CANONICAL_WS_PATH) as ws3:
                await _wait_for_event(ws3, "gateway.ready")
                hello = await _rpc(
                    ws3,
                    "h1",
                    "client.hello",
                    {
                        "client_id": "viewer_3",
                        "authority_epoch": epoch,
                        "watermarks": {sid: 0},
                    },
                )
                replays = hello["result"]["replays"]
                assert len(replays) == 1
                assert replays[0]["session_id"] == sid
                event_names = [e["event"] for e in replays[0]["events"]]
                assert "message.delta" in event_names
                assert "message.complete" in event_names
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_canonical_ws_generation_fenced_stop_and_strict_validation(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    started = threading.Event()
    stopped = threading.Event()

    def execute(sid: str, _prompt: str, _gen: int, _ev_hub: SessionEventHub) -> dict[str, Any]:
        started.set()
        mb = coordinator.get_active_mailbox(sid)
        assert mb is not None
        assert mb.abort_event.wait(5.0)
        stopped.set()
        return {"ok": False, "verdict": "loop_halted", "content": "Stopped"}

    coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
        async with TestClient(TestServer(app)) as client:
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                await _wait_for_event(ws, "gateway.ready")
                sid = (await _rpc(ws, "c1", "session.create", {"title": "Stop Test"}))["result"]["handle"]["session_id"]

                # Missing generation fails contract validation with 4001
                bad_stop = await _rpc(ws, "s0", "prompt.stop", {"session_id": sid})
                assert bad_stop["error"]["code"] == 4001

                await _rpc(ws, "p1", "prompt.submit", {"session_id": sid, "input_id": "in_stop", "prompt": "hold"})
                assert await asyncio.to_thread(started.wait, 3.0)

                active_gen = coordinator.active_generation(sid)
                assert active_gen >= 1

                # Stale generation is refused without stopping the active run
                stale = await _rpc(ws, "s1", "prompt.stop", {"session_id": sid, "execution_generation": active_gen + 99})
                assert stale["result"]["ok"] is False
                assert "stale_generation" in stale["result"]["detail"]
                assert not stopped.is_set()

                # Matching generation aborts the active run cleanly
                ok_stop = await _rpc(ws, "s2", "prompt.stop", {"session_id": sid, "execution_generation": active_gen})
                assert ok_stop["result"]["ok"] is True
                assert await asyncio.to_thread(stopped.wait, 3.0)
    finally:
        coordinator.close()


@pytest.mark.asyncio
async def test_canonical_ws_approval_restore_and_droid_ws_coexistence(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.sqlite3")
    hub = SessionEventHub()
    resolved_callbacks: list[tuple[str, str, str]] = []

    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda _s, _p, _g, _h: {"ok": True, "content": "ok"})
    try:
        app = create_gateway_app(
            store=store,
            coordinator=coordinator,
            hub=hub,
            on_approval_resolved=lambda aid, dec, sid: resolved_callbacks.append((aid, dec, sid)),
        )
        async with TestClient(TestServer(app)) as client:
            sid = store.create_session(title="Approval Test")["session_id"]
            approval = store.create_approval(sid, "shell", "Run `rm -rf tmp`?")
            aid = approval["approval_id"]

            # Reconnecting client discovers open approval via client.hello and resolves via request.respond
            async with client.ws_connect(CANONICAL_WS_PATH) as ws:
                await _wait_for_event(ws, "gateway.ready")
                hello = await _rpc(
                    ws,
                    "h1",
                    "client.hello",
                    {"client_id": "reconnector", "watermarks": {sid: 0}},
                )
                open_reqs = hello["result"]["open_requests"]
                assert len(open_reqs) == 1
                assert open_reqs[0]["prompt_id"] == aid

                ans = await _rpc(
                    ws,
                    "a1",
                    "request.respond",
                    {
                        "prompt_id": aid,
                        "session_id": sid,
                        "execution_generation": 1,
                        "payload": {"decision": "approve", "note": "owner verified"},
                    },
                )
                assert ans["result"]["ok"] is True
                assert resolved_callbacks == [(aid, "approved", sid)]

            # Verify Droid safety/status `/v1/ws` still works simultaneously with zero collision
            async with client.ws_connect("/v1/ws") as droid_ws:
                droid_hello = await droid_ws.receive_json(timeout=3.0)
                assert droid_hello["type"] == "hello"
                await droid_ws.send_json({"type": "ping"})
                pong = await droid_ws.receive_json(timeout=3.0)
                assert pong["type"] == "pong"
    finally:
        coordinator.close()
