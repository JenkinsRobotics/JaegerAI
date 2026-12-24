#!/usr/bin/env python3
"""Operational qualification probes 1-4 for Wave 3 isolated-runtime verification."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import time
from typing import Any

import aiohttp

from jaeger_finance import AUTO_SPEND_ENABLED, FinanceStore
from jaeger_gateway.core_groups_store import CoreGroupStore
from jaeger_gateway.life_briefing import build_life_briefing
from jaeger_gateway.runtime_modules.intake_runtime_service import (
    CloudModelRefused,
    IntakeRuntimeService,
)
from jaeger_gateway.runtime_modules.memory_wiki_service import skills_index_prompt_block
from jaeger_gateway.runtime_modules.settings_control_service import (
    apply_settings_change,
    diff_saved_vs_running,
    explain_active_route,
    inspect_settings,
    rollback_settings,
)
from jaeger_memory.intake.readers.base import Batch, make_item
from jaeger_shopping import AUTO_PURCHASE_ENABLED, ShoppingStore
from jaeger_travel import AUTO_BOOKING_ENABLED, TravelStore

HTTP_TIMEOUT = aiohttp.ClientTimeout(total=20.0)


@dataclass
class ProbeContext:
    """Shared context for isolated-runtime qualification probes."""

    runtime: Any
    base_url: str
    client: aiohttp.ClientSession
    owner_headers: dict[str, str]
    guest_headers: dict[str, str]
    state_dir: Path
    workspace: Path
    scratch_dir: Path


async def http_json(
    ctx: ProbeContext,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    payload: Any = None,
    data: bytes | None = None,
    params: dict[str, str] | None = None,
) -> tuple[int, Any]:
    """Execute one bounded HTTP call against the isolated loopback Gateway."""
    url = f"{ctx.base_url}{path}"
    async with ctx.client.request(
        method,
        url,
        headers=headers,
        json=payload,
        data=data,
        params=params,
        timeout=HTTP_TIMEOUT,
    ) as resp:
        text = await resp.text()
        try:
            body: Any = json.loads(text) if text else {}
        except json.JSONDecodeError:
            body = {"raw": text}
        return resp.status, body


def _exec_tool_json(runtime: Any, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    res = runtime.tools.execute(tool_name, args)
    if not res.ok:
        raise AssertionError(f"Tool {tool_name} failed: {res.error}")
    return json.loads(res.output)


def _write_skill_file(root: Path, name: str, description: str, body: str) -> Path:
    sdir = root / "skills" / name
    sdir.mkdir(parents=True, exist_ok=True)
    path = sdir / "SKILL.md"
    path.write_text(f"---\nname: {name}\ndescription: {description}\n---\n\n# {name}\n\n{body}\n", encoding="utf-8")
    return path


def _seed_skill_and_knowledge_fixture(state_dir: Path, rt: Any) -> dict[str, Any]:
    for idx in range(1, 26):
        _write_skill_file(
            state_dir,
            f"aaa-{idx:02d}-decoy",
            f"Alphabetically early decoy playbook {idx:02d} designed to stress index budget ordering.",
            "## Procedure\n1. Read input.\n2. Run check.\n3. Confirm output.",
        )
    _write_skill_file(
        state_dir,
        "jaeger-ui-craft",
        "High-craft visual web UI, motion, accessibility, and browser verification playbook.",
        "## Procedure\n1. Establish design tokens.\n2. Build artifact.\n3. Verify layout and accessibility.",
    )
    rt._skills_index_cache = None
    idx_first = skills_index_prompt_block(rt, workspace=rt.workspace, share_owner_context=True)
    rt._skills_index_cache = None
    idx_second = skills_index_prompt_block(rt, workspace=rt.workspace, share_owner_context=True)

    rt.memory.remember("wave3_quant_fact", "Use 4-bit MLX quantization for Apple Silicon budgets", subject="user")
    rt.learning.record(
        kind="learned_knowledge",
        summary="Wave 3 MLX quantization keeps local residency under 24 GB.",
        tags=["quantization", "wave3"],
        confidence=0.95,
        generalized=True,
    )
    rt.wiki.write_page(
        section="concepts",
        name="wave3-quantization",
        content="# Wave 3 Quantization\n4-bit MLX quantization preserves memory headroom.\n",
    )
    return {"idx_first": idx_first, "idx_second": idx_second}


def _verify_personal_life_stores(state_dir: Path, pid: str, item_id: str, trip_id: str, pack_count: int) -> dict[str, Any]:
    with FinanceStore(state_dir / "finance" / "ledger.db") as fin:
        prop = fin.get_proposal(pid)
        if prop.status != "pending" or fin.list_budgets(month="2026-05"):
            raise AssertionError(f"Finance SQLite WAL state mismatch: status={prop.status}")
    with ShoppingStore(state_dir / "shopping" / "shopping.db") as shop:
        if shop.get_watch_item(item_id).name != "Studio Monitor" or len(shop.list_price_snapshots(item_id)) != 2:
            raise AssertionError("Shopping SQLite WAL read-back mismatch")
    with TravelStore(state_dir / "travel" / "travel.db") as trav:
        if trav.get_trip(trip_id).destination != "Tokyo, JP":
            raise AssertionError("Travel SQLite WAL trip mismatch")
        if len(trav.list_segments(trip_id)) != 1 or len(trav.list_packing_items(trip_id)) != pack_count:
            raise AssertionError("Travel SQLite WAL segments/packing mismatch")
    return {"finance_pending_verified": True, "shopping_snapshots": 2, "travel_packing_items": pack_count}


def _verify_intake_and_life_briefing(scratch_dir: Path, state_dir: Path, task_board: Any) -> dict[str, Any]:
    class _LocalReader:
        source = "mail"

        def probe(self) -> str:
            return "ok"

        def init_cursor(self, lane: str) -> dict[str, Any]:
            return {"seen": 0, "lane": lane}

        def read(self, *, cursor: Any, lane: str, limit: int) -> Batch:
            seen = int((cursor or {}).get("seen", 0))
            if seen > 0 or limit <= 0:
                return Batch(source="mail", items=[], next_cursor={"seen": seen, "lane": lane}, status="ok")
            item = make_item(
                source="mail",
                source_id="w3-mail-1",
                title="Gimbal spec follow-up",
                text="Please send the torque calibration sheet by Tuesday.",
                ts=time.time() - 60,
                link="mail://w3-mail-1",
                people=[{"role": "from", "handle": "alex@example.test", "name": "Alex"}],
            )
            return Batch(source="mail", items=[item], next_cursor={"seen": 1, "lane": lane}, status="ok")

    class _LocalTriage:
        def generate(self, *, model: str, prompt: str) -> str:
            del model, prompt
            return json.dumps({
                "label": "action",
                "confidence": 0.93,
                "action": {
                    "kind": "promise",
                    "due": "2026-05-12",
                    "summary": "Send torque calibration sheet to Alex",
                    "draft": "Hi Alex, sharing the torque sheet shortly.",
                },
                "knowledge": [],
                "people": ["alex@example.test"],
            })

    intake_dir = scratch_dir / "intake_state"
    for kwargs in (
        {"state_dir": intake_dir / "bad_cloud", "triage_model": "gpt-4o", "enable_triage": True},
        {"state_dir": intake_dir / "bad_host", "triage_model": "qwen3.5:9b", "triage_host": "10.0.0.5", "enable_triage": True},
    ):
        refused = False
        try:
            IntakeRuntimeService(**kwargs)
        except CloudModelRefused:
            refused = True
        if not refused:
            raise AssertionError(f"IntakeRuntimeService failed local-only check: {kwargs}")

    svc = IntakeRuntimeService(
        state_dir=intake_dir / "ok",
        board=task_board,
        readers={"mail": _LocalReader()},
        triage_client=_LocalTriage(),
        triage_model="qwen3.5:9b",
    )
    fin_store = FinanceStore(state_dir / "finance" / "ledger.db")
    try:
        if svc.switches.enabled_count() != 0:
            raise AssertionError("Intake sources must default OFF")
        non_owner_blocked = False
        try:
            svc.set_source_enabled("mail:all", True, actor="guest:viewer")
        except PermissionError:
            non_owner_blocked = True
        if not non_owner_blocked or svc.tick()["skipped_reason"] != "no_sources_enabled":
            raise AssertionError("Intake default-OFF / owner-only guard failed")

        svc.set_source_enabled("mail:all", True, actor="owner")
        tick = svc.tick()
        if not tick["ran"] or tick["live"][0]["triaged"] != 1:
            raise AssertionError(f"Expected local intake triage to succeed: {tick}")

        routines = [{"routine_id": "r1", "name": "Morning Check", "enabled": True}]
        daily = build_life_briefing(
            horizon="daily",
            as_of="2026-05-10",
            intake_service=svc,
            task_board=task_board,
            finance_store=fin_store,
            routines_source=routines,
        )
        weekly = build_life_briefing(
            horizon="weekly",
            as_of="2026-05-10",
            intake_service=svc,
            task_board=task_board,
            finance_store=fin_store,
            routines_source=routines,
        )
        if not (daily["ok"] and weekly["ok"] and daily["days"] == 1 and weekly["days"] == 7):
            raise AssertionError("Daily/weekly life_briefing failed validation")
        if daily["sections"]["commitments"]["count"] < 1:
            raise AssertionError("Expected triaged commitment in life_briefing")
        return {
            "default_off_verified": True,
            "local_only_enforced": True,
            "daily_sources_available": len(daily["sources_available"]),
            "weekly_days": weekly["days"],
        }
    finally:
        fin_store.close()
        svc.close()


async def probe_01_core_auth_models_settings(ctx: ProbeContext) -> dict[str, Any]:
    """Probe 1 (A-02, A-09): Auth guards, model/provider endpoints & settings inspect/update/rollback."""
    st_m_u, _ = await http_json(ctx, "GET", "/v1/models")
    st_s_u, _ = await http_json(ctx, "POST", "/v1/settings/read", payload={"tab": "appearance"})
    st_p_u, _ = await http_json(ctx, "POST", "/v1/settings/read", payload={"tab": "providers"})
    if (st_m_u, st_s_u, st_p_u) != (401, 401, 401):
        raise AssertionError(f"Expected 401 unauth, got {(st_m_u, st_s_u, st_p_u)}")

    st_s_g, _ = await http_json(ctx, "POST", "/v1/settings/read", headers=ctx.guest_headers, payload={"tab": "appearance"})
    st_p_g, _ = await http_json(ctx, "POST", "/v1/settings/read", headers=ctx.guest_headers, payload={"tab": "providers"})
    if (st_s_g, st_p_g) != (403, 403):
        raise AssertionError(f"Expected 403 guest on settings, got {(st_s_g, st_p_g)}")

    st_m_o, models_body = await http_json(ctx, "GET", "/v1/models", headers=ctx.owner_headers)
    st_s_o, app_body = await http_json(ctx, "POST", "/v1/settings/read", headers=ctx.owner_headers, payload={"tab": "appearance"})
    st_p_o, prov_body = await http_json(ctx, "POST", "/v1/settings/read", headers=ctx.owner_headers, payload={"tab": "providers"})
    if (st_m_o, st_s_o, st_p_o) != (200, 200, 200) or not (models_body.get("ok") and app_body.get("ok") and prov_body.get("ok")):
        raise AssertionError("Owner model/settings endpoints failed")

    snap = inspect_settings(ctx.runtime, section="all")
    route_info = explain_active_route(ctx.runtime)
    if not (snap.get("ok") and route_info.get("ok")):
        raise AssertionError("Conversational inspect_settings or explain_active_route failed")
    if apply_settings_change(ctx.runtime, {"openai_api_key": "sk-blocked"}).get("status_code") != 403:
        raise AssertionError("Secret key mutation was not rejected with 403")

    orig_effort = ctx.runtime.routing.load().reasoning_effort
    new_effort = "high" if orig_effort != "high" else "medium"
    upd = apply_settings_change(ctx.runtime, {"reasoning_effort": new_effort, "appearance.theme": "light"}, reason="wave3_probe")
    if not (upd.get("ok") and upd.get("verified")) or not diff_saved_vs_running(ctx.runtime).get("ok"):
        raise AssertionError(f"Settings update/diff failed: {upd}")
    rb = rollback_settings(ctx.runtime, revision_id=upd["revision_id"])
    if not (rb.get("ok") and rb.get("verified")) or ctx.runtime.routing.load().reasoning_effort != orig_effort:
        raise AssertionError(f"Settings rollback failed: {rb}")
    return {
        "auth_matrix": "401_unauth/403_guest/200_owner",
        "models_count": len(models_body.get("models") or []),
        "settings_roundtrip_verified": True,
    }


async def probe_02_skill_activation_and_tools(ctx: ProbeContext) -> dict[str, Any]:
    """Probe 2 (A-09, D-01): Skill index activation + real write_file/read_file/knowledge_search tools."""
    seeded = _seed_skill_and_knowledge_fixture(ctx.state_dir, ctx.runtime)
    idx1, idx2 = seeded["idx_first"], seeded["idx_second"]
    if "<available_skills>" not in idx1 or "jaeger-ui-craft" not in idx1:
        raise AssertionError("jaeger-ui-craft missing from rendered <available_skills>")
    if idx1.index("jaeger-ui-craft") > idx1.index("aaa-01-decoy") or idx1 != idx2:
        raise AssertionError("Skill ranking or cache stability failed")

    w_res = ctx.runtime.tools.execute("write_file", {"path": "wave3_probe_note.txt", "content": "wave3 isolated tool roundtrip ok\n"})
    r_res = ctx.runtime.tools.execute("read_file", {"path": "wave3_probe_note.txt"})
    if not (w_res.ok and r_res.ok and "wave3 isolated tool roundtrip ok" in r_res.output):
        raise AssertionError("write_file / read_file roundtrip failed")

    kb_payload = _exec_tool_json(ctx.runtime, "knowledge_search", {"query": "quantization", "limit": 10})
    hit_sources = {h["source"] for h in kb_payload.get("hits") or []}
    if not (kb_payload.get("ok") and {"memory", "learning", "wiki"}.issubset(hit_sources)):
        raise AssertionError(f"knowledge_search missing expected sources: {kb_payload}")
    return {
        "jaeger_ui_craft_visible": True,
        "cache_stable": True,
        "index_chars": len(idx1),
        "knowledge_sources_hit": sorted(hit_sources),
    }


async def probe_03_personal_assistant_e2e(ctx: ProbeContext) -> dict[str, Any]:
    """Probe 3 (C-03..C-07): Finance, Shopping, Travel, Intake & Life Briefing E2E."""
    if AUTO_SPEND_ENABLED or AUTO_PURCHASE_ENABLED or AUTO_BOOKING_ENABLED:
        raise AssertionError("Fail-closed personal-life flags must all be False")

    st_a, acct_body = await http_json(
        ctx,
        "POST",
        "/v1/life/finance/accounts",
        headers=ctx.owner_headers,
        payload={"name": "Checking", "account_type": "checking", "balance_cents": 250000},
    )
    if st_a != 201:
        raise AssertionError(f"Finance account create failed: {st_a}")
    acct_id = acct_body["account"]["account_id"]

    st_tx, _ = await http_json(
        ctx,
        "POST",
        "/v1/life/finance/transactions",
        headers=ctx.owner_headers,
        payload={
            "account_id": acct_id,
            "merchant": "Market",
            "category": "groceries",
            "amount_cents": 12500,
            "occurred_at": "2026-05-05",
            "direction": "debit",
        },
    )
    if st_tx != 201:
        raise AssertionError(f"Finance transaction create failed: {st_tx}")

    prop = _exec_tool_json(
        ctx.runtime,
        "finance_propose_mutation",
        {"action": "set_budget", "payload": {"category": "groceries", "month": "2026-05", "limit_cents": 50000}, "reason": "Wave 3"},
    )
    pid = prop["proposal"]["proposal_id"]

    added = _exec_tool_json(ctx.runtime, "shopping_watchlist", {"action": "add", "name": "Studio Monitor", "merchant": "AudioCo", "target_price_cents": 29900})
    item_id = added["item"]["item_id"]
    _exec_tool_json(ctx.runtime, "shopping_watchlist", {"action": "snapshot", "item_id": item_id, "price_cents": 34900})
    _exec_tool_json(ctx.runtime, "shopping_watchlist", {"action": "snapshot", "item_id": item_id, "price_cents": 28900})

    trip = _exec_tool_json(ctx.runtime, "travel_itinerary", {"action": "create_trip", "name": "Tokyo Summit", "destination": "Tokyo, JP", "start_date": "2026-09-10", "end_date": "2026-09-15"})
    trip_id = trip["trip"]["trip_id"]
    _exec_tool_json(
        ctx.runtime,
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
        },
    )
    pack = _exec_tool_json(ctx.runtime, "travel_itinerary", {"action": "packing_generate", "trip_id": trip_id, "climate": "rainy", "international": True})

    wal_meta = _verify_personal_life_stores(ctx.state_dir, pid, item_id, trip_id, int(pack["count"]))

    st_early, _ = await http_json(ctx, "POST", f"/v1/life/finance/proposals/{pid}/apply", headers=ctx.owner_headers)
    st_app, _ = await http_json(ctx, "POST", f"/v1/life/finance/proposals/{pid}/approve", headers=ctx.owner_headers)
    st_apply, _ = await http_json(ctx, "POST", f"/v1/life/finance/proposals/{pid}/apply", headers=ctx.owner_headers)
    if (st_early, st_app, st_apply) != (403, 200, 200):
        raise AssertionError(f"Finance approval gate mismatch: {(st_early, st_app, st_apply)}")

    st_pay, _ = await http_json(ctx, "POST", "/v1/life/finance/pay", headers=ctx.owner_headers, payload={"amount_cents": 100})
    st_buy, _ = await http_json(ctx, "POST", "/v1/life/shopping/purchase", headers=ctx.owner_headers, payload={"item_id": item_id})
    st_book, _ = await http_json(ctx, "POST", "/v1/life/travel/book", headers=ctx.owner_headers, payload={"trip_id": trip_id})
    if (st_pay, st_buy, st_book) != (403, 403, 403):
        raise AssertionError(f"Fail-closed personal life endpoints must return 403, got {(st_pay, st_buy, st_book)}")

    st_alerts, alerts_body = await http_json(ctx, "GET", "/v1/life/shopping/alerts", headers=ctx.owner_headers)
    st_brief, brief_body = await http_json(ctx, "GET", f"/v1/life/travel/trips/{trip_id}/brief", headers=ctx.owner_headers)
    if st_alerts != 200 or not alerts_body.get("price_alerts") or st_brief != 200 or not brief_body.get("confirmations"):
        raise AssertionError("Shopping alerts or travel brief HTTP read-back failed")

    intake_meta = _verify_intake_and_life_briefing(ctx.scratch_dir, ctx.state_dir, ctx.runtime.task_board)
    return {**wal_meta, **intake_meta, "fail_closed_403": ["finance/pay", "shopping/purchase", "travel/book"]}


async def probe_04_core_groups_and_relay(ctx: ProbeContext) -> dict[str, Any]:
    """Probe 4 (B-04): Native Core /v1/groups CRUD, member ops, hop/loop/E-Stop 423 & WAL durability."""
    st_unauth, _ = await http_json(ctx, "GET", "/v1/groups")
    st_guest, _ = await http_json(ctx, "GET", "/v1/groups", headers=ctx.guest_headers)
    if (st_unauth, st_guest) != (401, 403):
        raise AssertionError(f"Expected 401/403 on /v1/groups, got {(st_unauth, st_guest)}")

    st_c, _ = await http_json(
        ctx,
        "POST",
        "/v1/groups",
        headers=ctx.owner_headers,
        payload={"group_id": "w3-room", "name": "Wave 3 Room", "max_hops": 2, "members": [{"member_id": "jaeger", "kind": "agent", "role": "owner"}]},
    )
    if st_c != 201:
        raise AssertionError(f"Create group failed: {st_c}")

    st_add, add_b = await http_json(ctx, "POST", "/v1/groups/w3-room/members", headers=ctx.owner_headers, payload={"member_id": "reviewer", "kind": "agent"})
    st_rem, rem_b = await http_json(ctx, "DELETE", "/v1/groups/w3-room/members/reviewer", headers=ctx.owner_headers)
    if st_add != 200 or len(add_b["group"]["members"]) != 2 or st_rem != 200 or len(rem_b["group"]["members"]) != 1:
        raise AssertionError("Group member add/remove failed")

    st_r1, r1 = await http_json(
        ctx,
        "POST",
        "/v1/groups/w3-room/relay",
        headers=ctx.owner_headers,
        payload={"sender_id": "agent-a", "content": "Handoff @agent-b", "hop_count": 0, "relay_chain": [], "idempotency_key": "w3-k1"},
    )
    st_rep, rep = await http_json(
        ctx,
        "POST",
        "/v1/groups/w3-room/relay",
        headers=ctx.owner_headers,
        payload={"sender_id": "agent-a", "content": "Handoff @agent-b", "hop_count": 0, "relay_chain": [], "idempotency_key": "w3-k1"},
    )
    st_loop, loop_b = await http_json(
        ctx,
        "POST",
        "/v1/groups/w3-room/relay",
        headers=ctx.owner_headers,
        payload={"sender_id": "agent-a", "content": "Loop", "hop_count": 1, "relay_chain": ["agent-a"]},
    )
    st_hop, hop_b = await http_json(
        ctx,
        "POST",
        "/v1/groups/w3-room/relay",
        headers=ctx.owner_headers,
        payload={"sender_id": "agent-c", "content": "Too far", "hop_count": 2, "relay_chain": ["agent-a", "agent-b"]},
    )
    if (st_r1, st_rep, st_loop, st_hop) != (201, 200, 409, 409):
        raise AssertionError(f"Relay guard statuses mismatch: {(st_r1, st_rep, st_loop, st_hop)}")
    if not (r1["message"]["hop_count"] == 1 and rep["replayed"] is True and loop_b["code"] == "relay_loop_detected" and hop_b["code"] == "hop_limit_exceeded"):
        raise AssertionError("Relay guard payload invariants failed")

    ctx.runtime.governor.trigger_estop("wave3_relay_estop_test")
    try:
        st_estop, estop_b = await http_json(
            ctx,
            "POST",
            "/v1/groups/w3-room/relay",
            headers=ctx.owner_headers,
            payload={"sender_id": "agent-b", "content": "Blocked", "hop_count": 1, "relay_chain": ["agent-a"]},
        )
    finally:
        ctx.runtime.governor.release_estop()
    if st_estop != 423 or estop_b.get("code") != "estop_active":
        raise AssertionError(f"Expected 423 estop_active on relay, got {st_estop} {estop_b}")

    loaded = CoreGroupStore(ctx.runtime.store.db_path).get_group("w3-room")
    if loaded is None or loaded["message_count"] < 1:
        raise AssertionError("CoreGroupStore fresh WAL read-back failed")
    return {"group_id": "w3-room", "wal_message_count": loaded["message_count"], "estop_423_verified": True}
