"""Tests for Hermes parity §12.5 Monitoring / insights backend APIs."""

from __future__ import annotations

import asyncio
import json
import time
from unittest.mock import Mock

from aiohttp.test_utils import TestClient, TestServer, make_mocked_request
from jaeger_gateway import GatewayAuthPolicy, GatewayStore, create_gateway_app
from jaeger_models import ModelUsageLedger


def _make_app(tmp_path, *, with_ledger: bool = True):
    store = GatewayStore(tmp_path / "gateway.db")
    ledger = ModelUsageLedger(tmp_path / "model_telemetry.sqlite3") if with_ledger else None
    app = create_gateway_app(
        store=store,
        coordinator=Mock(),
        hub=Mock(),
        auth=GatewayAuthPolicy(tokens={"owner-tok": "owner:test", "guest-tok": "guest:test"}),
        model_ledger=ledger,
    )
    app.freeze()
    return app, store, ledger


def _post_settings(app, operation: str, payload: dict, *, token: str = "owner-tok"):
    async def run():
        req = make_mocked_request(
            "POST",
            f"/v1/settings/{operation}",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
            app=app,
        )
        req._read_bytes = json.dumps(payload).encode("utf-8")
        return await app._handle(req)
    return asyncio.run(run())


def _seed_store(store: GatewayStore, now: float) -> None:
    with store._connect() as conn:
        conn.execute(
            "INSERT INTO sessions(session_id, title, workspace, status, metadata_json, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
            ("sess-a", "Alpha chat", "/tmp", "idle", json.dumps({"bot_id": "alpha"}), now - 3600, now - 1800),
        )
        conn.execute(
            "INSERT INTO sessions(session_id, title, workspace, status, metadata_json, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
            ("sess-b", "Beta chat", "/tmp", "idle", json.dumps({"bot_id": "beta"}), now - 7200, now - 600),
        )
        conn.execute(
            "INSERT INTO sessions(session_id, title, workspace, status, metadata_json, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
            ("sess-restricted", "Secret", "/tmp", "idle", json.dumps({"bot_id": "alpha", "restricted": True}), now - 600, now - 300),
        )
        conn.execute(
            "INSERT INTO requests(request_id, session_id, fingerprint, admitted_prompt, status, result_json, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                "req-1",
                "sess-a",
                "fp-1",
                "hello",
                "completed",
                json.dumps({
                    "agent_id": "alpha",
                    "model_id": "qwen3.5:9b",
                    "provider": "ollama",
                    "usage": {"prompt_tokens": 120, "completion_tokens": 80, "cached_tokens": 20},
                    "latency_ms": 250,
                    "skills_used": ["git-review"],
                    "tool_calls": [
                        {"tool": "read_file"},
                        {"tool": "read_file"},
                        {"tool": "load_skill", "args": {"name": "git-review"}},
                    ],
                }),
                now - 1800,
                now - 1700,
            ),
        )
        conn.execute(
            "INSERT INTO requests(request_id, session_id, fingerprint, admitted_prompt, status, result_json, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                "req-2",
                "sess-b",
                "fp-2",
                "fail",
                "failed",
                json.dumps({
                    "agent_id": "beta",
                    "model_id": "gpt-5",
                    "provider": "openai",
                    "usage": {"input_tokens": 500, "output_tokens": 100},
                    "estimated_cost_usd": 0.012,
                    "latency_ms": 900,
                    "tool_calls": [{"tool": "shell"}],
                }),
                now - 900,
                now - 800,
            ),
        )
        conn.execute(
            "INSERT INTO requests(request_id, session_id, fingerprint, admitted_prompt, status, result_json, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?)",
            (
                "req-restricted",
                "sess-restricted",
                "fp-r",
                "secret",
                "completed",
                json.dumps({"agent_id": "alpha", "usage": {"prompt_tokens": 9999, "completion_tokens": 9999}, "tool_calls": [{"tool": "secret_tool"}]}),
                now - 400,
                now - 350,
            ),
        )
        conn.commit()


def test_usage_settings_read_empty_store(tmp_path):
    app, _store, _ledger = _make_app(tmp_path, with_ledger=True)
    resp = _post_settings(app, "read", {"tab": "usage"})
    assert resp.status == 200, resp.text
    assert resp.headers.get("Cache-Control") == "no-store"
    body = json.loads(resp.text)
    assert body["ok"] is True
    res = body["result"]
    assert res["available"] is True
    assert res["period_days"] == 30
    assert res["agent_id"] == "all"
    assert res["totals"]["total_sessions"] == 0
    assert res["totals"]["total_api_calls"] == 0
    assert res["daily"] == []
    assert res["by_model"] == []
    assert res["skills"]["top_skills"] == []


