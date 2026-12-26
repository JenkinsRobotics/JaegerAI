"""Cognition heartbeat, Day-1 onboarding, return briefing, and awareness snapshots."""

from __future__ import annotations

import json
import time
from typing import Any, Mapping

from jaeger_memory import export_memory_markdown

from ..store import resolve_dispatch_session_id
from .memory_wiki_service import discover_skills
from .model_catalog_service import update_routing
from .system_soak_service import record_soak_sample
from .tool_apple_integration import sample_passive_presence
import logging

logger = logging.getLogger(__name__)


def cognition_heartbeat(rt: Any, _ctx: dict[str, Any]) -> dict[str, Any]:
    """Lightweight proactive cognitive tick updating scheduler, reminders & channel awareness."""
    for rem in rt.reminders.claim_due():
        rt.global_bus.publish("reminder.fired", rem.to_dict())
        rt.world.record_perception(
            modality="reminder",
            kind="oneshot_due",
            payload={"summary": f"Reminder due: {rem.message[:160]}", **rem.to_dict()},
            salience=0.9,
        )
    pending = len(rt.store.list_scheduled_jobs(resolve_dispatch_session_id(rt), status="pending"))
    record_soak_sample(rt, min_interval_s=300.0)
    sample_passive_presence(rt, min_interval_s=120.0)
    rt.world.observe(
        domain="system",
        key="scheduler_heartbeat",
        value={
            "pending_jobs": pending,
            "browser": rt.browser_manager.status(),
            "channels": rt.channels.status(),
            "initiative": rt.initiative.status(),
        },
        source="cognition_heartbeat",
    )
    return {"acted": False}


def onboarding_status(rt: Any) -> dict[str, Any]:
    ident = rt.identity.get().to_dict()
    owner_name = str(ident.get("owner_name") or "").strip()
    identity_customized = bool(owner_name and owner_name.lower() != "owner")
    marker = rt.state_dir / "onboarding.json"
    completed_meta: dict[str, Any] = {}
    if marker.is_file():
        try:
            completed_meta = json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            completed_meta = {}
    routing = rt.routing.load().to_dict()
    skills = discover_skills(rt)
    adapters = [a for a in (rt.channels.status().get("configured_adapters") or []) if a != "local_log"]
    droid_obs = rt.droid.observe()
    devs = droid_obs.get("devices") or {}
    droid_available = bool(devs.get("gimbal_camera") or devs.get("cameras"))
    goals = rt.learning.list_goals(status="active")
    next_steps: list[str] = []
    if not identity_customized:
        next_steps.append("Introduce yourself (`PUT /v1/identity` or `POST /v1/onboarding/complete`).")
    if not routing.get("primary"):
        next_steps.append("Pick your preferred primary model (`./jaeger model <id>` or `./jaeger model routing`).")
    if not goals:
        next_steps.append("Give Jaeger a first multi-day goal so it can help proactively.")
    if not adapters:
        next_steps.append("Optionally connect Telegram, Discord, Slack, or iMessage (`./jaeger channels setup`).")
    return {
        "completed": bool(identity_customized and routing.get("primary") and completed_meta.get("completed_at")),
        "plan_verified": any(row["billing_kind"] == "subscription" and not row["suspended"]
                             for row in rt.plan_access.manager.list_connections(qualified_only=True))
                         if hasattr(rt, "plan_access") else False,
        "completed_at": completed_meta.get("completed_at"),
        "identity": ident,
        "identity_customized": identity_customized,
        "model_routing": routing,
        "starter_skills_count": len(skills),
        "channels_configured": adapters,
        "active_goals_count": len(goals),
        "droid_available": droid_available,
        "living_avatar_configured": bool(rt.avatar_link.token),
        "autonomy_enabled": bool(rt.initiative.status().get("config", {}).get("enabled", True)),
        "next_steps": next_steps,
    }


