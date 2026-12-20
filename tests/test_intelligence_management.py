"""Phase 3 & 5 tests: Intelligence Management, atomic reservations, 36-exhaustion prevention, routing & onboarding."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_intelligence import register_intelligence_routes
from jaeger_models.intelligence_manager import (
    IntelligenceUsageManager,
    explain_model_route,
    plan_context_budget,
)


def test_exhausted_allowance_reproduction_prevents_36_repeated_failures_and_blocks_metered_conversion(tmp_path: Path):
    """Reproduce the 36 exhausted-allowance Hermes failure pattern and prove Jaeger stops it."""
    mgr = IntelligenceUsageManager(tmp_path / "usage.sqlite3")
    # Connect one subscription (ChatGPT) and one optional metered API key (disabled by default!)
    mgr.upsert_connection("chatgpt", status="connected", qualified=True, model_id="gpt-5.4", account_label="acct-1")
    mgr.upsert_connection("api_key", status="connected", qualified=True, model_id="openai:gpt-5.4", billing_kind="metered_api")

    # Metered spending defaults to disabled
    assert mgr.get_policy()["metered_enabled"] is False

    # First call succeeds and reserves
    d1 = mgr.reserve(preferred_provider="chatgpt", workload="coding", profile_id="p1")
    assert d1.allowed and d1.provider_id == "chatgpt" and d1.reservation_id

    # Provider reports allowance exhausted on turn 1
    mgr.settle(d1.reservation_id, exhausted=True)

    # Next 36 attempts across two profiles must NOT hit ChatGPT again and must NOT convert to metered API!
    blocked_count = 0
    for i in range(36):
        profile = "profile-a" if i % 2 == 0 else "profile-b"
        d = mgr.reserve(preferred_provider="chatgpt", workload="coding", profile_id=profile)
        assert not d.allowed
        assert d.reason == "account_exhausted_suspended"
        assert d.billing_kind != "metered_api"
        blocked_count += 1
    assert blocked_count == 36

    # Connect a second qualified subscription (Grok) -> automatic subscription failover succeeds!
    mgr.upsert_connection("grok", status="connected", qualified=True, model_id="grok-4.6", account_label="acct-2")
    d_failover = mgr.reserve(preferred_provider="chatgpt", workload="research", profile_id="profile-a")
    assert d_failover.allowed
    assert d_failover.provider_id == "grok"
    assert d_failover.billing_kind == "subscription"
    assert d_failover.fallback_used is True


def test_concurrent_atomic_metered_budget_reservations_never_overspend(tmp_path: Path):
    mgr = IntelligenceUsageManager(tmp_path / "usage.sqlite3")
    mgr.upsert_connection("api_key", status="connected", qualified=True, model_id="openai:gpt-5.4", billing_kind="metered_api")

    # Disabled by default
    denied = mgr.reserve(preferred_provider="api_key", estimated_cost_usd=0.25)
    assert not denied.allowed and denied.reason == "metered_spending_disabled"

    # Enable explicit $1.00 foreground budget
    mgr.update_policy(metered_enabled=True, daily_foreground_budget_usd=1.00, daily_autonomous_budget_usd=0.20)

    def _try(i: int):
        return mgr.reserve(preferred_provider="api_key", estimated_cost_usd=0.30, request_id=f"r-{i}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_try, range(10)))

    allowed = [r for r in results if r.allowed]
    # $1.00 / $0.30 = at most 3 concurrent reservations can ever succeed
    assert len(allowed) == 3


def test_routing_explainability_and_context_budget_planner(tmp_path: Path):
    mgr = IntelligenceUsageManager(tmp_path / "usage.sqlite3")
    mgr.upsert_connection("gemini", status="connected", qualified=True, model_id="gemini-2.5-pro")
    mgr.upsert_connection("omlx", status="connected", qualified=True, model_id="omlx:gemma-4-e4b-it-4bit")

    # Cloud by default for conversation/coding
    r_conv = explain_model_route(mgr, workload="coding")
    assert r_conv["execution_tier"] == "cloud" and r_conv["selected_provider"] == "gemini"

    # Local on-device for camera/audio perception
    r_cam = explain_model_route(mgr, workload="webcam")
    assert r_cam["execution_tier"] == "local" and r_cam["selected_provider"] == "omlx"
    assert "raw_media_local_only" in r_cam["restrictions"]

    # Right-sized context for greeting vs coding
    msgs = [{"role": "user", "content": f"msg {i}"} for i in range(50)]
    b_greet = plan_context_budget(workload="greeting", messages=msgs, active_objectives=["ship 0.0.9"])
    b_code = plan_context_budget(workload="coding", messages=msgs, active_objectives=["ship 0.0.9"], corrections=["keep oMLX only"])
    assert b_greet["include_full_tools"] is False and b_greet["kept_messages"] == 4
    assert b_code["include_full_tools"] is True and b_code["kept_messages"] == 40
    assert b_code["preserved_objectives"] == ["ship 0.0.9"]
    assert b_code["preserved_corrections"] == ["keep oMLX only"]


@pytest.mark.asyncio
async def test_intelligence_and_onboarding_http_routes(tmp_path: Path):
    from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY

    @web.middleware
    async def owner_mw(request: web.Request, handler):
        if request.headers.get("X-Test-Role") != "guest":
            request[ACTOR_KEY] = "owner:loopback"
            request[SCOPES_KEY] = frozenset({"*"})
        return await handler(request)

    app = web.Application(middlewares=[owner_mw])
    manager = register_intelligence_routes(app, state_dir=tmp_path)

    async with TestClient(TestServer(app)) as client:
        # Guest mutation fails closed with 403
        r_deny = await client.post(
            "/v1/intelligence/connections/chatgpt/qualify",
            json={"model_id": "gpt-5.4"},
            headers={"X-Test-Role": "guest"},
        )
        assert r_deny.status == 403

        # Name-only identity must NOT mark onboarding ready!
        (tmp_path / "identity.json").write_text(json.dumps({"owner_name": "Matthew"}), encoding="utf-8")
        r0 = await client.get("/v1/onboarding/readiness")
        d0 = await r0.json()
        assert d0["ready"] is False
        assert "qualified_intelligence_connection" in d0["missing"]

        # A client cannot declare its own inference result.
        rq = await client.post("/v1/intelligence/connections/chatgpt/qualify", json={"model_id": "gpt-5.4", "verified_inference": True})
        assert rq.status == 400
        assert not (await (await client.get("/v1/onboarding/readiness")).json())["ready"]
        denied = await client.post("/v1/intelligence/connections", json={"provider_id":"chatgpt","qualified":True})
        assert denied.status == 400
        check = await client.post("/v1/intelligence/connections/chatgpt/qualify", json={"action":"verify"})
        assert check.status == 422
        # Exercise the read endpoints with a trusted, already-qualified fixture.
        manager.upsert_connection("chatgpt", qualified=True, model_id="chatgpt:test")

        r1 = await client.get("/v1/onboarding/readiness")
        assert (await r1.json())["ready"] is True

        # Lessons endpoint returns all 6 guided workflows
        rl = await client.get("/v1/onboarding/lessons")
        lessons = (await rl.json())["lessons"]
        assert len(lessons) == 6
        assert {l["id"] for l in lessons} >= {"organize-files", "plan-day", "connect-phone"}

        # Routing explainability & usage endpoints work
        rc = await client.get("/v1/models/routing/check?workload=coding")
        assert rc.status == 200
        assert (await rc.json())["route"]["selected_provider"] == "chatgpt"

        ru = await client.get("/v1/intelligence/usage")
        assert ru.status == 200
        assert (await ru.json())["policy"]["metered_enabled"] is False
