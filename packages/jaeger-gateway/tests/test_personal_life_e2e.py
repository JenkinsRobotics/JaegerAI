"""End-to-end tests for Personal Life routes (`/v1/life/*`) and conversational tools.

Proves complete E2E path for Finance, Shopping, and Travel:
  tool call -> SQLite WAL persistence -> independent fresh-connection read-back + HTTP route verification -> clean response,
while enforcing fail-closed invariants (`AUTO_SPEND=False`, `AUTO_PURCHASE=False`, `AUTO_BOOKING=False`)
and portable-core graceful degradation when optional packages are absent.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from jaeger_finance import AUTO_SPEND_ENABLED, FinanceStore
from jaeger_gateway.routes_helpers import ACTOR_KEY
from jaeger_gateway.routes_personal_life import (
    AUTO_BOOKING,
    AUTO_PURCHASE,
    AUTO_SPEND,
    register_personal_life_routes,
)
from jaeger_gateway.tools import make_tool_registrar
from jaeger_gateway.tools.tools_personal_life import register_personal_life_tools
from jaeger_shopping import AUTO_PURCHASE_ENABLED, ShoppingStore
from jaeger_tools import ToolRegistry
from jaeger_travel import AUTO_BOOKING_ENABLED, TravelStore


def _make_app(state_dir: Path, *, actor: str = "owner:loopback") -> web.Application:
    @web.middleware
    async def actor_mw(request: web.Request, handler):
        request[ACTOR_KEY] = actor
        return await handler(request)

    app = web.Application(middlewares=[actor_mw])
    register_personal_life_routes(app, state_dir=state_dir)
    return app


def _make_runtime_tools(state_dir: Path, *, portable_core: bool = False) -> tuple[SimpleNamespace, ToolRegistry]:
    state_dir.mkdir(parents=True, exist_ok=True)
    registry = ToolRegistry(workspace=state_dir)
    runtime = SimpleNamespace(state_dir=state_dir, portable_core=portable_core, tools=registry)
    reg = make_tool_registrar(runtime, registry=registry)
    register_personal_life_tools(runtime, reg)
    return runtime, registry


def _exec_json(registry: ToolRegistry, tool_name: str, args: dict) -> dict:
    res = registry.execute(tool_name, args)
    assert res.ok, f"tool {tool_name} failed: {res.error}"
    return json.loads(res.output)


@pytest.mark.asyncio
async def test_finance_e2e_tool_to_sqlite_to_http_and_approval_gate(tmp_path: Path) -> None:
    assert AUTO_SPEND is False and AUTO_SPEND_ENABLED is False
    state_dir = tmp_path / "state"
    _, tools = _make_runtime_tools(state_dir)

    # Seed an account and transactions via HTTP route (owner-local)
    async with TestClient(TestServer(_make_app(state_dir))) as client:
        acct_resp = await client.post(
            "/v1/life/finance/accounts",
            json={"name": "Main Checking", "account_type": "checking", "balance_cents": 250000},
        )
        assert acct_resp.status == 201
        acct = (await acct_resp.json())["account"]
        assert acct["balance_cents"] == 250000

        tx_resp = await client.post(
            "/v1/life/finance/transactions",
            json={
                "account_id": acct["account_id"],
                "merchant": "Fresh Market",
                "category": "groceries",
                "amount_cents": 12500,
                "occurred_at": "2026-05-05",
                "direction": "debit",
            },
        )
        assert tx_resp.status == 201

        # 1. Conversational tool proposes a budget mutation -> persists as PENDING in SQLite
        proposed = _exec_json(
            tools,
            "finance_propose_mutation",
            {
                "action": "set_budget",
                "payload": {"category": "groceries", "month": "2026-05", "limit_cents": 50000},
                "reason": "Monthly grocery target",
            },
        )
        assert proposed["ok"] is True
        assert proposed["auto_spend_enabled"] is False
        assert proposed["requires_owner_approval"] is True
        assert proposed["applied"] is False
        pid = proposed["proposal"]["proposal_id"]
        assert proposed["proposal"]["status"] == "pending"

        # 2. Independent SQLite read-back verifies durable persistence
        with FinanceStore(state_dir / "finance" / "ledger.db") as verify_store:
            disk_prop = verify_store.get_proposal(pid)
            assert disk_prop.status == "pending"
            assert disk_prop.action == "set_budget"
            assert verify_store.list_budgets(month="2026-05") == []

        # 3. Applying before owner approval fails closed (HTTP 403)
        early_apply = await client.post(f"/v1/life/finance/proposals/{pid}/apply")
        assert early_apply.status == 403

        # 4. Explicit owner approval -> apply -> read back via tool & HTTP overview
        approve_resp = await client.post(f"/v1/life/finance/proposals/{pid}/approve")
        assert approve_resp.status == 200
        assert (await approve_resp.json())["proposal"]["status"] == "approved"

        apply_resp = await client.post(f"/v1/life/finance/proposals/{pid}/apply")
        assert apply_resp.status == 200
        assert (await apply_resp.json())["applied"]["result"]["limit_cents"] == 50000

        overview_tool = _exec_json(tools, "finance_overview", {"month": "2026-05", "as_of": "2026-05-10"})
        assert overview_tool["ok"] is True
        assert overview_tool["auto_spend_enabled"] is False
        assert overview_tool["total_balance_cents"] == 237500
        assert len(overview_tool["budgets"]) == 1
        assert overview_tool["budgets"][0]["spent_cents"] == 12500
        assert overview_tool["budgets"][0]["remaining_cents"] == 37500

        overview_http = await client.get("/v1/life/finance/overview", params={"month": "2026-05", "as_of": "2026-05-10"})
        assert overview_http.status == 200
        http_body = await overview_http.json()
        assert http_body["auto_spend_enabled"] is False
        assert http_body["budgets"][0]["limit_cents"] == 50000

        # 5. Fail-closed auto-spend refusal at both tool and HTTP layers
        pay_tool = _exec_json(tools, "finance_propose_mutation", {"action": "pay", "payload": {"amount_cents": 100}})
        assert pay_tool["ok"] is False and pay_tool["error"] == "auto_spend_forbidden"
        assert pay_tool["auto_spend_enabled"] is False

        pay_http = await client.post("/v1/life/finance/pay", json={"amount_cents": 100})
        assert pay_http.status == 403
        assert (await pay_http.json())["auto_spend_enabled"] is False


@pytest.mark.asyncio
async def test_shopping_e2e_tool_to_sqlite_to_http_and_fail_closed(tmp_path: Path) -> None:
    assert AUTO_PURCHASE is False and AUTO_PURCHASE_ENABLED is False
    state_dir = tmp_path / "state"
    _, tools = _make_runtime_tools(state_dir)

    added = _exec_json(
        tools,
        "shopping_watchlist",
        {"action": "add", "name": "Studio Monitor", "merchant": "AudioCo", "target_price_cents": 29900},
    )
    assert added["ok"] is True and added["auto_purchase_enabled"] is False
    item_id = added["item"]["item_id"]

    _exec_json(tools, "shopping_watchlist", {"action": "snapshot", "item_id": item_id, "price_cents": 34900})
    snap2 = _exec_json(tools, "shopping_watchlist", {"action": "snapshot", "item_id": item_id, "price_cents": 28900})
    assert snap2["stats"]["at_or_below_target"] is True
    assert snap2["stats"]["trend"] == "falling"

    # Independent SQLite read-back
    with ShoppingStore(state_dir / "shopping" / "shopping.db") as verify_store:
        assert verify_store.get_watch_item(item_id).name == "Studio Monitor"
        assert len(verify_store.list_price_snapshots(item_id)) == 2

    # HTTP route read-back & fail-closed purchase refusal
    async with TestClient(TestServer(_make_app(state_dir))) as client:
        wl_resp = await client.get("/v1/life/shopping/watchlist")
        assert wl_resp.status == 200
        wl_body = await wl_resp.json()
        assert wl_body["count"] == 1 and wl_body["items"][0]["item_id"] == item_id

        alerts_resp = await client.get("/v1/life/shopping/alerts")
        assert alerts_resp.status == 200
        alerts_body = await alerts_resp.json()
        assert alerts_body["auto_purchase_enabled"] is False
        assert len(alerts_body["price_alerts"]) == 1
        assert "target_reached" in alerts_body["price_alerts"][0]["alert_types"]

        buy_tool = _exec_json(tools, "shopping_watchlist", {"action": "buy", "item_id": item_id})
        assert buy_tool["ok"] is False and buy_tool["error"] == "auto_purchase_forbidden"
        buy_http = await client.post("/v1/life/shopping/purchase", json={"item_id": item_id})
        assert buy_http.status == 403
        assert (await buy_http.json())["auto_purchase_enabled"] is False


@pytest.mark.asyncio
async def test_travel_e2e_tool_to_sqlite_to_http_and_fail_closed(tmp_path: Path) -> None:
    assert AUTO_BOOKING is False and AUTO_BOOKING_ENABLED is False
    state_dir = tmp_path / "state"
    _, tools = _make_runtime_tools(state_dir)

    created = _exec_json(
        tools,
        "travel_itinerary",
        {
            "action": "create_trip",
            "name": "Tokyo Summit",
            "destination": "Tokyo, JP",
            "start_date": "2026-09-10",
            "end_date": "2026-09-15",
            "home_timezone": "America/Los_Angeles",
        },
    )
    assert created["ok"] is True and created["auto_booking_enabled"] is False
    trip_id = created["trip"]["trip_id"]

    seg = _exec_json(
        tools,
        "travel_itinerary",
        {
            "action": "add_segment",
            "trip_id": trip_id,
            "segment_type": "flight",
            "title": "SFO -> HND",
            "provider": "ANA",
            "confirmation_code": "ANA99Z",
            "start_at": "2026-09-10T11:30:00",
            "start_tz": "America/Los_Angeles",
            "end_at": "2026-09-11T15:00:00",
            "end_tz": "Asia/Tokyo",
            "origin": "SFO",
            "destination": "HND",
        },
    )
    assert seg["ok"] is True

    pack = _exec_json(
        tools,
        "travel_itinerary",
        {"action": "packing_generate", "trip_id": trip_id, "climate": "rainy", "international": True},
    )
    assert pack["ok"] is True and pack["count"] > 0

    # Independent SQLite read-back
    with TravelStore(state_dir / "travel" / "travel.db") as verify_store:
        assert verify_store.get_trip(trip_id).destination == "Tokyo, JP"
        assert len(verify_store.list_segments(trip_id)) == 1
        assert len(verify_store.list_packing_items(trip_id)) == pack["count"]

    # HTTP brief read-back & fail-closed booking refusal
    async with TestClient(TestServer(_make_app(state_dir))) as client:
        brief_resp = await client.get(f"/v1/life/travel/trips/{trip_id}/brief")
        assert brief_resp.status == 200
        brief = await brief_resp.json()
        assert brief["auto_booking_enabled"] is False
        assert brief["confirmations"][0]["confirmation_code"] == "ANA99Z"
        assert brief["timeline"][0]["start_tz"] == "America/Los_Angeles"
        assert brief["timeline"][0]["end_tz"] == "Asia/Tokyo"

        book_tool = _exec_json(tools, "travel_itinerary", {"action": "book", "trip_id": trip_id})
        assert book_tool["ok"] is False and book_tool["error"] == "auto_booking_forbidden"
        book_http = await client.post("/v1/life/travel/book", json={"trip_id": trip_id})
        assert book_http.status == 403
        assert (await book_http.json())["auto_booking_enabled"] is False


@pytest.mark.asyncio
async def test_non_owner_rejected_and_missing_optional_packages_degrade_cleanly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state_dir = tmp_path / "state"
    async with TestClient(TestServer(_make_app(state_dir, actor="guest:remote"))) as client:
        assert (await client.get("/v1/life/finance/overview")).status == 403
        assert (await client.get("/v1/life/shopping/watchlist")).status == 403
        assert (await client.get("/v1/life/travel/trips")).status == 403

    # Simulate portable-core install without optional packages
    import jaeger_gateway.routes_personal_life as routes_mod
    import jaeger_gateway.tools.tools_personal_life as tools_mod

    monkeypatch.setattr(routes_mod, "_load_pkg", lambda _name: None)
    monkeypatch.setattr(tools_mod, "_load_finance_pkg", lambda: None)
    monkeypatch.setattr(tools_mod, "_load_shopping_pkg", lambda: None)
    monkeypatch.setattr(tools_mod, "_load_travel_pkg", lambda: None)

    _, tools = _make_runtime_tools(state_dir)
    fin_res = _exec_json(tools, "finance_overview", {})
    shop_res = _exec_json(tools, "shopping_watchlist", {})
    trav_res = _exec_json(tools, "travel_itinerary", {})
    assert fin_res["ok"] is False and fin_res["unavailable"] is True and fin_res["auto_spend_enabled"] is False
    assert shop_res["ok"] is False and shop_res["unavailable"] is True and shop_res["auto_purchase_enabled"] is False
    assert trav_res["ok"] is False and trav_res["unavailable"] is True and trav_res["auto_booking_enabled"] is False

    async with TestClient(TestServer(_make_app(state_dir))) as client:
        assert (await client.get("/v1/life/finance/overview")).status == 501
        assert (await client.get("/v1/life/shopping/watchlist")).status == 501
        assert (await client.get("/v1/life/travel/trips")).status == 501
