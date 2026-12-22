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


def test_oauth_complete_callback_url_fallback_and_no_secret_leak(tmp_path: Path):
    from jaeger_mcp import MCPOAuthFlowManager, MCPOAuthTokenStore, compute_mcp_auth_state

    def fake_http(url: str, *, method: str = "GET", **_kw):
        if url.endswith("/.well-known/oauth-protected-resource"):
            return 200, {"authorization_servers": ["https://auth.example.com"], "resource": "https://mcp.example.com/mcp"}
        if url.endswith("/.well-known/oauth-authorization-server"):
            return 200, {
                "issuer": "https://auth.example.com",
                "authorization_endpoint": "https://auth.example.com/authorize",
                "token_endpoint": "https://auth.example.com/token",
                "registration_endpoint": "https://auth.example.com/register",
            }
        if url.endswith("/register"):
            return 201, {"client_id": "cid-p22", "client_secret": "csec-secret-999"}
        if url.endswith("/token"):
            return 200, {
                "access_token": "tok-super-secret-value-1234",
                "refresh_token": "ref-super-secret-value-5678",
                "token_type": "Bearer",
                "expires_in": 3600,
                "scope": "read",
            }
        raise AssertionError(f"Unexpected URL: {url}")

    store = MCPOAuthTokenStore(tmp_path / "oauth.json")
    mgr = MCPOAuthFlowManager(store, http_fn=fake_http)
    try:
        started = mgr.start_flow(server_name="github", mcp_url="https://mcp.example.com/mcp", open_browser=False)
        assert started["ok"] is True
        flow_id = started["flow_id"]
        from urllib.parse import parse_qs, urlsplit

        # Wrong state fails cleanly
        bad = mgr.complete_callback_url(flow_id=flow_id, callback_url="http://127.0.0.1:9999/cb?code=abc&state=wrong")
        assert bad["ok"] is False

        # Start a fresh flow and complete via pasted callback URL (matching by state with empty flow_id)
        started2 = mgr.start_flow(server_name="github", mcp_url="https://mcp.example.com/mcp", open_browser=False)
        state2 = parse_qs(urlsplit(started2["authorization_url"]).query)["state"][0]
        done = mgr.complete_callback_url(
            flow_id="",
            callback_url=f"http://127.0.0.1:9999/oauth/callback?code=authcode-ok&state={state2}",
        )
        assert done["ok"] is True
        assert done["flow"]["status"] == "completed"
        # Ensure tokens never appear in returned dict
        blob = str(done)
        assert "tok-super-secret-value-1234" not in blob
        assert "ref-super-secret-value-5678" not in blob
        assert store.get("github") is not None
    finally:
        mgr.close()

    # Verify all 6 compute_mcp_auth_state branches
    assert compute_mcp_auth_state(enabled=False, connected=False) == "disabled"
    assert compute_mcp_auth_state(enabled=True, connected=False, pending_oauth=True) == "pending"
    assert compute_mcp_auth_state(enabled=True, connected=True) == "connected"
    assert compute_mcp_auth_state(enabled=True, connected=False, error="HTTP 401 Unauthorized") == "needs_auth"
    assert compute_mcp_auth_state(enabled=True, connected=False, oauth={"expired": True}) == "needs_auth"
    assert compute_mcp_auth_state(enabled=True, connected=False, error="connection refused") == "failed"
    assert compute_mcp_auth_state(enabled=True, connected=False) == "unknown"


def test_mcp_tool_policy_allow_ask_block_transitions():
    from jaeger_mcp import MCPToolPolicy

    p = MCPToolPolicy()
    assert p.permission_for("search") == "ask"
    p = p.with_tool_permissions({"search": "allow", "delete_all": "block", "update": "ask"})
    assert p.permission_for("search") == "allow"
    assert p.permission_for("delete_all") == "block"
    assert p.permission_for("update") == "ask"
    assert p.filter_tools(["search", "delete_all", "update"]) == ["search", "update"]
    assert p.is_read_only("search") is True
    assert p.is_read_only("update") is False
