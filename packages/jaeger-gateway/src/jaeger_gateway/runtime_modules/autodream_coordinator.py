"""Autonomous goal worker dispatch, AutoDream consolidation, and maintenance steps."""

from __future__ import annotations

import re
import time
from typing import Any, Mapping

from jaeger_cognition.initiative import text_overlap_ratio
from jaeger_contracts import AutonomyMode, SandboxProfile

from ..store import AGENT_SESSION_ID, resolve_dispatch_session_id
from .assignment_coordinator import extract_turn_evidence, on_goal_status_changed
from .bot_dm_service import post_proactive_chat_briefing
from .memory_wiki_service import sync_memory_md
from .predictive_synthesis import predictive_synthesis_context
from .turn_model_router import record_turn_telemetry
import logging

logger = logging.getLogger(__name__)


def list_autonomous_work_items(rt: Any) -> list[dict[str, Any]]:
    """Continue explicitly authorized goals not owned by the dependency-aware Task Board."""
    running_goal_ids: set[str] = set()
    try:
        for a in rt.subagents.list_agents(include_completed=False, limit=24):
            if a.get("status") == "running" and a.get("goal_id"):
                running_goal_ids.add(str(a["goal_id"]))
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)

    items: list[dict[str, Any]] = []
    now_ts = time.time()
    board_owned_goals: set[str] = set()
    try:
        board_owned_goals = rt.task_board.list_open_goal_ids()
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)

    for g in rt.learning.list_goals(status="active"):
        d = g.to_dict()
        gid = str(d.get("goal_id") or "")
        if gid and (gid in running_goal_ids or gid in board_owned_goals):
            continue
        cp = d.get("checkpoint") if isinstance(d.get("checkpoint"), Mapping) else {}
        if cp.get("source") == "auto_promoted":
            continue
        next_eligible = float(cp.get("next_eligible_at") or 0.0)
        if next_eligible > now_ts:
            continue
        recent_bursts = [
            float(ts) for ts in (cp.get("burst_timestamps_24h") or [])
            if isinstance(ts, (int, float)) and (now_ts - float(ts)) < 86400.0
        ]
        if len(recent_bursts) >= 12:
            continue
        d["_item_kind"] = "goal"
        items.append(d)
    return items


