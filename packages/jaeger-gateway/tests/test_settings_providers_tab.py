"""Tests for Settings -> Providers tab read & action handlers (zero HTTP 400, safe persistence)."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway import GatewayAuthPolicy, GatewayStore, create_gateway_app


def _make_app(db_path: Path, *, providers_getter=None):
    store = GatewayStore(db_path)
    app = create_gateway_app(
        store=store,
        coordinator=Mock(),
        hub=Mock(),
        auth=GatewayAuthPolicy(tokens={"owner-tok": "owner:loopback", "guest-tok": "guest:test"}),
        model_providers_getter=providers_getter,
    )
    return app, store


@pytest.mark.asyncio
async def test_settings_providers_read_actions_and_roundtrip_persistence(tmp_path: Path) -> None:
    db_path = tmp_path / "gateway.sqlite3"
    fake_secret = "sk-live-SUPER-SECRET-DO-NOT-LEAK"

    def _mock_providers():
        return {
            "ok": True,
            "providers": [
                {
                    "id": "openai",
                    "label": "OpenAI",
                    "connected": True,
                    "key_configured": True,
                    "api_key": fake_secret,
                    "token": "oauth-secret-token",
                    "flow": "api_key",
                    "base_url": "https://api.openai.com/v1",
                },
                {
                    "id": "codex",
                    "label": "OpenAI (ChatGPT OAuth)",
                    "connected": True,
                    "key_configured": False,
                    "flow": "oauth",
                    "split_sign_out": True,
                },
            ],
        }

    app1, _ = _make_app(db_path, providers_getter=_mock_providers)
    owner = {"Authorization": "Bearer owner-tok"}
    guest = {"Authorization": "Bearer guest-tok"}

    async with TestClient(TestServer(app1)) as client:
        # Auth enforcement
        assert (await client.post("/v1/settings/read", json={"tab": "providers"})).status == 401
        assert (await client.post("/v1/settings/read", headers=guest, json={"tab": "providers"})).status == 403

        # Read providers tab -> HTTP 200 and NEVER leaks secrets
        r_read = await client.post("/v1/settings/read", headers=owner, json={"tab": "providers"})
        assert r_read.status == 200
        raw_text = await r_read.text()
        assert fake_secret not in raw_text
        assert "oauth-secret-token" not in raw_text
        body = json.loads(raw_text)
        assert body["ok"] is True
        result = body["result"]
        assert result["ok"] is True
        by_id = {p["id"]: p for p in result["providers"]}
        assert by_id["openai"]["key_configured"] is True
        assert by_id["codex"]["connected"] is True
        assert by_id["codex"]["split_sign_out"] is True
        assert result["endpoints"] == []

        # connect / disconnect / sign_out / manage_key -> all HTTP 200 (zero 400!)
        r_disc = await client.post(
            "/v1/settings/action",
            headers=owner,
            json={"tab": "providers", "action": "disconnect", "input": {"provider": "codex"}},
        )
        assert r_disc.status == 200
        disc_res = (await r_disc.json())["result"]
        assert disc_res["ok"] is True
        assert disc_res["connected"] is False
        assert disc_res["revoked"] is False

        r_conn = await client.post(
            "/v1/settings/action",
            headers=owner,
            json={"tab": "providers", "action": "connect", "input": {"provider": "codex"}},
        )
        assert r_conn.status == 200
        assert (await r_conn.json())["result"]["ok"] is True

        r_key = await client.post(
            "/v1/settings/action",
            headers=owner,
            json={"tab": "providers", "action": "manage_key", "input": {"provider": "openai"}},
        )
        assert r_key.status == 200
        key_text = await r_key.text()
        assert fake_secret not in key_text
        key_res = json.loads(key_text)["result"]
        assert key_res["ok"] is True
        assert key_res["key_configured"] is True

        # UI button add_endpoint with empty {} -> HTTP 200 (no 400!)
        r_add_empty = await client.post(
            "/v1/settings/action",
            headers=owner,
            json={"tab": "providers", "action": "add_endpoint", "input": {}},
        )
        assert r_add_empty.status == 200
        assert (await r_add_empty.json())["result"]["requires_input"] is True

        # add_endpoint with full valid payload -> persists to SQLite
        r_add = await client.post(
            "/v1/settings/action",
            headers=owner,
            json={
                "tab": "providers",
                "action": "add_endpoint",
                "input": {
                    "id": "local-vllm",
                    "name": "Local vLLM",
                    "base_url": "http://127.0.0.1:8001/v1",
                    "provider": "openai_compatible",
                },
            },
        )
        assert r_add.status == 200
        added = (await r_add.json())["result"]
        assert added["created"] is True
        assert added["endpoint"]["id"] == "local-vllm"
        assert added["endpoint"]["name"] == "Local vLLM"

        # edit_endpoint (inspect-only with just id, then actual update)
        r_edit_noop = await client.post(
            "/v1/settings/action",
            headers=owner,
            json={"tab": "providers", "action": "edit_endpoint", "input": {"id": "local-vllm"}},
        )
        assert r_edit_noop.status == 200
        assert (await r_edit_noop.json())["result"]["updated"] is False

        r_edit = await client.post(
            "/v1/settings/action",
            headers=owner,
            json={
                "tab": "providers",
                "action": "edit_endpoint",
                "input": {
                    "id": "local-vllm",
                    "name": "Local vLLM Renamed",
                    "base_url": "http://127.0.0.1:8002/v1",
                },
            },
        )
        assert r_edit.status == 200
        edited = (await r_edit.json())["result"]
        assert edited["updated"] is True
        assert edited["endpoint"]["name"] == "Local vLLM Renamed"
        assert edited["endpoint"]["base_url"] == "http://127.0.0.1:8002/v1"

        # Fail-closed rejections: secrets, credential URLs, invalid URLs, missing endpoint
        r_sec = await client.post(
            "/v1/settings/action",
            headers=owner,
            json={
                "tab": "providers",
                "action": "add_endpoint",
                "input": {"name": "Bad", "base_url": "http://127.0.0.1:8001/v1", "api_key": "sk-bad"},
            },
        )
        assert r_sec.status == 400

        r_url_cred = await client.post(
            "/v1/settings/action",
            headers=owner,
            json={
                "tab": "providers",
                "action": "add_endpoint",
                "input": {"name": "Bad URL", "base_url": "https://user:pass@example.com/v1"},
            },
        )
        assert r_url_cred.status == 400

        r_missing = await client.post(
            "/v1/settings/action",
            headers=owner,
            json={"tab": "providers", "action": "delete_endpoint", "input": {"id": "does-not-exist"}},
        )
        assert r_missing.status == 404

    # Reopen a brand new app against the same SQLite DB to verify round-trip persistence.
    app2, _ = _make_app(db_path, providers_getter=_mock_providers)
    async with TestClient(TestServer(app2)) as client2:
        r_read2 = await client2.post("/v1/settings/read", headers=owner, json={"tab": "providers"})
        assert r_read2.status == 200
        eps = (await r_read2.json())["result"]["endpoints"]
        assert len(eps) == 1
        assert eps[0]["id"] == "local-vllm"
        assert eps[0]["name"] == "Local vLLM Renamed"
        assert eps[0]["base_url"] == "http://127.0.0.1:8002/v1"

        r_del = await client2.post(
            "/v1/settings/action",
            headers=owner,
            json={"tab": "providers", "action": "delete_endpoint", "input": {"id": "local-vllm"}},
        )
        assert r_del.status == 200
        assert (await r_del.json())["result"]["deleted"] is True
        assert (await r_del.json())["result"]["endpoints"] == []


def test_subscription_pool_advisories_and_sanitized_quota_fields() -> None:
    from jaeger_gateway.settings_providers import _sanitize_provider_row
    from jaeger_models.intelligence_manager import evaluate_subscription_pools

    now = 1_800_000_000.0
    advisories = evaluate_subscription_pools(
        [
            {"provider_id": "chatgpt", "label": "ChatGPT", "billing_kind": "subscription", "status": "connected", "suspended": False, "quota_remaining_pct": 98.0, "quota_reset_at": now + 10 * 3600},
            {"provider_id": "grok", "label": "Grok", "billing_kind": "subscription", "status": "connected", "suspended": False, "quota_remaining_pct": 22.0, "quota_reset_at": now + 24 * 3600},
            {"provider_id": "gemini", "label": "Gemini", "billing_kind": "subscription", "status": "connected", "suspended": False, "quota_remaining_pct": 65.0, "quota_reset_at": now + 72 * 3600},
            {"provider_id": "claude", "label": "Claude", "billing_kind": "subscription", "status": "connected", "suspended": True, "quota_remaining_pct": 0.0, "quota_reset_at": now + 3600},
            {"provider_id": "omlx", "label": "oMLX", "billing_kind": "local", "status": "connected", "suspended": False, "quota_remaining_pct": 100.0, "quota_reset_at": None},
        ],
        [{"provider_id": "grok", "requests": 14, "tokens_in": 1000, "tokens_out": 500}],
        now=now,
    )
    by_id = {a["provider_id"]: a for a in advisories}
    assert "omlx" not in by_id
    assert by_id["chatgpt"]["status"] == "underutilized"
    assert by_id["grok"]["status"] == "low"
    assert "ChatGPT" in by_id["grok"]["recommendation"]
    assert by_id["grok"]["requests_24h"] == 14
    assert by_id["gemini"]["status"] == "balanced"
    assert by_id["claude"]["status"] == "exhausted"

    row = _sanitize_provider_row(
        {
            "id": "codex",
            "label": "OpenAI (ChatGPT OAuth)",
            "connected": True,
            "flow": "oauth",
            "billing_kind": "subscription",
            "quota_remaining_pct": 98.0,
            "quota_reset_at": now + 3600,
            "plan_advisory": "Plenty of unused headroom (98% left).",
            "api_key": "must-never-appear",
        },
        set(),
    )
    assert row is not None
    assert row["quota_remaining_pct"] == 98.0
    assert row["plan_advisory"] == "Plenty of unused headroom (98% left)."
    assert "api_key" not in row


def test_subscription_provider_rows_and_google_ultra_discovery(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from jaeger_gateway.runtime_modules.model_visibility import (
        discover_google_ultra_models,
        subscription_provider_rows,
    )

    assert discover_google_ultra_models(tmp_path) == []
    rt = SimpleNamespace(state_dir=tmp_path, xai_access=None, plan_access=None)
    rows = subscription_provider_rows(rt, disconnected_ids={"grok"})
    by_id = {r["id"]: r for r in rows}
    assert {"codex", "agy-gemini", "agy-claude", "google-ai-ultra"}.issubset(by_id)
    assert by_id["google-ai-ultra"]["connected"] is False
    assert "quota_remaining_pct" not in by_id["google-ai-ultra"]
    assert "plan_advisory" not in by_id["google-ai-ultra"]
    if "grok" in by_id:
        assert by_id["grok"]["connected"] is False
        assert by_id["grok"]["disconnected"] is True
