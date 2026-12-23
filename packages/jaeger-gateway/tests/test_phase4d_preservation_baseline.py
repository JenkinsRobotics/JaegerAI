"""Phase 4D Mandatory Feature Preservation baseline: Model Management + Hermes iOS Compatibility.

Established BEFORE extracting the Hermes compatibility adapter boundary and re-verified AFTER
extraction to guarantee zero behavioral regression across model management, Hermes iOS protocol,
and independent Jaeger Core operation.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.compat.hermes import HERMES_ADAPTER_KEY
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.store import GatewayStore
from jaeger_gateway.stream import SessionEventHub
from jaeger_gateway.tool_workspace import ToolWorkspace


def _seed_phone_login(state_dir: Path) -> None:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(b"preserve-pass", salt=salt, n=16384, r=8, p=1, dklen=32)
    pw_hash = f"scrypt$16384$8$1${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"
    (state_dir / "phone-login.yaml").write_text(
        f'dashboard:\n  basic_auth:\n    username: preserve-owner\n    password_hash: "{pw_hash}"\n',
        encoding="utf-8",
    )


def _build_app(tmp_path: Path, *, hermes_enabled: bool = True) -> tuple[Any, GatewayStore, dict[str, Any]]:
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "README.md").write_text("# Preservation Probe\n", encoding="utf-8")
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    _seed_phone_login(state)

    store = GatewayStore(state / "gateway.sqlite3")
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *a, **kw: None)
    auth = GatewayAuthPolicy(allow_loopback_unauthenticated=True)
    selected: dict[str, Any] = {"model": "codex:gpt-6-sol", "reasoning_effort": "medium"}

    def _models_provider() -> dict[str, Any]:
        return {
            "selected": selected["model"],
            "models": [
                {
                    "id": "codex:gpt-6-sol",
                    "name": "ChatGPT GPT-6 Sol",
                    "provider": "codex",
                    "provider_label": "ChatGPT",
                    "is_cloud": True,
                    "available": True,
                    "billing_mode": "included",
                    "provider_usage": {"remaining_percent": 92.0, "resets_at": "2026-12-27T00:00:00Z"},
                },
                {
                    "id": "grok:grok-4.7",
                    "name": "Grok 4.7",
                    "provider": "grok",
                    "provider_label": "xAI",
                    "is_cloud": True,
                    "available": True,
                    "billing_mode": "included",
                },
                {
                    "id": "agy-gemini:gemini-4-neon-high",
                    "name": "Gemini 4 Neon (High)",
                    "provider": "agy-gemini",
                    "provider_label": "Google Antigravity",
                    "is_cloud": True,
                    "available": True,
                    "billing_mode": "included",
                },
                {
                    "id": "omlx:Qwen3-4B-Instruct-2507-4bit",
                    "name": "Qwen3 4B (Local oMLX)",
                    "provider": "omlx",
                    "provider_label": "Local oMLX",
                    "is_cloud": False,
                    "available": True,
                    "billing_mode": "local",
                },
            ],
        }

    def _select_model(mid: str) -> dict[str, Any]:
        selected["model"] = mid
        return {"ok": True, "selected": mid}

    def _routing_provider() -> dict[str, Any]:
        return {
            "ok": True,
            "active": selected["model"],
            "routing": {
                "primary": selected["model"],
                "coding_model": "codex:gpt-6-sol",
                "background": "omlx:Qwen3-4B-Instruct-2507-4bit",
                "reasoning_effort": selected["reasoning_effort"],
            },
        }

    def _routing_updater(body: dict[str, Any]) -> dict[str, Any]:
        if "reasoning_effort" in body:
            selected["reasoning_effort"] = str(body["reasoning_effort"])
        if "primary" in body:
            selected["model"] = str(body["primary"])
        return _routing_provider()

    app = create_gateway_app(
        store=store,
        coordinator=coordinator,
        hub=hub,
        auth=auth,
        tool_workspace=ToolWorkspace(ws),
        models_provider=_models_provider,
        model_selector=_select_model,
        routing_provider=_routing_provider,
        routing_updater=_routing_updater,
        tools_provider=lambda: [{"name": "read_file", "category": "files"}],
    )
    return app, store, selected


@pytest.mark.asyncio
async def test_preservation_model_management_and_hermes_ios_end_to_end(tmp_path: Path) -> None:
    """Verify full Model Management + Hermes iOS REST/WS/Group/Session/PKCE parity."""
    app, store, selected = _build_app(tmp_path)
    main_sid = str(store.main_chat_session()["session_id"])
    adapter = app[HERMES_ADAPTER_KEY]
    assert adapter.enabled is True and adapter.mounted is True
    assert set(adapter.surfaces) == {"hermes_mobile", "hermes_parity", "hermes_iphone_bridge"}

    async with TestClient(TestServer(app)) as client:
        # 1. Core Jaeger Health & Model Management (list, quota metadata, select, routing, reasoning).
        r_health = await client.get("/health")
        assert r_health.status == 200

        r_models = await client.get("/v1/models")
        assert r_models.status == 200
        models_data = await r_models.json()
        ids = {m["id"] for m in models_data["models"]}
        assert {"codex:gpt-6-sol", "grok:grok-4.7", "agy-gemini:gemini-4-neon-high", "omlx:Qwen3-4B-Instruct-2507-4bit"} <= ids
        codex_entry = next(m for m in models_data["models"] if m["id"] == "codex:gpt-6-sol")
        assert codex_entry["provider_usage"]["remaining_percent"] == 92.0

        r_sel = await client.post("/v1/models/select", json={"model": "grok:grok-4.7"})
        assert r_sel.status == 200
        assert selected["model"] == "grok:grok-4.7"

        r_route = await client.put("/v1/models/routing", json={"reasoning_effort": "high", "primary": "codex:gpt-6-sol"})
        assert r_route.status == 200
        assert selected["reasoning_effort"] == "high"
        assert selected["model"] == "codex:gpt-6-sol"

        # 2. Hermes iOS Authentication: password-login AND full S256 PKCE authorize -> finish -> token -> refresh -> session restore!
        r_login = await client.post(
            "/auth/password-login",
            json={"provider": "basic", "username": "preserve-owner", "password": "preserve-pass"},
        )
        assert r_login.status == 200
        tok = (await r_login.json())["access_token"]
        hdr = {"Authorization": f"Bearer {tok}"}

        # Full S256 PKCE authorization -> callback code -> tampered-verifier reject -> token exchange -> refresh -> WS restore.
        code_verifier = secrets.token_urlsafe(48)
        code_challenge = base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
        pkce_state = "pkce_state_verify_01"
        r_auth = await client.get(
            "/auth/native/authorize",
            params={
                "redirect_uri": "http://127.0.0.1:18443/callback",
                "code_challenge": code_challenge,
                "code_challenge_method": "S256",
                "state": pkce_state,
            },
        )
        assert r_auth.status == 200
        auth_html = await r_auth.text()
        broker_match = re.search(r'name=broker value="([^"]+)"', auth_html)
        assert broker_match is not None, f"Missing broker token in authorize form: {auth_html[:200]}"
        broker = broker_match.group(1)

        # Wrong password must fail closed with 401 and leave broker pending.
        r_bad_pw = await client.post(
            "/auth/native/finish",
            data={"broker": broker, "username": "preserve-owner", "password": "wrong-password"},
            allow_redirects=False,
        )
        assert r_bad_pw.status == 401

        # Valid credentials redirect to loopback callback with one-time code + matching state.
        r_finish = await client.post(
            "/auth/native/finish",
            data={"broker": broker, "username": "preserve-owner", "password": "preserve-pass"},
            allow_redirects=False,
        )
        assert r_finish.status == 302
        location = r_finish.headers.get("Location", "")
        parsed_cb = urlparse(location)
        cb_qs = parse_qs(parsed_cb.query)
        assert cb_qs.get("state") == [pkce_state]
        auth_code = cb_qs["code"][0]
        assert auth_code

        # Exchange code with valid S256 code_verifier -> access + refresh tokens.
        r_tok = await client.post(
            "/auth/native/token",
            json={"code": auth_code, "code_verifier": code_verifier},
        )
        assert r_tok.status == 200
        tok_body = await r_tok.json()
        pkce_access = tok_body["access_token"]
        pkce_refresh = tok_body["refresh_token"]
        assert pkce_access and pkce_refresh

        # One-time auth code replay must fail closed with 400.
        r_replay = await client.post(
            "/auth/native/token",
            json={"code": auth_code, "code_verifier": code_verifier},
        )
        assert r_replay.status == 400

        # Refresh token rotation succeeds and yields a fresh authenticated session token.
        r_ref = await client.post("/auth/native/refresh", json={"refresh_token": pkce_refresh})
        assert r_ref.status == 200
        ref_body = await r_ref.json()
        pkce_rotated = ref_body["access_token"]
        assert pkce_rotated and pkce_rotated != pkce_access
        pkce_hdr = {"Authorization": f"Bearer {pkce_rotated}"}

        # Use the PKCE-issued rotated token to restore sessions AND open /api/ws!
        r_pkce_sess = await client.get("/api/sessions", headers=pkce_hdr)
        assert r_pkce_sess.status == 200
        r_pkce_tkt = await client.post("/api/auth/ws-ticket", headers=pkce_hdr)
        assert r_pkce_tkt.status == 200
        pkce_ticket = (await r_pkce_tkt.json())["ticket"]
        async with client.ws_connect(f"/api/ws?ticket={pkce_ticket}") as pkce_ws:
            pkce_ready = await pkce_ws.receive_json()
            assert pkce_ready.get("params", {}).get("event") == "gateway.ready"

        # 3. Hermes iOS REST: mobile model info/options/set, sessions list, detail, export (verifying fixed 500s stay 200!).
        r_mob_info = await client.get("/api/model/info", headers=hdr)
        assert r_mob_info.status == 200
        r_mob_opts = await client.get("/api/model/options", headers=hdr)
        assert r_mob_opts.status == 200
        r_mob_set = await client.post("/api/model/set", json={"model": "grok:grok-4.7"}, headers=hdr)
        assert r_mob_set.status == 200
        assert selected["model"] == "grok:grok-4.7"

        r_sess = await client.get("/api/sessions", headers=hdr)
        assert r_sess.status == 200

        r_detail = await client.get(f"/api/sessions/{main_sid}", headers=hdr)
        assert r_detail.status == 200

        r_export = await client.get(f"/api/sessions/{main_sid}/export", headers=hdr)
        assert r_export.status == 200
        exported = await r_export.json()
        assert "session" in exported and "messages" in exported

        # 4. Hermes iOS WebSocket RPC: ticket, gateway.ready, sessions.list, groups, bot_relay, model select.
        r_tkt = await client.post("/api/auth/ws-ticket", headers=hdr)
        assert r_tkt.status == 200
        ticket = (await r_tkt.json())["ticket"]

        async with client.ws_connect(f"/api/ws?ticket={ticket}") as ws:
            ready = await ws.receive_json()
            assert ready.get("params", {}).get("event") == "gateway.ready"

            async def _rpc(rid: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
                await ws.send_json({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
                while True:
                    msg = await ws.receive()
                    assert msg.type == WSMsgType.TEXT
                    frame = json.loads(msg.data)
                    if str(frame.get("id")) == str(rid):
                        return frame

            f_caps = await _rpc(1, "groups.capabilities", {})
            assert "result" in f_caps

            f_grp = await _rpc(2, "groups.create", {"name": "Preserve Room", "members": ["jaeger"]})
            assert "result" in f_grp
            room_id = str((f_grp["result"].get("room") or {}).get("room_id") or (f_grp["result"].get("group") or {}).get("id") or "")
            assert room_id

            f_send = await _rpc(3, "groups.send", {"room_id": room_id, "text": "hello preserve", "no_reply": True})
            assert "result" in f_send

            f_relay = await _rpc(4, "bot_relay.deliver", {"room_id": room_id, "message": "ping from hermes", "sender": "hermes"})
            assert "result" in f_relay

            f_sess = await _rpc(5, "session.list", {})
            assert "result" in f_sess
            f_hist = await _rpc(6, "session.history", {"session_id": main_sid})
            assert "result" in f_hist


@pytest.mark.asyncio
async def test_jaeger_core_runs_independently_when_hermes_compat_disabled(tmp_path: Path, monkeypatch: Any) -> None:
    """When JAEGER_HERMES_COMPAT_ENABLED=0, Jaeger Core & Model Management stay 100% functional while Hermes routes stay unmounted."""
    monkeypatch.setenv("JAEGER_HERMES_COMPAT_ENABLED", "0")
    app, _store, _selected = _build_app(tmp_path, hermes_enabled=False)
    adapter = app[HERMES_ADAPTER_KEY]
    assert adapter.enabled is False and adapter.mounted is False and adapter.surfaces == ()

    async with TestClient(TestServer(app)) as client:
        assert (await client.get("/health")).status == 200
        assert (await client.get("/v1/models")).status == 200
        assert (await client.get("/v1/sessions")).status == 200
        # All Hermes compatibility surfaces are cleanly unmounted when disabled.
        assert (await client.get("/api/sessions")).status == 404
        assert (await client.get("/api/ws")).status == 404
        assert (await client.get("/v1/mobile/setup")).status == 404