def autonomous_goal_step(rt: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """Dispatch a non-blocking autonomous worker on the next unblocked Goal or Work Board card."""
    if rt.governor.snapshot().get("estop_active"):
        return {"acted": False, "reason": "estop"}
    goal = payload.get("goal") or {}
    title = str(goal.get("title") or "").strip()
    if not title:
        return {"acted": False}
    item_kind = str(goal.get("_item_kind") or "goal")
    goal_id = str(goal.get("goal_id") or goal.get("card_id") or title[:40])
    domain = str(goal.get("domain") or "general")
    notes = str(goal.get("notes") or "")

    running_agents = [
        a for a in rt.subagents.list_agents(include_completed=False, limit=24)
        if a.get("status") == "running"
    ]
    if any(str(a.get("goal_id") or "") == goal_id for a in running_agents):
        return {"acted": False, "reason": "already_running"}
    running_auto = [a for a in running_agents if a.get("is_autonomous")]
    if len(running_auto) >= 2:
        return {"acted": False, "reason": "workers_busy"}

    init_cfg = rt.initiative.get_config()
    auto_mode = str(init_cfg.get("auto_goal_mode") or "proactive").strip().lower()
    owner_autonomy = rt.authorized_grants.get_settings().owner_autonomy
    autonomy_allows_writes = getattr(rt, "_autonomy_mode", AutonomyMode.WORKSPACE_SANDBOX) != AutonomyMode.ASK_ON_WRITE
    allow_writes = owner_autonomy and autonomy_allows_writes and auto_mode in ("proactive", "balanced")
    child_profile = SandboxProfile(
        workspace=rt.workspace,
        allow_network=allow_writes,
        read_only_default=not allow_writes,
    )
    fleet_aliases = [str(h.get("alias")) for h in rt.remote_hosts.list_public() if h.get("enabled")]
    fleet_line = f"SSH hosts available: {', '.join(fleet_aliases)}." if fleet_aliases else "SSH hosts: none."
    dossier_block = rt.dossiers.render_prompt_block(goal_id, title=title, domain=domain)
    if allow_writes:
        directive = (
            "RULES:\n"
            "1. DO REAL WORK NOW — edit code, run the build/test/render, pull the model, fix the bug. "
            "Do NOT waste steps re-checking environment/hardware facts already listed above.\n"
            "2. Start IMMEDIATELY on `EXACT NEXT ACTION` (or the highest-impact unblocked concrete step) and execute it end-to-end.\n"
            "3. Keep external sends, public posts, permanent deletes, and spending > cap approval-gated. "
            "Everything local/SSH/reversible: JUST EXECUTE IT.\n"
            "4. Never write Windows drive paths (D:\\...) on macOS — use `remote_exec` for Windows SSH hosts.\n"
            "5. If genuinely blocked on an owner decision, start with `NEEDS_OWNER_DECISION: <1-line question>`.\n"
            "6. Start your reply with ONE bold sentence stating what you ACTUALLY BUILT, RAN, OR CHANGED "
            "(never open with 'Progress report' or 'Verified this turn'). End with compact lines:\n"
            "   FACT: <newly verified durable fact>\n"
            "   FAILED: <failed approach + root cause, if any>\n"
            "   ARTIFACT: <file path, render, or job ID created>\n"
            "   NEXT: <exact next concrete command or edit>"
        )
        step_budget = 30
    else:
        directive = (
            "Do ONE concrete read-only step and summarize the exact next action in <= 3 sentences. "
            "Start with 'NEEDS_OWNER_DECISION:' if blocked."
        )
        step_budget = 6
    prompt = (
        f"TASK [{domain} · P{goal.get('priority', 2)}]: {title}\n"
        f"{(dossier_block + chr(10)) if dossier_block else ''}"
        f"Previous note: {notes[:400] or '(none)'}\n"
        f"{fleet_line}\n\n"
        f"{directive}"
    )
    t0 = time.monotonic()

    def _finalize_autonomous_worker(result: Mapping[str, Any]) -> None:
        try:
            res = dict(result or {})
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            bg_model_id = (rt._subagent_meta.get(str(res.get("agent_id") or "")) or {}).get("model_id", "autonomous")
            record_turn_telemetry(
                rt,
                model_id=str(bg_model_id),
                prompt=prompt[:400],
                result=res,
                elapsed_ms=elapsed_ms,
            )
            full_content = str(res.get("content") or "").strip()
            if not full_content:
                return
            summary = full_content[:1200]
            rt.dossiers.record_run(goal_id, title=title, domain=domain, summary=full_content)
            ev = extract_turn_evidence(res, model_id=str(bg_model_id))
            steps_used = int(res.get("steps") or 0)
            needs_decision = (
                full_content.upper().startswith("NEEDS_OWNER_DECISION:")
                or "NEEDS_OWNER_DECISION:" in full_content.upper()
            )
            looks_noop = bool(
                re.search(
                    r"\b(?:read-only check complete|re-inspection passed|still intact|no writes made)\b",
                    full_content,
                    re.IGNORECASE,
                )
            )
            looks_blocked_or_error = bool(
                re.search(
                    r"(?<!no\s)(?<!zero\s)(?<!0\s)(?<!without\s)(?<!fixed\s)(?<!fixed the\s)\b(?:blocked|cannot proceed|unable to|failed to|permission denied|missing path)\b",
                    summary,
                    re.IGNORECASE,
                )
            )
            now_ts = time.time()
            prev_cp = dict(goal.get("checkpoint") or {})
            burst_ts = [
                float(ts) for ts in (prev_cp.get("burst_timestamps_24h") or [])
                if isinstance(ts, (int, float)) and (now_ts - float(ts)) < 86400.0
            ]
            burst_ts.append(now_ts)
            verdict_str = str(res.get("verdict") or "").strip().lower()
            continuation_slice = int(prev_cp.get("continuation_slice") or 0)
            if (
                verdict_str == "budget_exhausted"
                and not needs_decision
                and (ev.ok_tool_calls > 0 or ev.mutating_tool_calls > 0 or ev.artifacts)
                and continuation_slice < 3
            ):
                next_slice = continuation_slice + 1
                rt.learning.upsert_goal(
                    goal_id=goal.get("goal_id"),
                    domain=domain,
                    title=title,
                    status="active",
                    priority=int(goal.get("priority") or 2),
                    checkpoint={
                        **prev_cp,
                        "last_auto_at": now_ts,
                        "stagnant_streak": 0,
                        "continuation_slice": next_slice,
                        "next_eligible_at": now_ts + 30.0,
                        "burst_timestamps_24h": burst_ts[-24:],
                        "steps_used": steps_used,
                        "mutating_tool_calls": ev.mutating_tool_calls,
                        "verdict": "continue_budget_slice",
                    },
                    notes=summary,
                )
                rt.initiative.record_action(
                    kind="goal_continuation",
                    status="continued",
                    reason=f"active_goal:{title[:80]}",
                    summary=f"Slice {next_slice}/3 hit step cap with progress; continuing automatically.",
                    detail={"goal_id": goal_id, "slice": next_slice, "steps_used": steps_used},
                )
                return

            overlap = text_overlap_ratio(notes, summary)
            stagnant_streak = int(prev_cp.get("stagnant_streak") or 0)
            readonly_no_progress = bool(ev.readonly_poll_only and not ev.artifacts)
            has_real_output = bool(ev.mutating_tool_calls > 0 or ev.artifacts)
            overlap_limit = 0.72 if has_real_output else 0.55
            if (
                needs_decision
                or looks_blocked_or_error
                or readonly_no_progress
                or (notes and overlap >= overlap_limit)
                or (looks_noop and steps_used <= 2)
            ):
                stagnant_streak += 1
            else:
                stagnant_streak = 0

            min_pacing_s = max(60.0, float(init_cfg.get("auto_goal_cooldown_s") or 300.0))
            backoff_s = (300.0, 900.0, 2700.0)[min(stagnant_streak - 1, 2)] if stagnant_streak > 0 else min_pacing_s
            next_eligible_at = now_ts + backoff_s

            if needs_decision or stagnant_streak >= 3:
                rt.learning.upsert_goal(
                    goal_id=goal.get("goal_id"),
                    domain=domain,
                    title=title,
                    status="paused",
                    priority=int(goal.get("priority") or 2),
                    checkpoint={
                        **prev_cp,
                        "last_auto_at": now_ts,
                        "stagnant_streak": stagnant_streak,
                        "continuation_slice": 0,
                        "next_eligible_at": next_eligible_at,
                        "burst_timestamps_24h": burst_ts[-24:],
                        "needs_owner_decision": True,
                        "verdict": "needs_decision" if needs_decision else "stagnated_escalated",
                    },
                    notes=summary,
                )
                on_goal_status_changed(rt, goal.get("goal_id"), "paused")
                try:
                    rt.board.create_card(
                        title=f"[Goal Needs Decision] {title[:140]}",
                        column="todo",
                        priority=int(goal.get("priority") or 2),
                        tags=["autonomous-goal", "needs-decision", domain[:30]],
                        notes=(
                            f"Parked automatically ({'owner decision requested' if needs_decision else f'stagnant {stagnant_streak}x, {round(overlap * 100)}% overlap'}).\n"
                            f"Latest update:\n{summary}"
                        ),
                    )
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
                rt.initiative.record_action(
                    kind="goal_escalated",
                    status="escalated",
                    reason=f"stagnant_goal:{title[:80]}",
                    summary=f"Parked '{title[:80]}' for owner decision.",
                    detail={"goal_id": goal_id, "steps_used": steps_used, "summary": summary[:600]},
                )
                headline = (
                    f"Decision queued · {title[:70]}"
                    if needs_decision
                    else f"Paused after stagnation · {title[:64]}"
                )
                post_proactive_chat_briefing(
                    rt,
                    headline,
                    f"{summary}\n\n*(Parked this item and continuing on other unblocked work in the meantime.)*",
                    urgent=False,
                )
                return

            fresh_goal = next(
                (x for x in rt.learning.list_goals(status=None) if x.goal_id == goal.get("goal_id")),
                None,
            )
            effective_status = str(
                (fresh_goal.status if fresh_goal is not None else goal.get("status")) or "active"
            )
            rt.learning.upsert_goal(
                goal_id=goal.get("goal_id"),
                domain=domain,
                title=title,
                status=effective_status,
                priority=int((fresh_goal.priority if fresh_goal is not None else goal.get("priority")) or 2),
                checkpoint={
                    **prev_cp,
                    "last_auto_at": now_ts,
                    "stagnant_streak": stagnant_streak,
                    "continuation_slice": 0,
                    "next_eligible_at": next_eligible_at,
                    "burst_timestamps_24h": burst_ts[-24:],
                    "steps_used": steps_used,
                    "mutating_tool_calls": ev.mutating_tool_calls,
                    "verdict": res.get("verdict"),
                },
                notes=summary,
            )
            if effective_status in ("paused", "completed"):
                on_goal_status_changed(rt, goal.get("goal_id"), effective_status)
            rt.initiative.record_action(
                kind="goal_completed",
                status="completed",
                reason=f"active_goal:{title[:80]}",
                summary=summary,
                detail={
                    "goal_id": goal_id,
                    "item_kind": item_kind,
                    "steps_used": steps_used,
                    "elapsed_ms": elapsed_ms,
                },
            )
            if allow_writes and steps_used >= 2 and not looks_noop and not looks_blocked_or_error:
                post_proactive_chat_briefing(
                    rt,
                    f"Autonomous progress · {title[:70]}",
                    summary,
                    urgent=False,
                )
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)

    agent_id = rt.subagents.spawn(
        prompt,
        role="autonomous_worker",
        parent_profile=child_profile,
        requested_profile=child_profile,
        depth=1,
        parent_id=AGENT_SESSION_ID,
        max_steps=step_budget,
        goal_id=goal_id,
        title=title,
        is_autonomous=True,
        on_complete=_finalize_autonomous_worker,
    )
    rt._subagent_meta[agent_id] = {
        "agent_id": agent_id,
        "role": "autonomous_worker",
        "goal_id": goal_id,
        "read_only": not allow_writes,
        "task": f"[{domain}] {title[:180]}",
        "started_at": time.time(),
    }
    return {
        "acted": True,
        "spawned": True,
        "agent_id": agent_id,
        "goal_id": goal_id,
        "item_kind": item_kind,
        "summary": f"Dispatched worker on: {title[:120]}",
    }


