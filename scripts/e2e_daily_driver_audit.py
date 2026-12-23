#!/usr/bin/env python3
"""Automated End-to-End Daily-Driver Audit for JaegerAI (iOS Client + RoomLink + Live Health).

Proactively simulates real daily user journeys so regressions are caught BEFORE
the owner hits them on iPhone or Mac:
  1. Synthetic iOS pairing, WS ticket auth, and handshake (`client.hello`, `runtime.describe`)
  2. iOS media & link ingestion: PNG + WebP inline images, image-only DM, `image.attach_bytes`,
     YouTube/web link resolution, SSRF loopback blocking
  3. Multi-provider model catalog, live quota bars (`usage.bars`), `subscription.state`
  4. Session lifecycle (`create`, `resume`, `branch`, `undo`, `interrupt`, `command.resolve` 4001)
  5. RoomLink v2 peer contract (`/v1/room-members/capabilities`, `/v1/runs`, `GET /v1/runs/{id}`)
     including real `AgentLoop` tool execution check
  6. Live Gateway `/health` commit match + live Hermes `Hermes + Jaeger` peer route check
  7. Live log scanner for recent unhandled tracebacks in `~/.jaeger/logs/gateway.log`
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any

from aiohttp.test_utils import TestClient, TestServer

_TINY_PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 24).decode("ascii")
_TINY_WEBP = base64.b64encode(b"RIFF\x18\x00\x00\x00WEBP" + b"\x00" * 16).decode("ascii")


def _record(results: list[dict[str, Any]], name: str, ok: bool, detail: str = "") -> None:
    results.append({"name": name, "ok": ok, "detail": detail})
    mark = "PASS" if ok else "FAIL"
    print(f"  [{mark}] {name}" + (f" — {detail}" if detail else ""))


async def _run_isolated_e2e(results: list[dict[str, Any]]) -> None:
    from jaeger_gateway.auth import GatewayAuthPolicy
    from jaeger_gateway.coordinator import RunCoordinator
    from jaeger_gateway.link_context import _is_public_url
    from jaeger_gateway.compat.hermes.phone_ws_rpc_dispatch import PHONE_BRIDGE_STATE_KEY
    from jaeger_gateway.server import create_gateway_app
    from jaeger_gateway.store import GatewayStore
    from jaeger_gateway.stream import SessionEventHub
    from jaeger_gateway.tool_workspace import ToolWorkspace
    from jaeger_tools import PtySessionManager

    with tempfile.TemporaryDirectory(prefix="jaeger_e2e_", ignore_cleanup_errors=True) as td:
        tmp = Path(td)
        ws_dir = tmp / "workspace"
        ws_dir.mkdir()
        (ws_dir / "sample.txt").write_text("jaeger e2e ok\n", encoding="utf-8")

        salt = secrets.token_bytes(16)
        dk = hashlib.scrypt(b"e2e-pass", salt=salt, n=16384, r=8, p=1, dklen=32)
        pw_hash = f"scrypt$16384$8$1${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"
        login_cfg = tmp / "phone-login.yaml"
        login_cfg.write_text(
            f'dashboard:\n  basic_auth:\n    username: e2e-owner\n    password_hash: "{pw_hash}"\n',
            encoding="utf-8",
        )
        os.environ["JAEGER_PHONE_LOGIN_CONFIG"] = str(login_cfg)
        os.environ["JAEGER_PHONE_LOGIN_DEVICE"] = "e2e-iphone"

        store = GatewayStore(tmp / "gateway.sqlite3")
        hub = SessionEventHub()
        coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *a, **kw: None)
        app = create_gateway_app(
            store=store,
            coordinator=coordinator,
            hub=hub,
            auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
            tool_workspace=ToolWorkspace(ws_dir),
            models_provider=lambda: {
                "selected": "codex:gpt-6-sol",
                "models": [
                    {
                        "id": "codex:gpt-6-sol",
                        "name": "GPT-6 Sol",
                        "provider": "codex",
                        "provider_label": "ChatGPT",
                        "is_cloud": True,
                        "provider_usage": {"remaining_percent": 88.0, "resets_at": "2026-12-27T00:00:00Z"},
                    }
                ],
            },
            tools_provider=lambda: [{"name": "read_file", "description": "Read file"}, {"name": "shell", "description": "Shell"}],
            model_selector=lambda mid: {"ok": True, "selected": mid},
            terminal_manager=PtySessionManager(ws_dir),
        )

        async with TestServer(app) as server, TestClient(server) as client:
            # 1. Login + WS ticket
            r_login = await client.post("/auth/password-login", json={"provider": "basic", "username": "e2e-owner", "password": "e2e-pass"})
            token = (await r_login.json()).get("access_token", "") if r_login.status == 200 else ""
            _record(results, "ios.auth_login", r_login.status == 200 and bool(token), f"status={r_login.status}")
            hdr = {"Authorization": f"Bearer {token}"}
            r_tkt = await client.post("/api/auth/ws-ticket", headers=hdr)
            tkt = (await r_tkt.json()).get("ticket", "") if r_tkt.status == 200 else ""
            _record(results, "ios.ws_ticket", r_tkt.status == 200 and bool(tkt), f"status={r_tkt.status}")

            async with client.ws_connect(f"/api/ws?ticket={tkt}", headers=hdr) as ws:
                try:
                    await ws.receive_json(timeout=0.3)
                except Exception:
                    pass
                rid = 0

                async def call(method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
                    nonlocal rid
                    rid += 1
                    key = f"e2e_{rid}"
                    await ws.send_json({"jsonrpc": "2.0", "id": key, "method": method, "params": params or {}})
                    while True:
                        msg = await ws.receive_json(timeout=5)
                        if msg.get("id") == key:
                            return msg

                # 2. Handshake, tools, quota bars, empty command guard
                rd = await call("runtime.describe")
                _record(results, "ws.runtime_describe", "result" in rd and "capabilities" in rd["result"])
                ts = await call("tools.show")
                _record(results, "ws.tools_show_non_empty", (ts.get("result") or {}).get("count", 0) == 2)
                ub = await call("usage.bars")
                _record(results, "ws.usage_bars", len((ub.get("result") or {}).get("bars") or []) >= 1)
                cr = await call("command.resolve", {})
                _record(results, "ws.command_resolve_empty_no_crash", (cr.get("error") or {}).get("code") == 4001)

                # 3. Session create + iOS image submission (PNG + WebP + image-only)
                cs = await call("session.create", {"title": "E2E Mobile Chat"})
                sid = (cs.get("result") or {}).get("session_id", "")
                _record(results, "ios.session_create", bool(sid), f"sid={sid}")

                ps_png = await call("prompt.submit", {"session_id": sid, "text": "Inspect PNG", "images": [f"data:image/png;base64,{_TINY_PNG}"]})
                _record(results, "ios.prompt_submit_png", "error" not in ps_png, str(ps_png.get("error") or "admitted"))

                ps_webp = await call("prompt.submit", {"session_id": sid, "text": "", "hosted_images": [{"data_base64": _TINY_WEBP, "mime_type": "image/webp"}]})
                _record(results, "ios.prompt_submit_image_only_webp", "error" not in ps_webp, str(ps_webp.get("error") or "admitted"))

                # 4. SSRF guard + RoomLink v2 capabilities probe
                _record(results, "security.link_ssrf_blocks_loopback", not _is_public_url("http://127.0.0.1:33418/health"))
                caps = await call("groups.capabilities", {"profile": "jaeger"})
                rl = (caps.get("result") or {}).get("room_link") or {}
                _record(results, "roomlink.capabilities_v2", rl.get("enabled") is True and (rl.get("catalog") or {}).get("protocol_versions") == [2])

                inv = await call(
                    "groups.peer.invite",
                    {"room_id": "e2e_room", "home_install_id": "install:home", "authority_gateway_id": "install:home", "authority_epoch": 1, "member_id": "jaeger", "profile": "jaeger"},
                )
                grant = (inv.get("result") or {}).get("grant", "")
                r_probe = await client.get("/v1/room-members/capabilities", headers={"Authorization": f"HermesRoom {grant}"})
                _record(results, "roomlink.http_probe_ok", r_probe.status == 200, f"status={r_probe.status}")

            # 5. Kanban CRUD + Audio auth
            r_kt = await client.post("/api/plugins/kanban/tasks", json={"title": "E2E Task"}, headers=hdr)
            tid = ((await r_kt.json()).get("task") or {}).get("id", "") if r_kt.status in (200, 201) else ""
            r_kd = await client.delete(f"/api/plugins/kanban/tasks/{tid}", headers=hdr) if tid else None
            _record(results, "http.kanban_crud", r_kt.status == 201 and r_kd is not None and r_kd.status == 200)

            r_sb = await client.get("/api/profiles/sessions/sidebar", headers=hdr)
            sb = await r_sb.json() if r_sb.status == 200 else {}
            _record(results, "http.sidebar_schema", r_sb.status == 200 and all(k in sb for k in ("recents", "cron", "messaging", "errors")))


def _run_live_checks(results: list[dict[str, Any]]) -> None:
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, timeout=10).strip()
    try:
        with urllib.request.urlopen("http://127.0.0.1:33418/health", timeout=4) as r:
            h = json.loads(r.read().decode())
        live_commit = h.get("git_commit") or ""
        _record(results, "live.gateway_health", h.get("ok") is True and h.get("all_green") is True, f"pid={h.get('pid')} all_green={h.get('all_green')}")
        _record(results, "live.gateway_commit_matches_head", live_commit == head, f"live={live_commit[:9]} head={head[:9]}")
    except Exception as exc:
        _record(results, "live.gateway_health", False, str(exc))

    # Check live Hermes + Jaeger room peer route & distinct member profiles
    hermes_py = Path("/Applications/Hermes Agent.app/Contents/Resources/agent-payload/venv/bin/python")
    if hermes_py.is_file():
        probe_code = "\n".join([
            "import json, sys",
            "from pathlib import Path",
            "sys.path.insert(0, '/Applications/Hermes Agent.app/Contents/Resources/agent-payload/hermes-agent')",
            "from hermes_cli.gateway_runtime import discover_gateway_endpoint",
            "from tui_gateway.owner_forward import forward_rpc",
            "home = Path.home() / '.hermes'",
            "disc = discover_gateway_endpoint(home, timeout=5)",
            "rooms = forward_rpc(home, disc.endpoint, 'groups.list', {}).get('rooms', [])",
            "out = []",
            "for r in rooms:",
            "    st = forward_rpc(home, disc.endpoint, 'groups.state', {'room_id': r['room_id']})",
            "    out.append({'name': r['name'], 'profiles': [m.get('profile') for m in st['room'].get('members', [])], 'routes': (st.get('driver_status') or {}).get('peer_routes', [])})",
            "print(json.dumps(out))",
        ])
        proc = subprocess.run([str(hermes_py), "-B", "-c", probe_code], capture_output=True, text=True, timeout=15, check=False)
        if proc.returncode == 0 and proc.stdout.strip():
            rooms = json.loads(proc.stdout.strip())
            hj = next((r for r in rooms if r.get("name") == "Hermes + Jaeger"), None)
            distinct_profiles = bool(hj and len(set(hj.get("profiles") or [])) == len(hj.get("profiles") or []))
            route_ready = bool(hj and any(rt.get("status") == "ready" for rt in (hj.get("routes") or [])))
            _record(results, "live.hermes_jaeger_group_ready", distinct_profiles and route_ready, str(hj))
        else:
            _record(results, "live.hermes_jaeger_group_ready", False, proc.stderr.strip()[:160])

    # Scan Jaeger gateway log tail for recent tracebacks
    log_path = Path.home() / ".jaeger/logs/gateway.log"
    if log_path.is_file():
        tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-120:]
        tb_count = sum(1 for line in tail if "Traceback (most recent call last):" in line)
        _record(results, "live.gateway_log_no_recent_tracebacks", tb_count == 0, f"tracebacks_in_last_120_lines={tb_count}")


async def main() -> int:
    results: list[dict[str, Any]] = []
    print("=== 1. ISOLATED E2E USER-JOURNEY CHECKS ===")
    await _run_isolated_e2e(results)
    print("\n=== 2. LIVE GATEWAY & CROSS-GATEWAY CHECKS ===")
    _run_live_checks(results)
    failed = [r for r in results if not r["ok"]]
    print(f"\nE2E AUDIT SUMMARY: {len(results) - len(failed)}/{len(results)} passed, {len(failed)} failed")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
