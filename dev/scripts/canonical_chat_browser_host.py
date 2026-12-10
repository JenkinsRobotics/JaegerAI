#!/usr/bin/env python3
"""Isolated browser-proof host for Jaeger Studio's canonical `/v1/rpc/ws` chat surface.

Serves:
  - The real Vite-built Studio bundle (`/?surface=canonical-chat`)
  - A transparent WebSocket proxy to a real in-process Jaeger Gateway (`create_gateway_app`)
    running against a disposable temporary SQLite DB and uploads directory (never touching
    `~/.jaeger` or live `:8798`)
  - Test-only fault-injection controls (`/__proof/*`) to drop a single `prompt.submit`
    RPC acknowledgment mid-stream without modifying production Gateway code.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import signal
import sys
import tempfile
import threading
from typing import Any

from aiohttp import ClientSession, WSMsgType, web

REPO_ROOT = Path(__file__).resolve().parents[2]
for _pkg_src in sorted((REPO_ROOT / "packages").glob("jaeger-*/src")):
    candidate = str(_pkg_src)
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

logger = logging.getLogger("jaeger.canonical_browser_proof")


async def run_host(dist_dir: Path, port: int) -> None:
    from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
    from jaeger_gateway.contracts import CANONICAL_WS_PATH
    from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT

    if not (dist_dir / "index.html").is_file():
        raise RuntimeError(f"Built Studio bundle not found at {dist_dir}/index.html")

    chunk1_emitted = threading.Event()
    release_turn = threading.Event()
    state: dict[str, Any] = {
        "execution_count": 0,
        "dropped_ack_count": 0,
        "replayed_ack_observed": 0,
        "drop_next_submit_ack": False,
        "hold_next_turn": False,
        "model_received": None,
        "prompts_received": [],
    }

    with tempfile.TemporaryDirectory(prefix="jaeger_canonical_browser_proof_") as tmp:
        tmp_path = Path(tmp)
        store = GatewayStore(tmp_path / "gateway.sqlite3")
        hub = SessionEventHub()

        def execute(sid: str, prompt: str, gen: int, ev_hub: SessionEventHub) -> dict[str, Any]:
            state["execution_count"] += 1
            run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
            controls = run_ctx.get("client_controls") or {}
            state["model_received"] = controls.get("model")
            state["prompts_received"].append(prompt)

            token = "MISSING_FILE_TOKEN"
            for line in prompt.splitlines():
                if "token=" in line:
                    token = line.split("token=", 1)[1].strip()
                    break

            part1 = f"Part 1: {token} | "
            part2 = "Part 2: recovered-mid-stream"
            ev_hub.publish(sid, "text.delta", {"delta": part1}, generation=gen)
            chunk1_emitted.set()
            if state["hold_next_turn"]:
                release_turn.wait(15.0)
            ev_hub.publish(sid, "text.delta", {"delta": part2}, generation=gen)
            return {"ok": True, "content": part1 + part2}

        coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
        gw_app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)
        gw_runner = web.AppRunner(gw_app)
        await gw_runner.setup()
        gw_site = web.TCPSite(gw_runner, "127.0.0.1", 0)
        await gw_site.start()
        gw_port = int(gw_site._server.sockets[0].getsockname()[1])  # type: ignore[union-attr]
        gw_ws_url = f"ws://127.0.0.1:{gw_port}{CANONICAL_WS_PATH}"

        async def handle_health(_request: web.Request) -> web.Response:
            return web.json_response({"ok": True, "gateway_port": gw_port})

        async def handle_arm_drop(_request: web.Request) -> web.Response:
            chunk1_emitted.clear()
            release_turn.clear()
            state["drop_next_submit_ack"] = True
            state["hold_next_turn"] = True
            return web.json_response({"ok": True, "armed": True})

        async def handle_reset(_request: web.Request) -> web.Response:
            chunk1_emitted.clear()
            release_turn.set()
            state["execution_count"] = 0
            state["dropped_ack_count"] = 0
            state["replayed_ack_observed"] = 0
            state["drop_next_submit_ack"] = False
            state["hold_next_turn"] = False
            state["model_received"] = None
            state["prompts_received"] = []
            return web.json_response({"ok": True, "reset": True})

        async def handle_release(_request: web.Request) -> web.Response:
            state["hold_next_turn"] = False
            release_turn.set()
            return web.json_response({"ok": True, "released": True})

        def _read_uploads_snapshot(uploads_dir: Path) -> tuple[list[str], list[str]]:
            names: list[str] = []
            contents: list[str] = []
            if uploads_dir.is_dir():
                for path in sorted(p for p in uploads_dir.iterdir() if p.is_file()):
                    names.append(path.name)
                    contents.append(path.read_text(encoding="utf-8", errors="replace"))
            return names, contents

        async def handle_status(request: web.Request) -> web.Response:
            sid = (request.query.get("session_id") or "").strip()
            uploads_dir = tmp_path / "uploads" / sid if sid else tmp_path / "uploads"
            upload_files, upload_contents = await asyncio.to_thread(_read_uploads_snapshot, uploads_dir)
            db_msgs = await asyncio.to_thread(store.list_messages, sid) if sid else []
            return web.json_response(
                {
                    "execution_count": state["execution_count"],
                    "dropped_ack_count": state["dropped_ack_count"],
                    "replayed_ack_observed": state["replayed_ack_observed"],
                    "model_received": state["model_received"],
                    "chunk1_emitted": chunk1_emitted.is_set(),
                    "upload_files": upload_files,
                    "upload_contents": upload_contents,
                    "db_messages": [
                        {"role": m.get("role"), "content": m.get("content"), "metadata": m.get("metadata")}
                        for m in db_msgs
                    ],
                }
            )

        async def handle_ws_proxy(request: web.Request) -> web.WebSocketResponse:
            browser_ws = web.WebSocketResponse(heartbeat=20.0)
            await browser_ws.prepare(request)
            submit_ids: set[str] = set()
            drop_triggered = asyncio.Event()

            async with ClientSession() as client_http:
                async with client_http.ws_connect(gw_ws_url) as gw_ws:
                    async def browser_to_gw() -> None:
                        async for msg in browser_ws:
                            if msg.type == WSMsgType.TEXT:
                                try:
                                    parsed = json.loads(msg.data)
                                    if isinstance(parsed, dict) and parsed.get("method") == "prompt.submit":
                                        req_id = parsed.get("id")
                                        if isinstance(req_id, str):
                                            submit_ids.add(req_id)
                                except ValueError:
                                    logger.debug("Non-JSON browser frame forwarded verbatim")
                                await gw_ws.send_str(msg.data)
                            elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                                break

                    async def gw_to_browser() -> None:
                        async for msg in gw_ws:
                            if msg.type == WSMsgType.TEXT:
                                parsed: Any = None
                                try:
                                    parsed = json.loads(msg.data)
                                except ValueError:
                                    parsed = None
                                if isinstance(parsed, dict) and parsed.get("id") in submit_ids:
                                    res = parsed.get("result")
                                    if isinstance(res, dict) and res.get("replayed") is True:
                                        state["replayed_ack_observed"] += 1
                                    if state["drop_next_submit_ack"]:
                                        state["drop_next_submit_ack"] = False
                                        # Ensure chunk 1 has been emitted before severing the socket mid-stream
                                        await asyncio.to_thread(chunk1_emitted.wait, 5.0)
                                        state["dropped_ack_count"] += 1
                                        drop_triggered.set()
                                        await browser_ws.close(code=1011, message=b"simulated_lost_ack")
                                        return
                                if not browser_ws.closed:
                                    await browser_ws.send_str(msg.data)
                            elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                                break

                    t_up = asyncio.create_task(browser_to_gw())
                    t_down = asyncio.create_task(gw_to_browser())
                    _done, pending = await asyncio.wait({t_up, t_down}, return_when=asyncio.FIRST_COMPLETED)
                    for task in pending:
                        task.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)
                    if not gw_ws.closed:
                        await gw_ws.close()
            if not browser_ws.closed:
                await browser_ws.close()
            return browser_ws

        async def handle_index(_request: web.Request) -> web.FileResponse:
            return web.FileResponse(dist_dir / "index.html")

        front_app = web.Application()
        front_app.router.add_get("/health", handle_health)
        front_app.router.add_post("/__proof/arm-drop-next-ack", handle_arm_drop)
        front_app.router.add_post("/__proof/reset", handle_reset)
        front_app.router.add_post("/__proof/release-turn", handle_release)
        front_app.router.add_get("/__proof/status", handle_status)
        front_app.router.add_get(CANONICAL_WS_PATH, handle_ws_proxy)
        front_app.router.add_get("/", handle_index)
        front_app.router.add_static("/assets", dist_dir / "assets")
        if (dist_dir / "sw.js").is_file():
            front_app.router.add_get("/sw.js", lambda _r: web.FileResponse(dist_dir / "sw.js"))

        front_runner = web.AppRunner(front_app)
        await front_runner.setup()
        front_site = web.TCPSite(front_runner, "127.0.0.1", port)
        await front_site.start()
        print(f"Canonical browser proof host ready on http://127.0.0.1:{port} (gw={gw_port})", flush=True)

        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        try:
            await stop.wait()
        finally:
            release_turn.set()
            await front_runner.cleanup()
            coordinator.close()
            await gw_runner.cleanup()


def main() -> int:
    dist_dir = Path(os.environ.get("STUDIO_CANONICAL_DIST", "/tmp/jaeger-canonical-proof-dist"))
    port = int(os.environ.get("STUDIO_CANONICAL_PORT", "18809"))
    asyncio.run(run_host(dist_dir=dist_dir, port=port))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
