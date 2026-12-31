"""One personal-activity admission per tick. Owner-requested jobs use their own queues."""

from __future__ import annotations

import asyncio
import sqlite3
import time
from typing import Any

from ..awake_policy import budget_reason, pause_reason
from .predictive_synthesis import discover_work_plans, predictive_synthesis_tick


def _state(rt: Any) -> dict[str, Any]:
    return {**rt.store.awake.snapshot(), **rt.coordinator.activity_counts()}


def _reflect(rt: Any) -> str:
    # A suggestion is observable only in Awake. No chat, memory, notification or worker.
    return (
        "review_available" if rt._list_autonomous_work_items() else "nothing_to_review"
    )


def _eligible(rt: Any, revision: int) -> bool:
    current = _state(rt)
    return (
        current["revision"] == revision
        and not pause_reason(current, rt.governor.snapshot())
        and rt.authorized_grants.get_settings().owner_autonomy
    )


async def _choose(
    rt: Any, ctx: dict[str, Any], mode: str, revision: int
) -> tuple[str, dict[str, Any]]:
    if mode == "reflect":
        return await asyncio.to_thread(_reflect, rt), {}
    if mode == "explore":
        outcome = await asyncio.to_thread(predictive_synthesis_tick, rt, ctx)
        return ("local_pattern" if outcome else "no_pattern"), {}
    if not rt.authorized_grants.get_settings().owner_autonomy:
        if mode == "adaptive":
            return await asyncio.to_thread(_reflect, rt), {}
        return "permission_required", {}
    if mode == "adaptive" and not await asyncio.to_thread(
        rt._list_autonomous_work_items
    ):
        return "nothing_to_review", {}
    if mode == "configured":
        await asyncio.to_thread(discover_work_plans, rt, ctx)
        if not await asyncio.to_thread(_eligible, rt, revision):
            return "preempted", {}
        await asyncio.to_thread(predictive_synthesis_tick, rt, ctx)
    # Discovery can outlive an owner pause, a grant or an available inference slot.
    if not await asyncio.to_thread(_eligible, rt, revision):
        return "preempted", {}
    if mode == "configured":
        outcome = await rt.initiative.evaluate_tick(ctx)
    else:
        outcome = await rt.initiative.evaluate_tick(ctx, goals_only=True)
    if outcome.get("acted"):
        bus = getattr(rt, "global_bus", None)
        if bus is not None and hasattr(bus, "publish"):
            bus.publish("initiative.action", {
                "action_id": str(outcome.get("action_id") or ""),
                "kind": str(outcome.get("kind") or "initiative"),
                "reason": str(outcome.get("reason") or ""),
                "summary": str(outcome.get("summary") or outcome.get("reason") or "Autonomous check-in"),
            })
        return "dispatched", outcome
    return "no_action", {}


async def companion_tick(rt: Any, ctx: dict[str, Any]) -> dict[str, Any]:
    try:
        return await _admit_tick(rt, ctx)
    except (sqlite3.Error, OSError):
        # Fail closed even when reservation or settlement itself cannot be written.
        # The existing loop retries at its normal interval. Never reissue work here.
        return {"acted": False, "reason": "storage_error"}


async def _admit_tick(rt: Any, ctx: dict[str, Any]) -> dict[str, Any]:
    repo = rt.store.awake
    trigger = str(ctx.get("trigger", ""))
    state = await asyncio.to_thread(_state, rt)
    started = time.time()
    if reason := (
        pause_reason(state, rt.governor.snapshot())
        or budget_reason(state, trigger, started)
    ):
        return {"acted": False, "reason": reason}
    revision = state["revision"]
    if reason := await asyncio.to_thread(
        repo.reserve_check, revision, trigger, started
    ):
        return {"acted": False, "reason": reason}
    # Owner work and permission changes take precedence even while waiting on SQLite.
    current = await asyncio.to_thread(_state, rt)
    if current["revision"] != revision or pause_reason(current, rt.governor.snapshot()):
        await asyncio.to_thread(repo.finish_check, started, "preempted")
        return {"acted": False, "reason": "preempted"}
    mode = state["settings"]["idle_activity"]
    try:
        decision, result = await _choose(rt, ctx, mode, revision)
    except (OSError, ValueError, RuntimeError, sqlite3.Error):
        # Persist a fixed label, never private provider details.
        await asyncio.to_thread(repo.finish_check, started, "error")
        return {"acted": False, "reason": "error"}
    await asyncio.to_thread(repo.finish_check, started, decision)
    if mode == "configured" and decision == "no_action":
        # Only this budgeted tick can spend its remaining idle slot on the game.
        ctx["_idle_revision"] = revision
    return result or {"acted": False, "reason": decision}


def idle_game_tick(rt: Any, ctx: dict[str, Any]) -> dict[str, Any] | None:
    if "_idle_revision" not in ctx:
        return None
    state = _state(rt)
    if (
        state["revision"] == ctx.pop("_idle_revision")
        and not pause_reason(state, rt.governor.snapshot())
        and rt.authorized_grants.get_settings().owner_autonomy
    ):
        return rt.minecraft.act("idle_tick")
    return None
