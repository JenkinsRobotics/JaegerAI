"""Unit tests for native MCP OAuth 2.1 + PKCE + Dynamic Client Registration + Auto-Refresh."""

from __future__ import annotations

import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Mapping

from jaeger_mcp import (
    MCPOAuthFlowManager,
    MCPOAuthTokenStore,
    OAuthTokenRecord,
    discover_oauth_metadata,
)


def _fake_http(url: str, *, method: str = "GET", json_body: Mapping[str, Any] | None = None, form_body: Mapping[str, str] | None = None, timeout_s: float = 15.0) -> tuple[int, dict[str, Any]]:
    if url.endswith("/.well-known/oauth-protected-resource/mcp") or url.endswith("/.well-known/oauth-protected-resource"):
        return 200, {
            "authorization_servers": ["https://auth.example.test"],
            "scopes_supported": ["mcp:read", "mcp:write"],
        }
    if url == "https://auth.example.test/.well-known/oauth-authorization-server":
        return 200, {
            "issuer": "https://auth.example.test",
            "authorization_endpoint": "https://auth.example.test/oauth/authorize",
            "token_endpoint": "https://auth.example.test/oauth/token",
            "registration_endpoint": "https://auth.example.test/oauth/register",
            "scopes_supported": ["mcp:read", "mcp:write"],
        }
    if url == "https://auth.example.test/oauth/register" and method == "POST":
        assert json_body and json_body.get("redirect_uris")
        return 201, {"client_id": "dyn_client_123"}
    if url == "https://auth.example.test/oauth/token" and method == "POST":
        assert form_body is not None
        if form_body.get("grant_type") == "authorization_code":
            assert form_body.get("code") == "auth_code_ok"
            assert form_body.get("code_verifier")
            return 200, {
                "access_token": "secret_access_tok_1",
                "refresh_token": "secret_refresh_tok_1",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "mcp:read mcp:write",
            }
        if form_body.get("grant_type") == "refresh_token":
            assert form_body.get("refresh_token") == "secret_refresh_tok_1"
            return 200, {
                "access_token": "secret_access_tok_2",
                "refresh_token": "secret_refresh_tok_2",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "mcp:read mcp:write",
            }
    return 404, {"error": "not_found"}


def test_discover_oauth_metadata_rfc9728_and_rfc8414() -> None:
    meta = discover_oauth_metadata("https://api.example.test/mcp", http_fn=_fake_http)
    assert meta.issuer == "https://auth.example.test"
    assert meta.authorization_endpoint == "https://auth.example.test/oauth/authorize"
    assert meta.token_endpoint == "https://auth.example.test/oauth/token"
    assert meta.registration_endpoint == "https://auth.example.test/oauth/register"
    assert "mcp:write" in meta.scopes_supported


def test_full_loopback_pkce_flow_and_secret_redaction_and_auto_refresh(tmp_path: Path) -> None:
    store = MCPOAuthTokenStore(tmp_path / "mcp_oauth_tokens.json")
    ready_records: list[OAuthTokenRecord] = []
    mgr = MCPOAuthFlowManager(store, on_token_ready=ready_records.append, http_fn=_fake_http)
    try:
        started = mgr.start_flow(
            server_name="monarch",
            mcp_url="https://api.example.test/mcp",
            scope="mcp:read mcp:write",
            open_browser=False,
        )
        assert started["ok"] is True
        assert started["status"] == "pending"
        parsed_auth = urllib.parse.urlsplit(started["authorization_url"])
        qs = urllib.parse.parse_qs(parsed_auth.query)
        assert qs["client_id"] == ["dyn_client_123"]
        assert qs["code_challenge_method"] == ["S256"]
        assert qs["scope"] == ["mcp:read mcp:write"]
        state = qs["state"][0]
        redirect_uri = qs["redirect_uri"][0]

        # Trigger real loopback HTTP callback with valid code + state
        cb_url = f"{redirect_uri}?code=auth_code_ok&state={urllib.parse.quote(state)}"
        with urllib.request.urlopen(cb_url, timeout=5) as resp:
            assert resp.status == 200
            html_body = resp.read().decode("utf-8")
            assert "Connected to Jaeger AI" in html_body

        # Verify flow completed, hook fired, and file permissions are owner-only (0600 on POSIX)
        status = mgr.get_flow_status(started["flow_id"])
        assert status is not None and status["status"] == "completed"
        assert len(ready_records) == 1
        assert ready_records[0].access_token == "secret_access_tok_1"

        if os.name != "nt":
            assert (store.path.stat().st_mode & 0o777) == 0o600

        # Public status MUST NEVER leak raw tokens
        pub = store.list_public()["monarch"]
        assert pub["has_access_token"] is True
        assert pub["has_refresh_token"] is True
        assert pub["scope"] == "mcp:read mcp:write"
        assert "secret_access_tok_1" not in str(pub)
        assert "secret_refresh_tok_1" not in str(pub)

        # Force expiry and verify auto-refresh + refresh-token rotation
        rec = store.get("monarch")
        assert rec is not None
        rec.expires_at = time.time() - 10
        store.save(rec)
        refreshed = mgr.ensure_valid_token("monarch")
        assert refreshed is not None
        assert refreshed.access_token == "secret_access_tok_2"
        assert refreshed.refresh_token == "secret_refresh_tok_2"
    finally:
        mgr.close()


def test_loopback_callback_rejects_mismatched_state(tmp_path: Path) -> None:
    store = MCPOAuthTokenStore(tmp_path / "mcp_oauth_tokens.json")
    mgr = MCPOAuthFlowManager(store, http_fn=_fake_http)
    try:
        started = mgr.start_flow(
            server_name="monarch",
            mcp_url="https://api.example.test/mcp",
            open_browser=False,
        )
        redirect_uri = started["redirect_uri"]
        bad_url = f"{redirect_uri}?code=auth_code_ok&state=WRONG_STATE"
        try:
            urllib.request.urlopen(bad_url, timeout=5)
            raise AssertionError("Expected HTTP 400 on state mismatch")
        except urllib.error.HTTPError as exc:
            assert exc.code == 400
        assert store.get("monarch") is None
    finally:
        mgr.close()