def complete_onboarding(rt: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    ident_updates = {
        k: str(payload[k]).strip()
        for k in ("owner_name", "ai_name", "personality", "mission", "voice_id")
        if k in payload and str(payload[k]).strip()
    }
    if ident_updates:
        rt.identity.update(**ident_updates)

    routing_updates: dict[str, Any] = {}
    for src, dst in (
        ("primary_model", "primary"),
        ("background_model", "background"),
        ("vision_model", "vision"),
        ("fallback_model", "fallback"),
    ):
        if src in payload:
            routing_updates[dst] = str(payload[src] or "").strip()
    if routing_updates:
        update_routing(rt, routing_updates)

    first_goal = str(payload.get("first_goal") or "").strip()
    if first_goal:
        rt.learning.upsert_goal(
            domain=str(payload.get("first_goal_domain") or "general").strip() or "general",
            title=first_goal,
            priority=int(payload.get("first_goal_priority") or 1),
            notes="Created during Day-1 onboarding.",
        )

    if "autonomy_enabled" in payload:
        rt.initiative.update_config(enabled=bool(payload["autonomy_enabled"]))

    marker = rt.state_dir / "onboarding.json"
    marker.write_text(
        json.dumps({"completed_at": time.time(), "version": 1}, indent=2) + "\n",
        encoding="utf-8",
    )
    try:
        export_memory_markdown(rt.memory, rt.state_dir, identity_profile=rt.identity.get().to_dict())
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
    return onboarding_status(rt)


def return_briefing(rt: Any) -> dict[str, Any]:
    ident = rt.identity.get().to_dict()
    actions = rt.initiative.list_actions(limit=10)
    goals = [g.to_dict() for g in rt.learning.list_goals(status="active")]
    approvals = rt.store.list_pending_approvals()
    pending_jobs = rt.store.list_scheduled_jobs(resolve_dispatch_session_id(rt), status="pending")
    routing = rt.routing.load().to_dict()
    ai_name = str(ident.get("ai_name") or "Jaeger")
    owner_name = str(ident.get("owner_name") or "Owner")
    lines = [f"Welcome back, {owner_name}. Here is {ai_name}'s quick status:"]
    if actions:
        lines.append(f"- Recent self-actions ({len(actions)}): latest was [{actions[0]['kind']}] {actions[0]['summary']}")
    else:
        lines.append("- No autonomous actions ran while you were out.")
    if goals:
        lines.append(f"- Active goals ({len(goals)}): top focus is '{goals[0]['title']}'.")
    if approvals:
        lines.append(f"- Awaiting your approval: {len(approvals)} item(s).")
    if pending_jobs:
        lines.append(f"- Scheduled jobs queued: {len(pending_jobs)}.")
    return {
        "identity": {"ai_name": ai_name, "owner_name": owner_name},
        "summary": "\n".join(lines),
        "recent_actions": actions,
        "active_goals": goals,
        "pending_approvals_count": len(approvals),
        "pending_approvals": approvals[:10],
        "pending_scheduled_jobs_count": len(pending_jobs),
        "routing": routing,
        "autonomy": rt.initiative.status(),
    }


def awareness_brief(rt: Any, *, stable_prefix: bool = False) -> str:
    """Build a compact (~220 token) live self-awareness snapshot for prompt injection."""
    return rt.world.build_awareness_brief(
        governor=rt.governor.snapshot(),
        droid=rt.droid.observe(),
        minecraft=rt.minecraft.observe() if getattr(rt, "minecraft", None) is not None else {},
        goals=[g.to_dict() for g in rt.learning.list_goals(status="active")[:4]],
        recent_actions=rt.initiative.list_actions(limit=3),
        stable_ram=stable_prefix,
    )


def awareness_state(rt: Any) -> dict[str, Any]:
    return {
        "brief": awareness_brief(rt),
        "recent_reflections": rt.reflector.recent(limit=10),
        "droid_reflex": rt.droid.reflex.status(),
        "world_perceptions": [p.to_dict() for p in rt.world.recent_perceptions(limit=10)],
        "global_event_seq": rt.global_bus.latest_seq(),
    }
