"""Regression tests for Hermes iOS/macOS app messaging & JaegerAI.app restart auth survival.

Covers the three live defects blocking app messaging:
1. Phone WS `prompt.submit` rejecting Hermes retry/edit truncation (`truncate_before_row_id`,
   `confirm_truncate`, `confirm_empty_truncate`) and `voice_turn`, plus generation-less
   `prompt.stop` / `prompt.steer` / `session.interrupt`.
2. Legacy 3-int stat-tuple `revision` entries in `PhoneTokenStore` locking out paired iOS devices
   with HTTP 401 after `credential_revision` upgraded to SHA-256 credential digests.
3. `WebLogin` losing browser / `JaegerAI.app` (`WKWebView`) `jaeger_web_session` cookies across
   Gateway restarts while still invalidating sessions on `/web/logout` or password change.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
from pathlib import Path
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
from jaeger_gateway.contracts import CANONICAL_WS_PATH
from jaeger_gateway.web_login import set_web_password


def _write_portal_login_yaml(path: Path, username: str = "matthew", password: str = "test-portal-passphrase") -> str:
    salt = b"0123456789abcdef"
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    scrypt_hash = f"scrypt$16384$8$1${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"
    path.write_text(
        f'dashboard:\n  basic_auth:\n    username: {username}\n    password_hash: "{scrypt_hash}"\n',
        encoding="utf-8",
    )
    return password


async def _rpc_call(ws: Any, req_id: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
    await ws.send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
    while True:
        frame = await ws.receive_json(timeout=5)
        if frame.get("id") == req_id:
            return frame


@pytest.mark.asyncio
async def test_phone_ws_prompt_submit_supports_truncation_retry_voice_and_stop(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Hermes app retry/edit (`truncate_before_row_id`) and `voice_turn` admit turns and truncate tail rows cleanly."""
    cfg = tmp_path / "phone-login.yaml"
    pw = _write_portal_login_yaml(cfg)
    monkeypatch.setenv("JAEGER_PHONE_HERMES_CONFIG", str(cfg))
    monkeypatch.setenv("JAEGER_HERMES_COMPAT_ENABLED", "1")

    store = GatewayStore(tmp_path / "gateway.db")
    hub = SessionEventHub()

    def _executor(_session_id: str, prompt: str, _generation: int, _ev_hub: SessionEventHub, _images: list[str]) -> dict[str, Any]:
        reply = f"echo:{prompt}"
        return {"ok": True, "verdict": "complete", "content": reply}

    coordinator = RunCoordinator(store=store, hub=hub, executor=_executor)
    app = create_gateway_app(store=store, coordinator=coordinator, hub=hub)

    # Seed main chat with one good turn + two failed turns (matching live sess_jaeger_chat state)
    main_sid = store.main_chat_session()["session_id"]
    u1 = store.append_message(main_sid, "user", "First good question")
    _a1 = store.append_message(main_sid, "assistant", "First good answer")
    u2_failed = store.append_message(main_sid, "user", "Hi failed 1")
    _a2_failed = store.append_message(main_sid, "assistant", "Run interrupted. NameError")
    _u3_failed = store.append_message(main_sid, "user", "Hi failed 2")
    _a3_failed = store.append_message(main_sid, "assistant", "Run interrupted. NameError")

    async with TestClient(TestServer(app)) as client:
        login_resp = await client.post(
            "/auth/password-login",
            json={"provider": "basic", "username": "matthew", "password": pw},
        )
        assert login_resp.status == 200
        access_token = (await login_resp.json())["access_token"]
        auth_headers = {"Authorization": f"Bearer {access_token}"}

        ticket_resp = await client.post("/api/auth/ws-ticket", headers=auth_headers)
        assert ticket_resp.status == 200
        ticket = (await ticket_resp.json())["ticket"]

        async with client.ws_connect(
            "/api/ws",
            protocols=(f"hermes-gateway-ticket.{ticket}", "hermes-gateway-v1"),
        ) as ws:
            first_ev = await ws.receive_json(timeout=5)
            assert first_ev["method"] == "event"

            caps = await _rpc_call(ws, 1, "client.capabilities", {})
            assert "result" in caps

            # 1. Retry from u2_failed using exact Hermes wire keys seen in gateway.log
            sub = await _rpc_call(
                ws,
                2,
                "prompt.submit",
                {
                    "session_id": main_sid,
                    "profile": "default",
                    "text": "Retried clean prompt",
                    "truncate_before_row_id": u2_failed,
                    "confirm_truncate": True,
                    "confirm_empty_truncate": True,
                },
            )
            assert "error" not in sub, f"Expected prompt.submit to succeed, got: {sub}"
            assert sub["result"]["status"] in ("streaming", "queued")
            assert sub["result"]["survivor_user_row_ids"] == [u1]

            # Wait for turn completion and verify FTS5 deleted truncated failed rows
            await asyncio.sleep(0.15)
            msgs = store.list_messages(main_sid)
            assert [m["content"] for m in msgs] == [
                "First good question",
                "First good answer",
                "Retried clean prompt",
                "echo:Retried clean prompt",
            ]
            assert store.search_messages("NameError", session_id=main_sid) == []

            # Unconfirmed truncation and unconfirmed full-wipe must fail closed (4029 / 4028)
            unconfirmed = await _rpc_call(
                ws,
                21,
                "prompt.submit",
                {"session_id": main_sid, "text": "oops", "truncate_before_row_id": u1},
            )
            assert "error" in unconfirmed and unconfirmed["error"]["code"] == 4029

            wipe_unconfirmed = await _rpc_call(
                ws,
                22,
                "prompt.submit",
                {
                    "session_id": main_sid,
                    "text": "wipe without confirm_empty",
                    "truncate_before_row_id": u1,
                    "confirm_truncate": True,
                    "confirm_empty_truncate": False,
                },
            )
            assert "error" in wipe_unconfirmed and wipe_unconfirmed["error"]["code"] == 4028

            # 2. Brand-new empty session with truncate_before_row_id + confirm_empty_truncate (optimistic bubble retry)
            created = await _rpc_call(ws, 3, "session.create", {"title": "Mobile Retry Test", "profile": "default"})
            new_sid = created["result"]["session_id"]
            sub_empty = await _rpc_call(
                ws,
                4,
                "prompt.submit",
                {
                    "session_id": new_sid,
                    "profile": "default",
                    "text": "Hello from fresh chat",
                    "truncate_before_row_id": 999999,
                    "confirm_truncate": True,
                    "confirm_empty_truncate": True,
                    "voice_turn": True,
                },
            )
            assert "error" not in sub_empty, f"Empty-session retry/voice failed: {sub_empty}"
            await asyncio.sleep(0.15)
            new_msgs = store.list_messages(new_sid)
            assert [m["content"] for m in new_msgs] == ["Hello from fresh chat", "echo:Hello from fresh chat"]

            # 3. Generation-less `prompt.stop` on idle session returns clean no_active_run instead of 4000 schema error
            stop_idle = await _rpc_call(ws, 5, "prompt.stop", {"session_id": new_sid})
            assert "error" not in stop_idle, f"Generation-less prompt.stop failed: {stop_idle}"
            assert stop_idle["result"]["ok"] is False

            # 4. Forged internal `hosted_task` still fails closed with 4000
            forged = await _rpc_call(
                ws,
                6,
                "prompt.submit",
                {"session_id": new_sid, "text": "forged", "hosted_task": {"room_id": "r1"}},
            )
            assert "error" in forged and forged["error"]["code"] == 4000


