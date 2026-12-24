"""Security and contract tests for the read-only scoped Diagnostics API (`diagnostics:read`)."""

from __future__ import annotations

import os
import stat
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_gateway.diagnostics_token import (
    diagnostics_token_path,
    read_diagnostics_token,
    rotate_diagnostics_token,
)
from jaeger_gateway.stream import SessionEventHub
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.store import GatewayStore


def _make_locked_down_app(tmp_path: Path):
    store = GatewayStore(tmp_path / "gw.sqlite3")
    store.create_session(title="Private Owner Session")
    hub = SessionEventHub()
    coord = RunCoordinator(store=store, hub=hub, executor=lambda *a, **kw: {"content": "ok"})
    policy = GatewayAuthPolicy(
        tokens={"owner-secret-token": "owner:cli"},
        allow_loopback_unauthenticated=False,
        local_client_token="local-owner-token",
    )
    app = create_gateway_app(
        store=store,
        coordinator=coord,
        hub=hub,
        auth=policy,
        runtime_info=lambda: {
            "model": "codex:gpt-6.3-astra",
            "version": "0.0.9",
            "git_commit": "abc1234",
            "sandbox": "seatbelt",
            "tools_count": 174,
            "tools_visible_count": 174,
        },
        models_provider=lambda: {
            "active": "codex:gpt-6.3-astra",
            "models": [
                {
                    "id": "codex:gpt-6.3-astra",
                    "provider": "codex",
                    "provider_label": "OpenAI (ChatGPT OAuth)",
                    "available": True,
                    "provider_usage": {"remaining_percent": 92.0, "resets_at": "2026-12-25T00:00:00Z"},
                },
                {
                    "id": "omlx:Qwen3-4B-Instruct-2507-4bit",
                    "provider": "omlx_local",
                    "provider_label": "oMLX (Local)",
                    "available": True,
                },
            ],
        },
    )
    return app, store


@pytest.mark.asyncio
async def test_diagnostics_token_created_with_0600_and_grants_read_only_access(tmp_path: Path) -> None:
    app, _store = _make_locked_down_app(tmp_path)
    tok_path = diagnostics_token_path(tmp_path)
    assert tok_path.is_file()
    mode = stat.S_IMODE(os.stat(tok_path).st_mode)
    assert mode == 0o600
    diag_token = read_diagnostics_token(tmp_path)
    assert diag_token.startswith("jgr_diag_")

    async with TestClient(TestServer(app)) as client:
        # 1. Unauthenticated caller still gets 401 on /v1/diagnostics/summary and sign_in_required on /health.
        r_unauth = await client.get("/v1/diagnostics/summary")
        assert r_unauth.status == 401
        r_health_unauth = await client.get("/health")
        assert r_health_unauth.status == 200
        assert (await r_health_unauth.json()).get("sign_in_required") is True

        diag_headers = {"Authorization": f"Bearer {diag_token}"}

        # 2. Valid diagnostics:read token gets 200 on allowlisted read-only diagnostic endpoints.
        r_sum = await client.get("/v1/diagnostics/summary", headers=diag_headers)
        assert r_sum.status == 200
        body = await r_sum.json()
        assert body["ok"] is True
        assert body["scope"] == "diagnostics:read"
        assert body["active_model"] == "codex:gpt-6.3-astra"
        assert body["tools"]["total"] == 174
        assert body["storage"]["gateway_db_ok"] is True
        assert len(body["providers"]) == 2
        assert body["providers"][0]["remaining_percent"] == 92.0
        # Ensure zero sensitive session/prompt/secret data leaked into summary.
        raw_text = str(body)
        assert "Private Owner Session" not in raw_text
        assert "owner-secret-token" not in raw_text
        assert diag_token not in raw_text

        r_health = await client.get("/health", headers=diag_headers)
        assert r_health.status == 200
        hdata = await r_health.json()
        assert hdata.get("sign_in_required") is None
        assert hdata["model"] == "codex:gpt-6.3-astra"

        for allowed_get in (
            "/v1/diagnostics",
            "/v1/system/health-audit",
            "/v1/system/provenance",
            "/v1/system/estop",
            "/v1/system/subsystems",
        ):
            resp = await client.get(allowed_get, headers=diag_headers)
            assert resp.status == 200, f"Expected 200 for {allowed_get}, got {resp.status}"

        # 3. Valid diagnostics:read token MUST BE REJECTED on non-diagnostic reads & ALL mutations!
        for forbidden in (
            ("GET", "/v1/sessions"),
            ("GET", "/v1/models"),
            ("GET", "/v1/models/routing"),
            ("GET", "/v1/settings"),
            ("POST", "/v1/system/estop"),
            ("POST", "/v1/system/restart"),
            ("POST", "/v1/system/diagnostics-token/rotate"),
        ):
            method, path = forbidden
            resp = await client.request(method, path, headers=diag_headers, json={})
            assert resp.status in (401, 403), f"Expected 401/403 for {method} {path}, got {resp.status}"

        # 4. Owner can rotate the diagnostics token; old token immediately stops working!
        owner_headers = {"Authorization": "Bearer owner-secret-token"}
        r_rot = await client.post("/v1/system/diagnostics-token/rotate", headers=owner_headers)
        assert r_rot.status == 200
        rot_body = await r_rot.json()
        new_token = rot_body["token"]
        assert new_token != diag_token
        assert (await client.get("/v1/diagnostics/summary", headers=diag_headers)).status == 401
        assert (await client.get("/v1/diagnostics/summary", headers={"Authorization": f"Bearer {new_token}"})).status == 200

        # Also verify direct helper rotation works cleanly.
        third = rotate_diagnostics_token(tmp_path)
        assert third != new_token
        assert (await client.get("/v1/diagnostics/summary", headers={"Authorization": f"Bearer {third}"})).status == 200