def test_usage_settings_with_ledger_and_per_agent_filter(tmp_path):
    app, store, ledger = _make_app(tmp_path, with_ledger=True)
    now = time.time()
    _seed_store(store, now)
    assert ledger is not None
    ledger.record_call(
        model_id="qwen3.5:9b",
        provider="ollama",
        prompt_tokens=1000,
        cached_tokens=100,
        completion_tokens=400,
        latency_ms=300,
        estimated_cost_usd=0.0,
        http_status=200,
        now=now - 1000,
    )
    ledger.record_call(
        model_id="claude-sonnet",
        provider="anthropic",
        prompt_tokens=2000,
        completion_tokens=500,
        latency_ms=1100,
        estimated_cost_usd=0.025,
        http_status=429,
        now=now - 500,
    )

    # Global 30-day read uses ModelUsageLedger for tokens/cost/latency and GatewayStore for sessions/skills/tools
    resp = _post_settings(app, "read", {"tab": "usage"})
    assert resp.status == 200, resp.text
    res = json.loads(resp.text)["result"]
    assert res["totals"]["total_sessions"] == 2  # restricted session excluded
    assert res["totals"]["total_api_calls"] == 2
    assert res["totals"]["total_input"] == 3000
    assert res["totals"]["total_output"] == 900
    assert res["totals"]["total_cached"] == 100
    assert res["totals"]["total_tokens"] == 3900
    assert res["totals"]["error_count"] == 1
    assert res["totals"]["rate_limited_count"] == 1
    assert res["totals"]["avg_latency_ms"] == 700
    assert res["totals"]["estimated_cost_usd"] == 0.025
    assert len(res["daily"]) >= 1
    assert res["by_model"][0]["model"] == "claude-sonnet"
    assert res["skills"]["top_skills"] == [{"skill": "git-review", "total_count": 2}]
    assert {t["tool"]: t["total_count"] for t in res["tools"]["top_tools"]} == {
        "read_file": 2,
        "load_skill": 1,
        "shell": 1,
    }
    assert res["activity"]["top_model"] == "claude-sonnet"
    assert res["activity"]["top_tool"] == "read_file"

    # Per-agent analytics filters GatewayStore by agent_id and excludes restricted sessions
    resp_alpha = _post_settings(
        app,
        "action",
        {"tab": "usage", "action": "analytics", "input": {"period_days": 7, "agent_id": "alpha"}},
    )
    assert resp_alpha.status == 200, resp_alpha.text
    alpha = json.loads(resp_alpha.text)["result"]
    assert alpha["period_days"] == 7
    assert alpha["agent_id"] == "alpha"
    assert alpha["totals"]["total_sessions"] == 1
    assert alpha["totals"]["total_api_calls"] == 1
    assert alpha["totals"]["total_input"] == 120
    assert alpha["totals"]["total_output"] == 80
    assert alpha["totals"]["total_cached"] == 20
    assert alpha["by_model"][0]["model"] == "qwen3.5:9b"
    assert alpha["skills"]["top_skills"] == [{"skill": "git-review", "total_count": 2}]


def test_usage_settings_validation_and_auth(tmp_path):
    app, _store, _ledger = _make_app(tmp_path)
    assert _post_settings(app, "read", {"tab": "usage"}, token="guest-tok").status == 403
    assert _post_settings(app, "action", {"tab": "usage", "action": "other", "input": {}}).status == 400
    assert _post_settings(app, "action", {"tab": "usage", "action": "analytics", "input": {"period_days": 0}}).status == 400
    assert _post_settings(app, "action", {"tab": "usage", "action": "analytics", "input": {"period_days": True}}).status == 400
    assert _post_settings(app, "action", {"tab": "usage", "action": "analytics", "input": {"period_days": 400}}).status == 400
    assert _post_settings(app, "action", {"tab": "usage", "action": "analytics", "input": {"agent_id": ""}}).status == 400
    assert _post_settings(app, "action", {"tab": "usage", "action": "analytics", "input": {"extra": 1}}).status == 400


def test_monitoring_insights_rest_endpoint(tmp_path):
    store = GatewayStore(tmp_path / "gateway.db")
    _seed_store(store, time.time())
    app = create_gateway_app(
        store=store,
        coordinator=Mock(),
        hub=Mock(),
        auth=GatewayAuthPolicy(tokens={"owner-tok": "owner:test", "guest-tok": "guest:test"}),
    )

    async def exercise():
        async with TestClient(TestServer(app)) as client:
            resp = await client.get(
                "/v1/monitoring/insights?days=7&agent_id=beta",
                headers={"Authorization": "Bearer owner-tok"},
            )
            text = await resp.text()
            assert resp.status == 200, text
            assert resp.headers.get("Cache-Control") == "no-store"
            body = json.loads(text)
            assert body["ok"] is True
            assert body["period_days"] == 7
            assert body["agent_id"] == "beta"
            assert body["totals"]["total_sessions"] == 1
            assert body["totals"]["total_input"] == 500
            assert body["totals"]["total_output"] == 100
            assert body["totals"]["error_count"] == 1
            assert body["totals"]["estimated_cost_usd"] == 0.012
            assert body["by_model"][0]["model"] == "gpt-5"

            # Rejects guest and bad query params
            assert (await client.get("/v1/monitoring/insights?days=7", headers={"Authorization": "Bearer guest-tok"})).status == 403
            assert (await client.get("/v1/monitoring/insights?days=0", headers={"Authorization": "Bearer owner-tok"})).status == 400
            assert (await client.get("/v1/monitoring/insights?days=999", headers={"Authorization": "Bearer owner-tok"})).status == 400
            assert (await client.get("/v1/monitoring/insights?days=abc", headers={"Authorization": "Bearer owner-tok"})).status == 400

    asyncio.run(exercise())