def run_autodream_cycle(rt: Any) -> dict[str, Any]:
    """Execute one safe AutoDream consolidation, graph-seeding, HEARTBEAT.md & skill-proposal cycle."""
    checkpoints: list[dict[str, Any]] = []
    try:
        cp_data = rt.store.get_session_checkpoints(resolve_dispatch_session_id(rt))
        checkpoints = list(cp_data.get("checkpoints") or [])
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
    facts: list[dict[str, Any]] = []
    try:
        raw_facts = rt.memory.list_facts() if hasattr(rt.memory, "list_facts") else []
        for f in raw_facts[:30]:
            if isinstance(f, Mapping):
                facts.append(dict(f))
            elif hasattr(f, "key") and hasattr(f, "value"):
                facts.append({"key": f.key, "value": f.value})
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
    return rt.autodream.run_cycle(
        checkpoints=checkpoints,
        facts=facts,
        synthesis_context=predictive_synthesis_context(rt),
    )


def autodream_http(rt: Any, action: str, body: dict[str, Any]) -> dict[str, Any]:
    if action == "status":
        return {
            "ok": True,
            **rt.autodream.status(),
            "reflector_last_error": rt.reflector.last_error,
            "recent_reflections": rt.reflector.recent(limit=8),
        }
    if action == "run":
        if rt.governor.snapshot().get("estop_active"):
            return {"ok": False, "error": "estop_active"}
        sync_info = sync_memory_md(rt)
        dream = run_autodream_cycle(rt)
        return {"ok": True, "sync": sync_info, **dream}
    if action == "approve":
        pid = str(body.get("proposal_id") or "").strip()
        return rt.autodream.approve_proposal(pid)
    if action == "reject":
        pid = str(body.get("proposal_id") or "").strip()
        return rt.autodream.reject_proposal(pid)
    return {"ok": False, "error": f"Unknown autodream action: {action}"}


def autonomous_maintenance_step(rt: Any, _payload: dict[str, Any]) -> dict[str, Any]:
    """Periodic safe self-maintenance: sync MEMORY.md/USER.md + run AutoDream consolidation & curation."""
    if rt.governor.snapshot().get("estop_active"):
        return {"acted": False}
    sync_info = sync_memory_md(rt)
    dream = run_autodream_cycle(rt)
    return {
        "acted": True,
        "summary": f"{dream.get('summary', 'AutoDream complete')} · memory_imported={sync_info.get('imported', 0)}",
        "sync": sync_info,
        "autodream": dream,
    }