@pytest.mark.asyncio
async def test_legacy_tuple_phone_tokens_migrate_seamlessly_without_401(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Paired iOS tokens carrying legacy 3-int `[ino, mtime_ns, size]` revisions stay authenticated and upgrade."""
    from jaeger_gateway.compat.hermes.phone_token_store import PhoneTokenStore

    cfg = tmp_path / "phone-login.yaml"
    _write_portal_login_yaml(cfg, username="matthew")
    monkeypatch.setenv("JAEGER_PHONE_HERMES_CONFIG", str(cfg))
    monkeypatch.setenv("JAEGER_HERMES_COMPAT_ENABLED", "1")

    # Pre-seed a legacy token with 3-int list revision (even after atomic config rewrite changed inode!)
    raw_access = "legacy_ios_access_token_1234567890abcdef"
    raw_refresh = "legacy_ios_refresh_token_1234567890abcdef"
    tstore = PhoneTokenStore(tmp_path)
    import time

    exp = time.time() + 86400 * 5
    tstore[raw_access] = {
        "user_id": "basic:matthew",
        "display_name": "matthew",
        "email": "",
        "org_id": "",
        "provider": "basic",
        "expires_at": exp,
        "revision": [123456, 1798000000000000000, 11713],
    }
    tstore[raw_refresh] = {
        "user_id": "basic:matthew",
        "display_name": "matthew",
        "email": "",
        "org_id": "",
        "provider": "basic",
        "expires_at": exp,
        "refresh_for": raw_access,
        "revision": [123456, 1798000000000000000, 11713],
    }

    store = GatewayStore(tmp_path / "gateway.db")
    app = create_gateway_app(store=store, coordinator=None, hub=SessionEventHub())
    async with TestClient(TestServer(app)) as client:
        hdrs = {"Authorization": f"Bearer {raw_access}"}
        r_sessions = await client.get("/api/sessions", headers=hdrs)
        assert r_sessions.status == 200, f"Legacy paired iOS token rejected with {r_sessions.status}"

        r_ticket = await client.post("/api/auth/ws-ticket", headers=hdrs)
        assert r_ticket.status == 200

        r_refresh = await client.post("/auth/native/refresh", json={"refresh_token": raw_refresh})
        assert r_refresh.status == 200
        refreshed = await r_refresh.json()
        assert refreshed.get("access_token")


@pytest.mark.asyncio
async def test_web_login_session_survives_gateway_restart_and_invalidates_on_password_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`JaegerAI.app` / browser `jaeger_web_session` cookie survives Gateway restart on the same origin."""
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("private app")
    monkeypatch.setenv("JAEGER_WEBUI_DIR", str(dist))

    pw = "a-very-strong-passphrase-123"
    set_web_password(tmp_path, "matthew", pw)

    # Boot Gateway instance #1 on a fixed loopback port, sign in, then shut it down (simulating push-update restart)
    app1 = create_gateway_app(store=GatewayStore(tmp_path / "gateway.db"), coordinator=None, hub=SessionEventHub())
    server1 = TestServer(app1, host="127.0.0.1")
    await server1.start_server()
    port = server1.port
    assert port is not None
    origin = f"http://127.0.0.1:{port}"
    try:
        async with TestClient(server1) as client1:
            r_login = await client1.post(
                "/web/login",
                headers={"Origin": origin},
                data={"username": "matthew", "password": pw, "next": "/"},
                allow_redirects=False,
            )
            assert r_login.status == 303
            cookie = r_login.cookies[f"jaeger_web_session_http_{port}"]
            cookie_val = cookie.value
    finally:
        await server1.close()

    # Raw cookie value must NEVER appear in plaintext on disk
    sessions_file = tmp_path / "web_sessions.json"
    assert sessions_file.is_file()
    assert cookie_val not in sessions_file.read_text(encoding="utf-8")

    # Boot Gateway instance #2 on the same origin/port and verify existing cookie still works for REST + WS!
    app2 = create_gateway_app(store=GatewayStore(tmp_path / "gateway.db"), coordinator=None, hub=SessionEventHub())
    server2 = TestServer(app2, host="127.0.0.1", port=port)
    async with TestClient(server2) as client2:
        headers = {"Cookie": f"{cookie.key}={cookie_val}", "Sec-Fetch-Site": "same-origin"}
        r_sess = await client2.get("/v1/sessions", headers=headers)
        assert r_sess.status == 200, "Web session cookie was lost across Gateway restart!"

        async with client2.ws_connect(CANONICAL_WS_PATH, headers=headers, origin=origin) as ws:
            ready = await ws.receive_json(timeout=5)
            assert ready["method"] == "event"

        # Changing password still immediately invalidates the persisted session
        set_web_password(tmp_path, "matthew", pw + "-rotated")
        r_after_pw = await client2.get("/v1/sessions", headers=headers)
        assert r_after_pw.status == 401
