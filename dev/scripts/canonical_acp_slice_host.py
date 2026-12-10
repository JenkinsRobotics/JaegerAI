#!/usr/bin/env python3
"""Isolated browser-proof host for Jaeger Studio's ACP vertical slice (`@gemini` & `@codex`).

Runs a REAL `ModularGatewayRuntime(portable_core=True)` + REAL `BotRoster` + REAL `AcpAgentBridge`
against a disposable git repo and disposable SQLite store (never touching `~/.jaeger` or live `:8798`),
serving the real Vite-built Studio bundle under `/?ws_chat=1&session=sess_bot_<agent>` with a strict
legacy-HTTP detector and worktree/cancel ground-truth endpoints (`/__proof/*`).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from typing import Any

from aiohttp import ClientSession, WSMsgType, web

REPO_ROOT = Path(__file__).resolve().parents[2]
for _pkg_src in sorted((REPO_ROOT / "packages").glob("jaeger-*/src")):
    candidate = str(_pkg_src)
    if candidate not in sys.path:
        sys.path.insert(0, candidate)

logger = logging.getLogger("jaeger.acp_slice_browser_proof")

_EMPTY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
    b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
)

_FAKE_ACP_SCRIPT = r"""
import json, sys
from pathlib import Path

agent_name = sys.argv[1]
cancel_marker = Path(sys.argv[2])
sid = f"acp_{agent_name}_turn"
req_id = 3000

def send(obj):
    print(json.dumps(obj), flush=True)

def read_next():
    for raw in sys.stdin:
        raw = raw.strip()
        if raw:
            return json.loads(raw)
    return None

while True:
    msg = read_next()
    if msg is None:
        break
    method = msg.get("method")
    rid = msg.get("id")
    if method == "initialize":
        send({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1, "agentInfo": {"name": agent_name}}})
    elif method == "session/new":
        send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": sid}})
    elif method == "session/load":
        sid = msg["params"]["sessionId"]
        send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": sid}})
    elif method == "session/prompt":
        prompt = msg["params"]["prompt"][0]["text"]
        send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
            "sessionUpdate": "agent_thought_chunk",
            "content": {"type": "text", "text": f"HIDDEN_THOUGHT_{agent_name.upper()}"},
        }}})
        if "[HOLD]" in prompt:
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": f"ACP {agent_name}: streaming active turn..."},
            }}})
            while True:
                nxt = read_next()
                if nxt is None:
                    break
                if nxt.get("method") == "session/cancel":
                    cancel_marker.write_text(f"CANCELLED:{agent_name}:{sid}", encoding="utf-8")
                    send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "cancelled"}})
                    break
        else:
            send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                "sessionUpdate": "agent_message_chunk",
                "content": {"type": "text", "text": f"ACP {agent_name}: awaiting approval... "},
            }}})
            target_name = f"{agent_name}_slice.txt"
            req_id += 1
            send({"jsonrpc": "2.0", "id": req_id, "method": "session/request_permission", "params": {
                "sessionId": sid,
                "toolCall": {
                    "toolCallId": f"tc_{agent_name}",
                    "title": f"Write {target_name} inside isolated worktree",
                    "kind": "edit",
                    "rawInput": {"path": target_name},
                },
                "options": [
                    {"optionId": "allow_once", "name": "Allow once", "kind": "allow_once"},
                    {"optionId": "deny", "name": "Deny", "kind": "reject_once"},
                ],
            }})
            reply = read_next() or {}
            outcome = (reply.get("result") or {}).get("outcome") or {}
            if outcome.get("outcome") == "selected" and outcome.get("optionId") == "allow_once":
                req_id += 1
                send({"jsonrpc": "2.0", "id": req_id, "method": "fs/write_text_file", "params": {
                    "path": str(Path.cwd() / target_name),
                    "content": f"verified-{agent_name}-worktree\n",
                }})
                _ = read_next()
                send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": f"Saved {target_name} in isolated worktree."},
                }}})
            else:
                send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": {
                    "sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "Permission denied by owner."},
                }}})
            send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": "end_turn"}})
    elif method == "session/close":
        break
