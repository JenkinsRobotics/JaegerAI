#!/usr/bin/env python3
"""Isolated browser-proof host for Jaeger Studio's canonical `/v1/rpc/ws` transport.

Serves:
  - The real Vite-built Studio bundle (both `/?surface=canonical-chat` preview AND real Studio `/?ws_chat=1`)
  - A transparent WebSocket proxy to a real in-process Jaeger Gateway (`create_gateway_app`)
    running against a disposable temporary SQLite DB and uploads directory (never touching
    `~/.jaeger` or live `:8798`)
  - Strict legacy-host detector: records any legacy `/api/*` or `/events` HTTP call so
    Stage 2 proofs assert ZERO fallbacks to `/api/stop`, `/api/conversation`, `/api/permissions`, etc.
  - Deterministic test-only fault controls (`/__proof/*`) for lost-ACK mid-stream drops,
    per-session hold/release gates, targeted Stop, approval recovery, and Stage 3 optional-worker faults.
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
import time
from typing import Any

from aiohttp import ClientSession, WSMsgType, web

REPO_ROOT = Path(__file__).resolve().parents[2]
for _pkg_src in sorted((REPO_ROOT / "packages").glob("jaeger-*/src")):
    candidate = str(_pkg_src)
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

logger = logging.getLogger("jaeger.canonical_browser_proof")

# 1x1 transparent PNG so Studio's header brand mark never causes broken-image noise.
_EMPTY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _read_uploads_snapshot(uploads_dir: Path) -> tuple[list[str], list[str]]:
    names: list[str] = []
    contents: list[str] = []
    if uploads_dir.is_dir():
        for path in sorted(p for p in uploads_dir.iterdir() if p.is_file()):
            names.append(path.name)
            contents.append(path.read_text(encoding="utf-8", errors="replace"))
    return names, contents


def _make_initial_state() -> dict[str, Any]:
    return {
        "execution_count": 0,
        "dropped_ack_count": 0,
        "replayed_ack_observed": 0,
        "drop_next_submit_ack": False,
        "hold_next_turn": False,
        "model_received": None,
        "prompts_received": [],
        "legacy_http_calls": [],
        "prompt_stop_calls": [],
        "request_respond_calls": [],
    }


def _build_executor(
    store: Any,
    coordinator_box: list[Any],
    state: dict[str, Any],
    chunk1_emitted: threading.Event,
    global_release: threading.Event,
    session_releases: dict[str, threading.Event],
    approval_waiters: dict[str, tuple[threading.Event, list[str]]],
    waiters_lock: threading.Lock,
) -> Any:
    from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT

    def _release_event_for(sid: str) -> threading.Event:
        with waiters_lock:
            ev = session_releases.get(sid)
            if ev is None:
                ev = threading.Event()
                session_releases[sid] = ev
            return ev

    def execute(sid: str, prompt: str, gen: int, ev_hub: Any) -> dict[str, Any]:
        state["execution_count"] += 1
        run_ctx = ACTIVE_RUN_CONTEXT.get() or {}
        controls = run_ctx.get("client_controls") or {}
        coord = coordinator_box[0] if coordinator_box else None
        mailbox = coord.get_active_mailbox(sid) if coord is not None else None
        state["model_received"] = controls.get("model")
        state["prompts_received"].append(prompt)

        if "[APPROVE]" in prompt:
            ev_hub.publish(sid, "text.delta", {"delta": "Waiting for approval... "}, generation=gen)
            row = store.create_approval(
                sid,
                "shell",
                "Run release deploy check",
                execution_generation=gen,
            )
            aid = str(row["approval_id"])
            gate = threading.Event()
            decisions: list[str] = []
            with waiters_lock:
                approval_waiters[aid] = (gate, decisions)
            ev_hub.publish(
                sid,
                "approval.requested",
                {
                    "approval_id": aid,
                    "session_id": sid,
                    "tool_name": "shell",
                    "prompt": "Run release deploy check",
                    "command": "echo release-ok",
                    "execution_generation": gen,
                },
                generation=gen,
            )
            deadline = 20.0
            elapsed = 0.0
            while elapsed < deadline:
                if gate.wait(timeout=0.05):
                    break
                if mailbox is not None and mailbox.abort_event.is_set():
                    return {"ok": False, "verdict": "cancelled", "content": f"Stopped: {sid}"}
                elapsed += 0.05
            decision = decisions[0] if decisions else "timeout"
            final_text = f"Approved via WS: {decision}"
            ev_hub.publish(sid, "text.delta", {"delta": final_text}, generation=gen)
            return {"ok": decision in ("approved", "allow_always"), "content": final_text}

        token = "MISSING_FILE_TOKEN"
        for line in prompt.splitlines():
            if "token=" in line:
                token = line.split("token=", 1)[1].strip()
                break

        part1 = f"Part 1: {token} | "
        part2 = "Part 2: recovered-mid-stream"
        ev_hub.publish(sid, "text.delta", {"delta": part1}, generation=gen)
        chunk1_emitted.set()

        should_hold = state["hold_next_turn"] or ("[HOLD]" in prompt)
        if should_hold:
            sess_ev = _release_event_for(sid)
            per_session_hold = "[HOLD]" in prompt
            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                if mailbox is not None and mailbox.abort_event.is_set():
                    return {"ok": False, "verdict": "cancelled", "content": f"Stopped: {sid}"}
                if per_session_hold:
                    if sess_ev.wait(timeout=0.03):
                        break
                else:
                    if sess_ev.is_set() or global_release.wait(timeout=0.03):
                        break

        if mailbox is not None and mailbox.abort_event.is_set():
            return {"ok": False, "verdict": "cancelled", "content": f"Stopped: {sid}"}
        ev_hub.publish(sid, "text.delta", {"delta": part2}, generation=gen)
        return {"ok": True, "content": part1 + part2}

    return execute


def _build_ws_proxy_handler(
    gw_ws_url: str,
    state: dict[str, Any],
    chunk1_emitted: threading.Event,
) -> Any:
    async def handle_ws_proxy(request: web.Request) -> web.WebSocketResponse:
        browser_ws = web.WebSocketResponse(heartbeat=20.0)
        await browser_ws.prepare(request)
        submit_ids: set[str] = set()

        async with ClientSession() as client_http:
            async with client_http.ws_connect(gw_ws_url) as gw_ws:
                async def browser_to_gw() -> None:
                    async for msg in browser_ws:
                        if msg.type == WSMsgType.TEXT:
                            try:
                                parsed = json.loads(msg.data)
                                if isinstance(parsed, dict):
                                    method = parsed.get("method")
                                    params = parsed.get("params") if isinstance(parsed.get("params"), dict) else {}
                                    if method == "prompt.submit":
                                        req_id = parsed.get("id")
                                        if isinstance(req_id, str):
                                            submit_ids.add(req_id)
                                    elif method == "prompt.stop":
                                        state["prompt_stop_calls"].append(
                                            {
                                                "session_id": params.get("session_id"),
                                                "execution_generation": params.get("execution_generation"),
                                            }
                                        )
                                    elif method == "request.respond":
                                        payload = params.get("payload") if isinstance(params.get("payload"), dict) else {}
                                        state["request_respond_calls"].append(
                                            {
                                                "prompt_id": params.get("prompt_id"),
                                                "session_id": params.get("session_id"),
                                                "execution_generation": params.get("execution_generation"),
                                                "decision": payload.get("decision"),
                                            }
                                        )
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
                                    await asyncio.to_thread(chunk1_emitted.wait, 5.0)
                                    state["dropped_ack_count"] += 1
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

    return handle_ws_proxy


def _build_optional_supervisor(mode: str, hang_gates: list[threading.Event]) -> Any:
    """Optional Stage 3 supervisor injected into the isolated proof Gateway."""
    try:
        from jaeger_gateway.runtime_modules.subsystem_supervisor import SubsystemSpec, SubsystemSupervisor
    except ImportError:
        return None

    sup = SubsystemSupervisor()
    worker_names = ("embodiment", "autonomy", "integrations")

    def _make_start(worker_name: str) -> Any:
        def _start() -> None:
            if mode == "hung":
                gate = threading.Event()
                hang_gates.append(gate)
                gate.wait(timeout=30.0)
            elif mode == "crashed":
                raise RuntimeError(f"Injected {worker_name} startup failure")
        return _start

    for wname in worker_names:
        sup.register(
            SubsystemSpec(
                name=wname,
                start_fn=_make_start(wname),
                stop_fn=lambda: None,
                enabled=(mode != "stopped"),
                startup_timeout_s=0.15,
            )
        )
    return sup


async def run_host(dist_dir: Path, port: int, worker_fault_mode: str = "normal") -> None:
    from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
    from jaeger_gateway.contracts import CANONICAL_WS_PATH

    if not (dist_dir / "index.html").is_file():
        raise RuntimeError(f"Built Studio bundle not found at {dist_dir}/index.html")

    chunk1_emitted = threading.Event()
    global_release = threading.Event()
    session_releases: dict[str, threading.Event] = {}
    approval_waiters: dict[str, tuple[threading.Event, list[str]]] = {}
    waiters_lock = threading.Lock()
    hang_gates: list[threading.Event] = []
    state = _make_initial_state()

    def on_approval_resolved(aid: str, decision: str, _sid: str = "") -> None:
        with waiters_lock:
            entry = approval_waiters.get(aid)
        if entry is not None:
            gate, decisions = entry
            decisions.append(decision)
            gate.set()

    with tempfile.TemporaryDirectory(prefix="jaeger_canonical_browser_proof_") as tmp:
        tmp_path = Path(tmp)
        store = GatewayStore(tmp_path / "gateway.sqlite3")
        hub = SessionEventHub()
        coordinator_box: list[Any] = []
        execute = _build_executor(
            store, coordinator_box, state, chunk1_emitted, global_release, session_releases, approval_waiters, waiters_lock
        )
        coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
        coordinator_box.append(coordinator)
        supervisor = _build_optional_supervisor(worker_fault_mode, hang_gates)
        gw_kwargs: dict[str, Any] = {
            "store": store,
            "coordinator": coordinator,
            "hub": hub,
            "on_approval_resolved": on_approval_resolved,
        }
        if supervisor is not None:
            gw_kwargs["subsystem_supervisor"] = supervisor
        gw_app = create_gateway_app(**gw_kwargs)
        gw_runner = web.AppRunner(gw_app)
        await gw_runner.setup()
        gw_site = web.TCPSite(gw_runner, "127.0.0.1", 0)
        await gw_site.start()
        gw_port = int(gw_site._server.sockets[0].getsockname()[1])  # type: ignore[union-attr]
        gw_ws_url = f"ws://127.0.0.1:{gw_port}{CANONICAL_WS_PATH}"

        async def handle_health(_request: web.Request) -> web.Response:
            subsystems = supervisor.snapshot() if supervisor is not None else []
            return web.json_response(
                {"ok": True, "gateway_port": gw_port, "worker_fault_mode": worker_fault_mode, "subsystems": subsystems}
            )

        async def handle_ui_config(_request: web.Request) -> web.Response:
            return web.json_response(
                {
                    "title": "Jaeger AI",
                    "name": "Jaeger",
                    "product": "jaeger-ai",
                    "foundation_version": "1.6.1",
                    "gateway_ws_url": f"ws://127.0.0.1:{port}{CANONICAL_WS_PATH}",
                }
            )

        async def handle_arm_drop(_request: web.Request) -> web.Response:
            chunk1_emitted.clear()
            global_release.clear()
            state["drop_next_submit_ack"] = True
            state["hold_next_turn"] = True
            return web.json_response({"ok": True, "armed": True})

        async def handle_reset(_request: web.Request) -> web.Response:
            chunk1_emitted.clear()
            global_release.set()
            with waiters_lock:
                for ev in session_releases.values():
                    ev.set()
                session_releases.clear()
                for gate, _dec in approval_waiters.values():
                    gate.set()
                approval_waiters.clear()
            state.clear()
            state.update(_make_initial_state())
            return web.json_response({"ok": True, "reset": True})

        async def handle_release(request: web.Request) -> web.Response:
            sid = (request.query.get("session_id") or "").strip()
            if sid:
                with waiters_lock:
                    ev = session_releases.setdefault(sid, threading.Event())
                    ev.set()
                return web.json_response({"ok": True, "released_session": sid})
            state["hold_next_turn"] = False
            global_release.set()
            with waiters_lock:
                for ev in session_releases.values():
                    ev.set()
            return web.json_response({"ok": True, "released": True})

        async def handle_status(request: web.Request) -> web.Response:
            sid = (request.query.get("session_id") or "").strip()
            uploads_dir = tmp_path / "uploads" / sid if sid else tmp_path / "uploads"
            upload_files, upload_contents = await asyncio.to_thread(_read_uploads_snapshot, uploads_dir)
            db_msgs = await asyncio.to_thread(store.list_messages, sid) if sid else []
            subsystems = supervisor.snapshot() if supervisor is not None else []
            return web.json_response(
                {
                    "execution_count": state["execution_count"],
                    "dropped_ack_count": state["dropped_ack_count"],
                    "replayed_ack_observed": state["replayed_ack_observed"],
                    "model_received": state["model_received"],
                    "chunk1_emitted": chunk1_emitted.is_set(),
                    "legacy_http_calls": list(state["legacy_http_calls"]),
                    "prompt_stop_calls": list(state["prompt_stop_calls"]),
                    "request_respond_calls": list(state["request_respond_calls"]),
                    "subsystems": subsystems,
                    "upload_files": upload_files,
                    "upload_contents": upload_contents,
                    "db_messages": [
                        {"role": m.get("role"), "content": m.get("content"), "metadata": m.get("metadata")}
                        for m in db_msgs
                    ],
                }
            )

        async def handle_brand_icon(_request: web.Request) -> web.Response:
            return web.Response(body=_EMPTY_PNG, content_type="image/png")

        async def handle_legacy_trap(request: web.Request) -> web.Response:
            entry = f"{request.method} {request.path}"
            state["legacy_http_calls"].append(entry)
            return web.json_response({"ok": False, "error": f"Legacy host endpoint disabled: {entry}"}, status=410)

        async def handle_index(_request: web.Request) -> web.FileResponse:
            return web.FileResponse(dist_dir / "index.html")

        front_app = web.Application()
        front_app.router.add_get("/health", handle_health)
        front_app.router.add_get("/ui/config", handle_ui_config)
        front_app.router.add_get("/api/identity/app.png", handle_brand_icon)
        front_app.router.add_route("*", "/api/{tail:.*}", handle_legacy_trap)
        front_app.router.add_get("/events", handle_legacy_trap)
        front_app.router.add_post("/__proof/arm-drop-next-ack", handle_arm_drop)
        front_app.router.add_post("/__proof/reset", handle_reset)
        front_app.router.add_post("/__proof/release-turn", handle_release)
        front_app.router.add_post("/__proof/release-session", handle_release)
        front_app.router.add_get("/__proof/status", handle_status)
        front_app.router.add_get(CANONICAL_WS_PATH, _build_ws_proxy_handler(gw_ws_url, state, chunk1_emitted))
        front_app.router.add_get("/", handle_index)
        front_app.router.add_static("/assets", dist_dir / "assets")
        if (dist_dir / "sw.js").is_file():
            front_app.router.add_get("/sw.js", lambda _r: web.FileResponse(dist_dir / "sw.js"))

        front_runner = web.AppRunner(front_app)
        await front_runner.setup()
        front_site = web.TCPSite(front_runner, "127.0.0.1", port)
        await front_site.start()
        print(
            f"Canonical browser proof host ready on http://127.0.0.1:{port} "
            f"(gw={gw_port}, worker_fault_mode={worker_fault_mode})",
            flush=True,
        )

        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        try:
            await stop.wait()
        finally:
            global_release.set()
            for gate in hang_gates:
                gate.set()
            with waiters_lock:
                for ev in session_releases.values():
                    ev.set()
                for gate, _dec in approval_waiters.values():
                    gate.set()
            await front_runner.cleanup()
            coordinator.close()
            await gw_runner.cleanup()


def main() -> int:
    dist_dir = Path(os.environ.get("STUDIO_CANONICAL_DIST", "/tmp/jaeger-canonical-proof-dist"))
    port = int(os.environ.get("STUDIO_CANONICAL_PORT", "18809"))
    worker_fault_mode = (os.environ.get("STUDIO_WORKER_FAULT_MODE", "normal") or "normal").strip().lower()
    asyncio.run(run_host(dist_dir=dist_dir, port=port, worker_fault_mode=worker_fault_mode))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
