"""Phase 3 & 5 Gateway routes: /v1/intelligence/*, /v1/models/routing/check, /v1/onboarding/*."""

from __future__ import annotations

import asyncio
import json
import logging
import math
from pathlib import Path
from typing import Any

import httpx
from aiohttp import web

logger = logging.getLogger(__name__)

from jaeger_models.intelligence_manager import (
    IntelligenceUsageManager,
    evaluate_subscription_pools,
    explain_model_route,
    plan_context_budget,
)

from .routes_helpers import has_owner_access, owner_local_only
from .plan_access import PlanAccess
from .xai_access import XaiAccess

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


def register_intelligence_routes(
    app: web.Application, *, state_dir: Path, access=None, xai_access=None, routing_updater=None,
) -> IntelligenceUsageManager:
    access = access or PlanAccess(state_dir)
    manager = access.manager
    xai = xai_access or XaiAccess(state_dir, manager=manager)
    app.on_cleanup.append(access.stop)
    app.on_cleanup.append(xai.stop)

    def activate(model_id):
        if routing_updater:
            routing_updater({"primary": model_id, "primary_pinned": False, "routing_mode": "primary_fallback"})

    def local_owner(request):
        return (has_owner_access(request) and owner_local_only(request)
                and request.host.split(":")[0] in ("localhost", "127.0.0.1")
                and not any(h in request.headers for h in ("Forwarded", "X-Forwarded-For", "Tailscale-User-Login"))
                and request.headers.get("Origin") in (None, "http://" + request.host, "https://" + request.host))

    async def connections_get(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            raise web.HTTPForbidden()
        qualified_only = request.query.get("qualified_only", "").lower() in ("1", "true", "yes")
        rows = await asyncio.to_thread(manager.list_connections, qualified_only=qualified_only)
        usage = await asyncio.to_thread(manager.usage_summary)
        advisories = evaluate_subscription_pools(rows, usage.get("by_provider"))
        return web.json_response(
            {
                "ok": True,
                "connections": rows,
                "pool_advisories": advisories,
                "sign_in": access.status,
                "grok_sign_in": xai.status_dict(),
            }
        )

    async def connections_post(request: web.Request) -> web.Response:
        if not local_owner(request):
            raise web.HTTPForbidden()
        if request.content_type != "application/json":
            return web.json_response({"ok": False, "error": "Use the supported subscription sign-in flow."}, status=400)
        body = await request.json()
        if body == {"provider_id": "chatgpt", "action": "sign_in"}:
            url = await access.begin(activate)
            return web.json_response({"ok": True, "url": url}, headers={"Cache-Control": "no-store"})
        if body == {"provider_id": "grok", "action": "sign_in"}:
            try:
                info = await xai.begin_device_login()
            except Exception as exc:  # noqa: BLE001
                logger.warning("xAI OAuth sign-in start failed: %s", exc, exc_info=True)
                return web.json_response({"ok": False, "error": str(exc)}, status=502)
            return web.json_response({"ok": True, **info}, headers={"Cache-Control": "no-store"})
        return web.json_response({"ok": False, "error": "Use the supported subscription sign-in flow."}, status=400)

    async def connection_qualify_post(request: web.Request) -> web.Response:
        if not local_owner(request):
            raise web.HTTPForbidden()
        if request.match_info["provider_id"] != "chatgpt":
            return web.json_response({"ok": False, "error": "Unsupported plan verification."}, status=422)
        if request.content_type != "application/json" or await request.json() != {"action": "verify"}:
            return web.json_response({"ok": False, "error": "Only a live connection check can verify a plan."}, status=400)
        try:
            rec = await asyncio.to_thread(access.qualify)
            await asyncio.to_thread(activate, rec["model_id"])
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, httpx.HTTPError):
            return web.json_response({"ok": False, "error": "Check sign-in, allowance and tool access."}, status=422)
        return web.json_response({"ok": True, "connection": rec})

    async def connection_delete(request: web.Request) -> web.Response:
        if not local_owner(request):
            raise web.HTTPForbidden()
        pid = request.match_info["provider_id"].strip().lower()
        if pid == "chatgpt":
            await access.stop()
            revoked = await asyncio.to_thread(access.disconnect)
            return web.json_response({"ok": True, "remote_revoked": revoked, "status": "disconnected"})
        if pid == "grok":
            await xai.stop()
            await asyncio.to_thread(xai.disconnect)
            return web.json_response({"ok": True, "provider_id": "grok", "status": "disconnected"})
        if not await asyncio.to_thread(manager.disconnect, pid):
            raise web.HTTPNotFound()
        return web.json_response({"ok": True, "provider_id": pid, "status": "disconnected"})

    async def usage_get(request: web.Request) -> web.Response:
        if not has_owner_access(request):
            raise web.HTTPForbidden()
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
        for key, value in body.items():
            if key in ("metered_enabled", "allow_subscription_failover"):
                if type(value) is not bool:
                    raise web.HTTPBadRequest(text="A boolean is required.")
            elif key not in ("daily_foreground_budget_usd", "daily_autonomous_budget_usd") or (
                type(value) not in (int, float) or not math.isfinite(value) or value < 0
            ):
                raise web.HTTPBadRequest(text="Invalid budget.")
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
        if not has_owner_access(request):
            return web.json_response({"ok": False, "error": "Owner authentication required."}, status=403)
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
        qualified_cloud = [c for c in conns if c["billing_kind"] == "subscription" and not c["suspended"]]
        qualified_local = [c for c in conns if c["billing_kind"] == "local"]
        has_name = str(ident.get("owner_name") or "").strip().lower() not in ("", "owner")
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
                "Open Settings → Providers and verify your plan."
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