"""


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True, timeout=10.0)
    subprocess.run(["git", "config", "user.email", "slice@jaeger.local"], cwd=repo, check=True, timeout=5.0)
    subprocess.run(["git", "config", "user.name", "Jaeger Slice"], cwd=repo, check=True, timeout=5.0)
    (repo / "README.md").write_text("# Isolated ACP Repo\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, timeout=5.0)
    subprocess.run(["git", "commit", "-m", "initial commit"], cwd=repo, check=True, capture_output=True, timeout=10.0)


def _git_status_files(repo: Path) -> list[str]:
    proc = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=5.0,
        check=False,
    )
    return [ln.strip() for ln in (proc.stdout or "").splitlines() if ln.strip()]


def _write_fake_agent_script(path: Path) -> None:
    path.write_text(_FAKE_ACP_SCRIPT, encoding="utf-8")


def _read_text_if_present(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip() if path.is_file() else ""


def _collect_worktree_files(wt_list: list[dict[str, Any]]) -> dict[str, dict[str, str]]:
    wt_files: dict[str, dict[str, str]] = {}
    for wt in wt_list:
        wt_p = Path(wt["path"])
        found: dict[str, str] = {}
        for fname in ("gemini_slice.txt", "codex_slice.txt"):
            fp = wt_p / fname
            if fp.is_file():
                found[fname] = fp.read_text(encoding="utf-8").strip()
        wt_files[wt["thread_id"]] = found
    return wt_files


async def run_host(dist_dir: Path, port: int) -> None:
    from jaeger_gateway.contracts import CANONICAL_WS_PATH
    from jaeger_gateway.runtime import ModularGatewayRuntime

    if not (dist_dir / "index.html").is_file():
        raise RuntimeError(f"Built Studio bundle not found at {dist_dir}/index.html")

    with tempfile.TemporaryDirectory(prefix="jaeger_acp_slice_proof_") as tmp:
        tmp_path = Path(tmp)
        repo = tmp_path / "repo"
        _init_git_repo(repo)
        script = tmp_path / "fake_acp_agent.py"
        _write_fake_agent_script(script)
        cancel_markers = {
            "gemini": tmp_path / "cancel_gemini.txt",
            "codex": tmp_path / "cancel_codex.txt",
        }

        rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=repo, portable_core=True)
        rt.bot_roster.upsert(
            bot_id="gemini",
            name="Gemini",
            specialty="External ACP coding specialist (Gemini CLI)",
            backend="acp",
            acp_agent="gemini",
            use_worktree=True,
        )
        rt.bot_roster.upsert(
            bot_id="codex",
            name="Codex",
            specialty="External ACP coding specialist (pinned codex-acp adapter)",
            backend="acp",
            acp_agent="codex",
            use_worktree=True,
        )
        rt.acp_bridge._overrides["gemini"] = [sys.executable, str(script), "gemini", str(cancel_markers["gemini"])]
        rt.acp_bridge._overrides["codex"] = [sys.executable, str(script), "codex", str(cancel_markers["codex"])]

        gw_app = rt.build_app(serve_ui=False)
        gw_runner = web.AppRunner(gw_app)
        await gw_runner.setup()
        gw_site = web.TCPSite(gw_runner, "127.0.0.1", 0)
        await gw_site.start()
        gw_port = int(gw_site._server.sockets[0].getsockname()[1])  # type: ignore[union-attr]
        gw_ws_url = f"ws://127.0.0.1:{gw_port}{CANONICAL_WS_PATH}"

        state: dict[str, Any] = {
            "legacy_http_calls": [],
            "prompt_stop_calls": [],
            "request_respond_calls": [],
        }

        async def handle_health(_request: web.Request) -> web.Response:
            return web.json_response({"ok": True, "gateway_port": gw_port, "repo": str(repo)})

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

        async def handle_reset(_request: web.Request) -> web.Response:
            state["legacy_http_calls"].clear()
            state["prompt_stop_calls"].clear()
            state["request_respond_calls"].clear()
            for marker in cancel_markers.values():
                if marker.is_file():
                    marker.unlink()
            return web.json_response({"ok": True, "reset": True})

        async def handle_status(request: web.Request) -> web.Response:
            sid = (request.query.get("session_id") or "").strip()
            wt_list = rt.acp_bridge.worktrees.list_worktrees()
            wt_files = _collect_worktree_files(wt_list)
            db_msgs = rt.store.list_messages(sid, limit=50) if sid else []
            return web.json_response(
                {
                    "legacy_http_calls": list(state["legacy_http_calls"]),
                    "prompt_stop_calls": list(state["prompt_stop_calls"]),
                    "request_respond_calls": list(state["request_respond_calls"]),
                    "repo_dirty_files": _git_status_files(repo),
                    "worktrees": wt_list,
                    "worktree_files": wt_files,
                    "cancel_markers": {k: _read_text_if_present(p) for k, p in cancel_markers.items()},
                    "db_messages": db_msgs,
                }
            )

        async def handle_ws_proxy(request: web.Request) -> web.WebSocketResponse:
            browser_ws = web.WebSocketResponse(heartbeat=20.0)
            await browser_ws.prepare(request)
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
                                        if method == "prompt.stop":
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
                            if msg.type == WSMsgType.TEXT and not browser_ws.closed:
                                await browser_ws.send_str(msg.data)
                            elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                                break

                    t1 = asyncio.create_task(browser_to_gw())
                    t2 = asyncio.create_task(gw_to_browser())
                    _done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
                    for task in pending:
                        task.cancel()
                    await asyncio.gather(*pending, return_exceptions=True)
                    if not gw_ws.closed:
                        await gw_ws.close()
            if not browser_ws.closed:
                await browser_ws.close()
            return browser_ws

        async def handle_legacy_trap(request: web.Request) -> web.Response:
            state["legacy_http_calls"].append(f"{request.method} {request.path}")
            return web.json_response({"ok": False, "error": f"Legacy host route forbidden: {request.path}"}, status=410)

        async def handle_favicon(_request: web.Request) -> web.Response:
            return web.Response(body=_EMPTY_PNG, content_type="image/png")

        async def handle_index(_request: web.Request) -> web.StreamResponse:
            return web.FileResponse(dist_dir / "index.html")

        app = web.Application()
        app.router.add_get("/health", handle_health)
        app.router.add_get("/ui/config", handle_ui_config)
        app.router.add_get("/api/identity/app.png", handle_favicon)
        app.router.add_get("/brand.png", handle_favicon)
        app.router.add_get("/favicon.ico", handle_favicon)
        app.router.add_post("/__proof/reset", handle_reset)
        app.router.add_get("/__proof/status", handle_status)
        app.router.add_get(CANONICAL_WS_PATH, handle_ws_proxy)
        app.router.add_route("*", "/api/{tail:.*}", handle_legacy_trap)
        app.router.add_route("*", "/events", handle_legacy_trap)
        assets_dir = dist_dir / "assets"
        if assets_dir.is_dir():
            app.router.add_static("/assets/", assets_dir)
        app.router.add_get("/", handle_index)

        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", port)
        await site.start()
        print(f"READY http://127.0.0.1:{port} (gw={gw_port})", flush=True)

        stop_ev = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stop_ev.set)
            except NotImplementedError:
                logger.debug("Signal handlers unavailable on this event loop")
        try:
            await stop_ev.wait()
        finally:
            await runner.cleanup()
            await gw_runner.cleanup()
            rt.close()


def main() -> int:
    default_dist = Path.home() / ".cache" / "jaeger" / "ui-rebuild-mainscreen" / "dist"
    raw_dist = os.environ.get("STUDIO_DIST_DIR") or os.environ.get("STUDIO_CANONICAL_DIST") or str(default_dist)
    dist_dir = Path(raw_dist).expanduser().resolve()
    port = int(os.environ.get("STUDIO_ACP_PORT") or "18819")
    asyncio.run(run_host(dist_dir, port))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
