"""Unit and loopback-HTTP tests for Nous Portal, Google AI Ultra OAuth, and Optional Model Providers."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from jaeger_models import (
    GOOGLE_AI_ULTRA_MODELS,
    OPTIONAL_PROVIDER_SPECS,
    GoogleSubscriptionAuthError,
    NousPortalAuthError,
    build_default_model,
    build_google_ultra_model,
    build_google_ultra_pkce_auth,
    build_nous_portal_model,
    clear_nous_credentials,
    disconnect_google_ultra,
    exchange_google_ultra_code,
    exchange_nous_device_code,
    google_ultra_auth_status,
    is_cloud_model_id,
    list_optional_providers_status,
    nous_auth_status,
    refresh_nous_credentials,
    resolve_optional_provider_model,
    start_nous_device_login,
)
from jaeger_models.google_ai_ultra import save_google_ultra_credentials
from jaeger_models.route_readiness import check_model_route


def _start_mock_server() -> tuple[ThreadingHTTPServer, str, list[dict[str, Any]]]:
    seen: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args: Any) -> None:
            return

        def do_POST(self) -> None:
            n = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(n).decode("utf-8", errors="replace") if n > 0 else ""
            seen.append({"path": self.path, "auth": self.headers.get("Authorization", ""), "body": raw})
            if self.path == "/api/oauth/device/code":
                payload = {"device_code": "dev_123", "user_code": "ABCD-1234", "verification_uri": "https://portal.nousresearch.com/device", "expires_in": 600, "interval": 5}
            elif self.path in ("/api/oauth/token", "/oauth/token"):
                payload = {"access_token": "tok_live_abc", "refresh_token": "ref_live_xyz", "expires_in": 3600, "inference_url": f"http://127.0.0.1:{self.server.server_address[1]}/v1"}
            elif self.path == "/oauth/revoke":
                payload = {"revoked": True}
            elif self.path.endswith("/chat/completions"):
                payload = {"id": "cmpl_1", "choices": [{"message": {"role": "assistant", "content": "pong-ok"}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 5, "completion_tokens": 2}}
            else:
                payload = {"ok": True}
            encoded = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}", seen


def test_nous_portal_oauth_lifecycle_and_inference(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NOUS_API_KEY", raising=False)
    cred_path = tmp_path / "credentials" / "nous_portal.json"

    # Unconfigured by default -> fails closed cleanly
    assert nous_auth_status(cred_path=cred_path)["configured"] is False
    with pytest.raises(NousPortalAuthError):
        build_nous_portal_model("nous:hermes-3-70b", cred_path=cred_path)

    srv, base, seen = _start_mock_server()
    try:
        ch = start_nous_device_login(portal_url=base)
        assert ch.device_code == "dev_123" and ch.user_code == "ABCD-1234"

        rec = exchange_nous_device_code("dev_123", portal_url=base, cred_path=cred_path)
        assert rec["access_token"] == "tok_live_abc"
        assert cred_path.is_file()
        assert nous_auth_status(cred_path=cred_path)["configured"] is True

        refreshed = refresh_nous_credentials(cred_path=cred_path)
        assert refreshed["access_token"] == "tok_live_abc"

        model = build_nous_portal_model("nous:hermes-3-70b", cred_path=cred_path)
        res = model.complete([{"role": "user", "content": "ping"}])
        assert res["content"] == "pong-ok"
        assert any(s["path"].endswith("/chat/completions") and "Bearer tok_live_abc" in s["auth"] for s in seen)
        assert clear_nous_credentials(cred_path) is True
    finally:
        srv.shutdown()
        srv.server_close()


def test_google_ai_ultra_pkce_expiry_logout_disconnect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JAEGER_GOOGLE_OAUTH_CLIENT_ID", raising=False)
    cred_path = tmp_path / "credentials" / "google_ai_ultra.json"

    assert len(GOOGLE_AI_ULTRA_MODELS) == 5
    assert google_ultra_auth_status(cred_path=cred_path)["configured"] is False
    with pytest.raises(GoogleSubscriptionAuthError):
        build_google_ultra_pkce_auth()
    with pytest.raises(GoogleSubscriptionAuthError):
        build_google_ultra_model("google-ai-ultra:gemini-4-hydrogen", cred_path=cred_path)

    srv, base, seen = _start_mock_server()
    try:
        monkeypatch.setenv("JAEGER_GOOGLE_OAUTH_CLIENT_ID", "test-client-id.apps.googleusercontent.com")
        monkeypatch.setenv("GOOGLE_AI_ULTRA_BASE_URL", f"{base}/v1")
        start = build_google_ultra_pkce_auth()
        assert "accounts.google.com/o/oauth2/v2/auth" in start.authorize_url
        assert "code_challenge_method=S256" in start.authorize_url

        rec = exchange_google_ultra_code(
            code="auth_code_1",
            code_verifier=start.code_verifier,
            redirect_uri=start.redirect_uri,
            token_endpoint=f"{base}/oauth/token",
            cred_path=cred_path,
        )
        assert rec["grant_expires_at"] > time.time() + 6 * 86400
        assert google_ultra_auth_status(cred_path=cred_path)["configured"] is True

        model = build_google_ultra_model("google-ai-ultra:gemini-4-hydrogen", cred_path=cred_path)
        res = model.complete([{"role": "user", "content": "hello"}])
        assert res["content"] == "pong-ok"

        # Expired 7-day grant fails closed and removes token
        save_google_ultra_credentials({**rec, "grant_expires_at": time.time() - 10}, cred_path)
        with pytest.raises(GoogleSubscriptionAuthError, match="expired"):
            build_google_ultra_model("google-ai-ultra:gemini-4-hydrogen", cred_path=cred_path)
        assert not cred_path.exists()

        # Disconnect calls revoke endpoint and deletes local file
        save_google_ultra_credentials(rec, cred_path)
        disc = disconnect_google_ultra(cred_path=cred_path, revoke_endpoint=f"{base}/oauth/revoke")
        assert disc["revoked_remote"] is True and disc["deleted_local"] is True
        assert any(s["path"] == "/oauth/revoke" for s in seen)
    finally:
        srv.shutdown()
        srv.server_close()


def test_optional_providers_unwired_by_default_and_work_when_configured(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert len(OPTIONAL_PROVIDER_SPECS) >= 45
    # Clear env vars for all optional providers to verify zero silent activation
    for spec in OPTIONAL_PROVIDER_SPECS:
        if spec.api_key_env:
            monkeypatch.delenv(spec.api_key_env, raising=False)
        if spec.base_url_env:
            monkeypatch.delenv(spec.base_url_env, raising=False)

    inventory = list_optional_providers_status(state_dir=tmp_path)
    assert all(item["configured"] is False for item in inventory)
    assert check_model_route("deepseek:deepseek-chat")["status"] == "missing_credentials"
    assert check_model_route("groq:llama-3.3-70b-versatile")["status"] == "missing_credentials"
    assert is_cloud_model_id("deepseek:deepseek-chat") is True
    assert is_cloud_model_id("lmstudio:qwen") is False

    with pytest.raises(ValueError, match="missing DEEPSEEK_API_KEY"):
        resolve_optional_provider_model("deepseek:deepseek-chat", state_dir=tmp_path)

    # Configure one optional provider against local loopback mock HTTP server and prove real completion
    srv, base, _seen = _start_mock_server()
    try:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "test-ds-key")
        monkeypatch.setenv("DEEPSEEK_BASE_URL", f"{base}/v1")
        assert check_model_route("deepseek:deepseek-chat")["status"] == "configured"
        model = build_default_model(model="deepseek:deepseek-chat")
        out = model.complete([{"role": "user", "content": "hi"}])
        assert out["content"] == "pong-ok"
    finally:
        srv.shutdown()
        srv.server_close()
