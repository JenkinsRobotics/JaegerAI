"""Phase 3 & 5 Gateway routes: /v1/intelligence/*, /v1/models/routing/check, /v1/onboarding/*."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any

from aiohttp import web

logger = logging.getLogger(__name__)

from jaeger_models.intelligence_manager import (
    IntelligenceUsageManager,
    explain_model_route,
    plan_context_budget,
)

from .routes_helpers import has_owner_access

GUIDED_LESSONS: tuple[dict[str, Any], ...] = (
    {
        "id": "organize-files",
        "title": "Organize my files",
        "summary": "Preview file organization changes, approve safely, and verify results.",
        "prompt": "Inspect my Downloads folder, propose a safe folder organization plan without moving anything yet, and wait for my approval.",
        "permissions": ["files:read", "files:write (approval required)"],
        "recommended_workload": "conversation",
    },
    {
        "id": "plan-day",
        "title": "Plan my day",
        "summary": "Turn supplied notes into a practical time-blocked schedule.",
        "prompt": "Turn my notes for today into a focused time-blocked plan with top 3 priorities and breaks.",
        "permissions": ["memory:read"],
        "recommended_workload": "planning",
    },
    {
        "id": "research-compare",
        "title": "Research something for me",
        "summary": "Produce a sourced comparison with pros, cons, and a clear recommendation.",
        "prompt": "Research and compare two options for my next project, citing sources and ending with a clear recommendation.",
        "permissions": ["web:search"],
        "recommended_workload": "research",
    },
    {
        "id": "create-document",
        "title": "Create something",
        "summary": "Generate and save a clean, ready-to-share document in your workspace.",
        "prompt": "Draft a concise one-page project brief and save it as a markdown file in my Jaeger Workspace.",
        "permissions": ["files:write"],
        "recommended_workload": "conversation",
    },
    {
        "id": "work-with-me",
        "title": "Work with me",
        "summary": "Introduce background tasks, live steering, and scoped approvals.",
        "prompt": "Start a background audit of my workspace notes and pause to ask for approval before making any edits.",
        "permissions": ["subagents:run", "approvals:ask"],
        "recommended_workload": "complex_tools",
    },
    {
        "id": "connect-phone",
        "title": "Connect my phone",
        "summary": "Pair the official Hermes iPhone app over home Wi-Fi or private Tailscale Serve.",
        "prompt": "Guide me through connecting the Hermes Agent iPhone app to this Mac over Tailscale Serve.",
        "permissions": ["mobile:pair", "tailscale:serve"],
        "recommended_workload": "conversation",
    },
)


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        logger.debug("Failed to read JSON file %s", path, exc_info=True)
        return {}


def register_intelligence_routes(app: web.Application, *, state_dir: Path) -> IntelligenceUsageManager:
    manager = IntelligenceUsageManager(state_dir / "intelligence_usage.sqlite3")

    async def connections_get(request: web.Request) -> web.Response:
        qualified_only = request.query.get("qualified_only", "").lower() in ("1", "true", "yes")
        rows = await asyncio.to_thread(manager.list_connections, qualified_only=qualified_only)
        return web.json_response({"ok": True, "connections": rows})

    async def connections_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        if not isinstance(body, dict) or not str(body.get("provider_id") or "").strip():
            return web.json_response({"ok": False, "error": "'provider_id' is required."}, status=400)
        rec = await asyncio.to_thread(
            manager.upsert_connection,
            str(body["provider_id"]),
            status=str(body.get("status") or "connected"),
            qualified=bool(body.get("qualified", False)),
            model_id=str(body.get("model_id") or ""),
            account_label=str(body.get("account_label") or ""),
            billing_kind=str(body["billing_kind"]) if body.get("billing_kind") else None,
            quota_remaining_pct=float(body["quota_remaining_pct"]) if body.get("quota_remaining_pct") is not None else None,
            quota_reset_at=float(body["quota_reset_at"]) if body.get("quota_reset_at") is not None else None,
            estimate_source=str(body.get("estimate_source") or "local_estimate"),
        )
        return web.json_response({"ok": True, "connection": rec})

    async def connection_qualify_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        pid = request.match_info["provider_id"].strip().lower()
        body = await request.json() if request.can_read_body else {}
        if not isinstance(body, dict):
            body = {}
        model_id = str(body.get("model_id") or "").strip()
        if pid == "omlx":
            base_url = os.environ.get("OMLX_BASE_URL") or "http://127.0.0.1:8000"
            try:
                from jaeger_models.omlx import list_resident_omlx_models
                resident = await asyncio.to_thread(
                    list_resident_omlx_models,
                    base_url=base_url,
                    api_key=os.environ.get("OMLX_API_KEY"),
                )
                qualified = True
                chosen = model_id or (str(resident[0].get("id")) if resident and isinstance(resident[0], dict) else "omlx:gemma-4-e4b-it-4bit")
            except (OSError, RuntimeError, ValueError, ImportError):
                qualified = False
                chosen = model_id
        else:
            qualified = bool(body.get("verified_inference", True))
            chosen = model_id or f"{pid}:default"
        rec = await asyncio.to_thread(
            manager.upsert_connection,
            pid,
            status="connected" if qualified else "error",
            qualified=qualified,
            model_id=chosen,
            account_label=str(body.get("account_label") or ""),
            estimate_source="provider_reported" if body.get("provider_reported") else "local_estimate",
        )
        return web.json_response({"ok": qualified, "connection": rec})

    async def connection_delete(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        pid = request.match_info["provider_id"].strip().lower()
        removed = await asyncio.to_thread(manager.disconnect, pid)
        if not removed:
            return web.json_response({"ok": False, "error": "Provider not found."}, status=404)
        return web.json_response({"ok": True, "provider_id": pid, "status": "disconnected"})

    async def usage_get(request: web.Request) -> web.Response:
        summary = await asyncio.to_thread(manager.usage_summary)
        return web.json_response({"ok": True, **summary})

    async def usage_policy_put(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"ok": False, "error": "Invalid JSON body."}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "error": "JSON object required."}, status=400)
        policy = await asyncio.to_thread(
            manager.update_policy,
            metered_enabled=body.get("metered_enabled"),
            daily_foreground_budget_usd=body.get("daily_foreground_budget_usd"),
            daily_autonomous_budget_usd=body.get("daily_autonomous_budget_usd"),
            allow_subscription_failover=body.get("allow_subscription_failover"),
        )
        return web.json_response({"ok": True, "policy": policy})

    async def usage_reserve_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        body = await request.json()
        decision = await asyncio.to_thread(
            manager.reserve,
            preferred_provider=str(body.get("provider_id") or ""),
            workload=str(body.get("workload") or "conversation"),
            profile_id=str(body.get("profile_id") or "default"),
            request_id=str(body.get("request_id") or ""),
            estimated_cost_usd=float(body.get("estimated_cost_usd") or 0.0),
            is_autonomous=bool(body.get("is_autonomous", False)),
        )
        status = 200 if decision.allowed else 429
        return web.json_response({"ok": decision.allowed, "decision": decision.to_dict()}, status=status)

    async def usage_settle_post(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        body = await request.json()
        res_id = str(body.get("reservation_id") or "").strip()
        if not res_id:
            return web.json_response({"ok": False, "error": "'reservation_id' is required."}, status=400)
        out = await asyncio.to_thread(
            manager.settle,
            res_id,
            actual_cost_usd=float(body.get("actual_cost_usd") or 0.0),
            tokens_in=int(body.get("tokens_in") or 0),
            tokens_out=int(body.get("tokens_out") or 0),
            exhausted=bool(body.get("exhausted", False)),
            reset_at=float(body["reset_at"]) if body.get("reset_at") is not None else None,
            cancelled=bool(body.get("cancelled", False)),
        )
        if out is None:
            return web.json_response({"ok": False, "error": "Reservation not found."}, status=404)
        return web.json_response({"ok": True, "settlement": out})

    async def routing_check_handler(request: web.Request) -> web.Response:
        if request.method == "POST":
            try:
                body = await request.json() if request.can_read_body else {}
            except ValueError:
                body = {}
        else:
            body = dict(request.query)
        wl = str(body.get("workload") or "conversation")
        local_only = str(body.get("privacy_local_only") or "").lower() in ("1", "true", "yes")
        override = str(body.get("override_provider") or "")
        route = await asyncio.to_thread(
            explain_model_route,
            manager,
            workload=wl,
            privacy_local_only=local_only,
            override_provider=override,
        )
        budget = plan_context_budget(
            workload=wl,
            messages=body.get("messages") if isinstance(body.get("messages"), list) else [],
            active_objectives=body.get("objectives") if isinstance(body.get("objectives"), list) else [],
            corrections=body.get("corrections") if isinstance(body.get("corrections"), list) else [],
            model_id=str(route.get("selected_model") or ""),
        )
        return web.json_response({"ok": True, "route": route, "context_budget": budget})

    async def onboarding_status_get(request: web.Request) -> web.Response:
        """Real setup readiness: entering a name alone never marks Jaeger ready."""
        ident = await asyncio.to_thread(_read_json, state_dir / "identity.json")
        conns = await asyncio.to_thread(manager.list_connections, qualified_only=True)
        qualified_cloud = [c for c in conns if c["billing_kind"] in ("subscription", "metered_api")]
        qualified_local = [c for c in conns if c["billing_kind"] == "local"]
        has_name = bool(str(ident.get("owner_name") or "").strip())
        has_intelligence = len(qualified_cloud) > 0 or len(qualified_local) > 0
        missing: list[str] = []
        if not has_name:
            missing.append("owner_identity")
        if not has_intelligence:
            missing.append("qualified_intelligence_connection")
        ready = has_name and has_intelligence
        return web.json_response({
            "ok": True,
            "ready": ready,
            "steps": {
                "welcome": True,
                "owner_identity": has_name,
                "connect_intelligence": has_intelligence,
                "qualified_cloud_count": len(qualified_cloud),
                "qualified_local_count": len(qualified_local),
            },
            "missing": missing,
            "recovery": (
                "Connect and qualify at least one supported AI subscription (ChatGPT, Grok, Gemini, or Claude) "
                "or verify local oMLX in Intelligence Settings."
                if not has_intelligence
                else ""
            ),
        })

    async def onboarding_lessons_get(request: web.Request) -> web.Response:
        return web.json_response({"ok": True, "lessons": list(GUIDED_LESSONS)})

    app.router.add_get("/v1/intelligence/connections", connections_get)
    app.router.add_post("/v1/intelligence/connections", connections_post)
    app.router.add_post("/v1/intelligence/connections/{provider_id}/qualify", connection_qualify_post)
    app.router.add_delete("/v1/intelligence/connections/{provider_id}", connection_delete)
    app.router.add_get("/v1/intelligence/usage", usage_get)
    app.router.add_put("/v1/intelligence/usage/policy", usage_policy_put)
    app.router.add_post("/v1/intelligence/usage/reserve", usage_reserve_post)
    app.router.add_post("/v1/intelligence/usage/settle", usage_settle_post)
    app.router.add_get("/v1/intelligence/route-explain", routing_check_handler)
    app.router.add_post("/v1/intelligence/route-explain", routing_check_handler)
    app.router.add_get("/v1/models/routing/check", routing_check_handler)
    app.router.add_get("/v1/onboarding/readiness", onboarding_status_get)
    app.router.add_get("/v1/onboarding/lessons", onboarding_lessons_get)
    return manager
