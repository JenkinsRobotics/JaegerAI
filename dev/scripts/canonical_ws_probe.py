#!/usr/bin/env python3
"""Headless loopback acceptance probe for Jaeger Gateway canonical `/v1/rpc/ws`.

Boots a real aiohttp Jaeger Gateway against a temporary state directory (never
touching `~/.jaeger`), opens real WebSocket clients over loopback TCP, and
verifies five end-to-end modes without mocking the wire:
  - text: two viewers stream + detach + third viewer replays via client.hello
  - stop: stale generation refused; active generation aborts in-flight run
  - approval: pending approval restores on reconnect and resolves via request.respond
  - coexistence: Droid `/v1/ws` ping/hello coexists cleanly with `/v1/rpc/ws`
  - restart: real second Gateway boot over the same SQLite DB forces snapshot & streams new epoch
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from aiohttp import ClientSession, web

REPO_ROOT = Path(__file__).resolve().parents[2]
for rel in (
    "packages/jaeger-gateway/src",
    "packages/jaeger-contracts/src",
    "packages/jaeger-events/src",
    "packages/jaeger-authority/src",
    "packages/jaeger-loop/src",
    "packages/jaeger-models/src",
    "packages/jaeger-memory/src",
    "packages/jaeger-orchestration/src",
    "packages/jaeger-reliability/src",
):
    candidate = str(REPO_ROOT / rel)
    if candidate not in sys.path:
        sys.path.insert(0, candidate)


async def _rpc(ws: Any, req_id: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
    await ws.send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
    while True:
        msg = await ws.receive_json(timeout=5.0)
        if msg.get("id") == req_id:
            return msg


async def _wait_event(ws: Any, event_name: str, *, timeout: float = 5.0) -> dict[str, Any]:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        remaining = max(0.05, deadline - asyncio.get_running_loop().time())
        msg = await ws.receive_json(timeout=remaining)
        if msg.get("method") == "event" and msg.get("params", {}).get("event") == event_name:
            return msg


async def run_probe() -> dict[str, Any]:
    from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
    from jaeger_gateway.contracts import CANONICAL_WS_PATH

    receipt: dict[str, Any] = {"ok": False, "checks": {}}
    hold_started = threading.Event()

    with tempfile.TemporaryDirectory(prefix="jaeger_canonical_probe_") as tmp:
        store = GatewayStore(Path(tmp) / "gateway.sqlite3")
        hub = SessionEventHub()
        coordinator_ref: list[RunCoordinator] = []

        def _execute(sid: str, prompt: str, gen: int, ev_hub: SessionEventHub) -> dict[str, Any]:
            if prompt == "HOLD_FOR_STOP":
                hold_started.set()
                mb = coordinator_ref[0].get_active_mailbox(sid)
                assert mb is not None
                mb.abort_event.wait(5.0)
                return {"ok": False, "verdict": "loop_halted", "content": "Stopped"}
            ev_hub.publish(sid, "text.delta", {"delta": f"echo:{prompt}"}, generation=gen)
            return {"ok": True, "content": f"echo:{prompt}"}

        coordinator = RunCoordinator(store=store, hub=hub, executor=_execute)
        coordinator_ref.append(coordinator)
        app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        sockets = site._server.sockets  # type: ignore[union-attr]
        port = int(sockets[0].getsockname()[1])
        ws_url = f"ws://127.0.0.1:{port}{CANONICAL_WS_PATH}"
        droid_url = f"ws://127.0.0.1:{port}/v1/ws"

        try:
            async with ClientSession() as http:
                # 1. Text streaming + two clients + reconnect replay
                async with http.ws_connect(ws_url) as ws1, http.ws_connect(ws_url) as ws2:
                    ready = await _wait_event(ws1, "gateway.ready")
                    await _wait_event(ws2, "gateway.ready")
                    epoch = ready["params"]["authority_epoch"]
                    sid = (await _rpc(ws1, "1", "session.create", {"title": "Probe"}))["result"]["handle"]["session_id"]
                    await _rpc(ws2, "2", "session.resume", {"session_id": sid})
                    admit = await _rpc(ws1, "3", "prompt.submit", {"session_id": sid, "input_id": "probe_1", "prompt": "ping"})
                    assert admit["result"]["admitted"] is True
                    c1 = await _wait_event(ws1, "message.complete")
                    c2 = await _wait_event(ws2, "message.complete")
                    assert c1["params"]["payload"]["content"] == "echo:ping"
                    assert c2["params"]["payload"]["content"] == "echo:ping"
                async with http.ws_connect(ws_url) as ws3:
                    await _wait_event(ws3, "gateway.ready")
                    hello = await _rpc(ws3, "4", "client.hello", {"client_id": "probe_3", "authority_epoch": epoch, "watermarks": {sid: 0}})
                    assert any(e["event"] == "message.complete" for e in hello["result"]["replays"][0]["events"])
                receipt["checks"]["text_and_reconnect"] = "pass"

                # 2. Generation-fenced stop
                async with http.ws_connect(ws_url) as ws:
                    await _wait_event(ws, "gateway.ready")
                    sid_stop = (await _rpc(ws, "5", "session.create", {"title": "StopProbe"}))["result"]["handle"]["session_id"]
                    await _rpc(ws, "6", "prompt.submit", {"session_id": sid_stop, "input_id": "probe_stop", "prompt": "HOLD_FOR_STOP"})
                    assert await asyncio.to_thread(hold_started.wait, 3.0)
                    gen = coordinator.active_generation(sid_stop)
                    stale = await _rpc(ws, "7", "prompt.stop", {"session_id": sid_stop, "execution_generation": gen + 5})
                    assert stale["result"]["ok"] is False
                    live = await _rpc(ws, "8", "prompt.stop", {"session_id": sid_stop, "execution_generation": gen})
                    assert live["result"]["ok"] is True
                    await _wait_event(ws, "message.complete")
                receipt["checks"]["generation_fenced_stop"] = "pass"

                # 3. Approval restore + resolve
                appr = store.create_approval(sid, "shell", "Probe approval?")
                async with http.ws_connect(ws_url) as ws:
                    await _wait_event(ws, "gateway.ready")
                    hello = await _rpc(ws, "9", "client.hello", {"client_id": "probe_appr", "watermarks": {sid: 0}})
                    assert any(r["prompt_id"] == appr["approval_id"] for r in hello["result"]["open_requests"])
                    resp = await _rpc(
                        ws,
                        "10",
                        "request.respond",
                        {
                            "prompt_id": appr["approval_id"],
                            "session_id": sid,
                            "execution_generation": 1,
                            "payload": {"decision": "approve"},
                        },
                    )
                    assert resp["result"]["ok"] is True
                receipt["checks"]["approval_restore_and_respond"] = "pass"

                # 4. Idempotent file/model retry + conflict detection (zero duplicate uploads)
                async with http.ws_connect(ws_url) as ws:
                    await _wait_event(ws, "gateway.ready")
                    sid_file = (await _rpc(ws, "f0", "session.create", {"title": "FileProbe"}))["result"]["handle"]["session_id"]
                    b64 = base64.b64encode(b"probe_file=ok\n").decode("ascii")
                    payload = {
                        "session_id": sid_file,
                        "input_id": "probe_file_1",
                        "prompt": "read file",
                        "attachments": [{"name": "probe.txt", "mime_type": "text/plain", "data_base64": b64}],
                        "model": "gpt-5.4-mini",
                    }
                    first_f = await _rpc(ws, "f1", "prompt.submit", payload)
                    assert first_f["result"]["admitted"] is True and first_f["result"]["replayed"] is False
                    await _wait_event(ws, "message.complete")
                    uploads_dir = Path(tmp) / "uploads" / sid_file
                    assert len(list(uploads_dir.iterdir())) == 1
                    retry_f = await _rpc(ws, "f2", "prompt.submit", payload)
                    assert retry_f["result"]["admitted"] is True and retry_f["result"]["replayed"] is True
                    assert len(list(uploads_dir.iterdir())) == 1
                    bad_model_f = await _rpc(ws, "f3", "prompt.submit", {**payload, "model": "other-model"})
                    assert bad_model_f["result"]["admitted"] is False
                    assert len(list(uploads_dir.iterdir())) == 1
                receipt["checks"]["idempotent_file_and_model_retry"] = "pass"

                # 5. Droid /v1/ws coexistence
                async with http.ws_connect(droid_url) as dws:
                    dhello = await dws.receive_json(timeout=3.0)
                    assert dhello["type"] == "hello"
                    await dws.send_json({"type": "ping"})
                    dpong = await dws.receive_json(timeout=3.0)
                    assert dpong["type"] == "pong"
                receipt["checks"]["droid_ws_coexistence"] = "pass"
        finally:
            coordinator.close()
            await runner.cleanup()

        # 5. Real Gateway restart recovery (Boot 2 over the SAME SQLite DB)
        await asyncio.sleep(0.01)
        store2 = GatewayStore(Path(tmp) / "gateway.sqlite3")
        hub2 = SessionEventHub()
        coord2 = RunCoordinator(
            store=store2,
            hub=hub2,
            executor=lambda s, p, g, h: (
                h.publish(s, "text.delta", {"delta": f"boot2:{p}"}, generation=g),
                {"ok": True, "content": f"boot2:{p}"},
            )[-1],
        )
        app2 = create_gateway_app(store=store2, coordinator=coord2, hub=hub2)
        runner2 = web.AppRunner(app2)
        await runner2.setup()
        site2 = web.TCPSite(runner2, "127.0.0.1", 0)
        await site2.start()
        port2 = int(site2._server.sockets[0].getsockname()[1])  # type: ignore[union-attr]
        ws_url2 = f"ws://127.0.0.1:{port2}{CANONICAL_WS_PATH}"
        try:
            async with ClientSession() as http2:
                async with http2.ws_connect(ws_url2) as ws_r:
                    ready2 = await _wait_event(ws_r, "gateway.ready")
                    epoch2 = ready2["params"]["authority_epoch"]
                    assert epoch2 != epoch
                    hello2 = await _rpc(
                        ws_r,
                        "11",
                        "client.hello",
                        {"client_id": "probe_restart", "authority_epoch": epoch, "watermarks": {sid: 2}},
                    )
                    assert hello2["result"]["replays"][0]["snapshot_required"] is True
                    await _rpc(ws_r, "12", "prompt.submit", {"session_id": sid, "input_id": "probe_b2", "prompt": "alive"})
                    delta2 = await _wait_event(ws_r, "message.delta")
                    assert delta2["params"]["authority_epoch"] == epoch2
                    assert delta2["params"]["payload"]["delta"] == "boot2:alive"
                    complete2 = await _wait_event(ws_r, "message.complete")
                    assert complete2["params"]["authority_epoch"] == epoch2
                    assert complete2["params"]["payload"]["content"] == "boot2:alive"
                receipt["checks"]["restart_recovery"] = "pass"
        finally:
            coord2.close()
            await runner2.cleanup()

    receipt["ok"] = True
    receipt["timestamp"] = round(time.time(), 3)
    return receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Jaeger canonical /v1/rpc/ws loopback probe.")
    parser.add_argument("--receipt", type=Path, default=None, help="Optional JSON receipt output path.")
    args = parser.parse_args(argv)
    result = asyncio.run(run_probe())
    rendered = json.dumps(result, indent=2, sort_keys=True)
    if args.receipt is not None:
        args.receipt.parent.mkdir(parents=True, exist_ok=True)
        args.receipt.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
