"""Autonomous goal worker dispatch, AutoDream consolidation, and maintenance steps."""

from __future__ import annotations

import logging
import os
import re
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from jaeger_cognition.initiative import text_overlap_ratio
from jaeger_contracts import AutonomyMode, SandboxProfile

from ..store import AGENT_SESSION_ID, resolve_dispatch_session_id
from .assignment_coordinator import extract_turn_evidence, on_goal_status_changed
from .assignment_reporting import is_goal_eligible_for_background
from .bot_dm_service import post_proactive_chat_briefing
from .memory_wiki_service import sync_memory_md
from .predictive_synthesis import predictive_synthesis_context
from .turn_model_router import record_turn_telemetry
from .worker_lifecycle import spawn_worker

logger = logging.getLogger(__name__)


def list_autonomous_work_items(rt: Any) -> list[dict[str, Any]]:
    """Continue explicitly authorized goals not owned by the dependency-aware Task Board."""
    running_goal_ids: set[str] = set()
    try:
        for a in rt.subagents.list_agents(include_completed=False, limit=24):
            if a.get("status") == "running" and a.get("goal_id"):
                running_goal_ids.add(str(a["goal_id"]))
    except Exception:
        logger.debug("Suppressed exception", exc_info=True)

    items: list[dict[str, Any]] = []
    now_ts = time.time()
    board_owned_goals: set[str] = set()
    paused_plans: set[str] = set()
    try:
        board_owned_goals = set(rt.task_board.list_open_goal_ids())
        if hasattr(rt.task_board, "paused_plan_ids"):
            paused_plans = set(rt.task_board.paused_plan_ids())
    except Exception:
        logger.debug("Suppressed exception", exc_info=True)

    for g in rt.learning.list_goals(status="active"):
        d = g.to_dict()
        if not is_goal_eligible_for_background(
            d,
            now_ts=now_ts,
            running_goal_ids=running_goal_ids,
            open_board_goals=board_owned_goals,
            paused_plans=paused_plans,
        ):
            continue
        d["_item_kind"] = "goal"
        items.append(d)
    return items


_INACTIVE_GOAL_STATUSES = frozenset({"paused", "completed", "abandoned"})
_FAILED_VERDICTS = frozenset({"error", "failed", "failure", "loop_halted", "cancelled", "canceled", "aborted", "incomplete", "timeout"})


def _load_live_goal(rt: Any, goal_id: Any) -> Any | None:
    gid = str(goal_id or "").strip()
    if not gid or not hasattr(rt, "learning") or not hasattr(rt.learning, "list_goals"):
        return None
    try:
        return next((x for x in rt.learning.list_goals(status=None) if str(getattr(x, "goal_id", "") or "") == gid), None)
    except Exception:
        logger.debug("Failed to reload live goal %s", gid, exc_info=True)
        return None


def _goal_is_inactive(rt: Any, goal_id: Any) -> tuple[bool, Any | None]:
    live = _load_live_goal(rt, goal_id)
    if live is not None and str(getattr(live, "status", "") or "").strip().lower() in _INACTIVE_GOAL_STATUSES:
        return True, live
    gid = str(goal_id or "").strip()
    if gid and hasattr(rt, "task_board") and hasattr(rt.task_board, "is_plan_paused"):
        try:
            if rt.task_board.is_plan_paused(gid):
                return True, live
        except Exception:
            logger.debug("Failed to check plan pause for %s", gid, exc_info=True)
    return False, live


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
    inactive, _live_before = _goal_is_inactive(rt, goal.get("goal_id") or goal_id)
    if inactive:
        return {"acted": False, "reason": "goal_inactive"}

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
                reason="autodream", automatic=True,
                model_id=str(bg_model_id),
                prompt=prompt[:400],
                result=res,
                elapsed_ms=elapsed_ms,
            )
            full_content = str(res.get("content") or "").strip()
            verdict_str = str(res.get("verdict") or "").strip().lower()
            if not full_content:
                err_detail = str(res.get("error") or verdict_str or "empty_worker_output")
                rt.initiative.record_action(
                    kind="goal_failed",
                    status="failed",
                    reason=f"active_goal:{title[:80]}",
                    summary=f"Worker produced no usable output ({err_detail[:180]}).",
                    detail={"goal_id": goal_id, "item_kind": item_kind, "verdict": verdict_str or "empty", "elapsed_ms": elapsed_ms},
                )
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
            inactive_now, fresh_goal = _goal_is_inactive(rt, goal.get("goal_id"))
            live_cp = dict(getattr(fresh_goal, "checkpoint", None) or {}) if fresh_goal is not None else {}
            prev_cp = {**dict(goal.get("checkpoint") or {}), **live_cp}
            burst_ts = [
                float(ts) for ts in (prev_cp.get("burst_timestamps_24h") or [])
                if isinstance(ts, (int, float)) and (now_ts - float(ts)) < 86400.0
            ]
            burst_ts.append(now_ts)
            continuation_slice = int(prev_cp.get("continuation_slice") or 0)
            has_real_progress = bool(ev.mutating_tool_calls > 0)
            if (
                verdict_str == "budget_exhausted"
                and not inactive_now
                and not needs_decision
                and has_real_progress
                and continuation_slice < 3
            ):
                next_slice = continuation_slice + 1
                rt.learning.upsert_goal(
                    goal_id=goal.get("goal_id"),
                    domain=domain,
                    title=title,
                    status="active",
                    priority=int((fresh_goal.priority if fresh_goal is not None else goal.get("priority")) or 2),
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
            readonly_no_progress = bool(ev.readonly_poll_only)
            has_real_output = has_real_progress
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

            if (needs_decision or stagnant_streak >= 3) and not inactive_now:
                rt.learning.upsert_goal(
                    goal_id=goal.get("goal_id"),
                    domain=domain,
                    title=title,
                    status="paused",
                    priority=int((fresh_goal.priority if fresh_goal is not None else goal.get("priority")) or 2),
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
                except Exception:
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

            effective_status = str(
                (fresh_goal.status if fresh_goal is not None else goal.get("status")) or "active"
            ).strip().lower()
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
            if effective_status in _INACTIVE_GOAL_STATUSES:
                on_goal_status_changed(rt, goal.get("goal_id"), effective_status)
            verdict_failed = (
                res.get("ok") is False
                or verdict_str in _FAILED_VERDICTS
                or bool(res.get("error"))
            )
            if verdict_failed:
                action_kind, action_status = "goal_failed", "failed"
            elif looks_blocked_or_error or needs_decision:
                action_kind, action_status = "goal_blocked", "blocked"
            elif effective_status == "completed" and (has_real_progress or ev.ok_tool_calls > 0):
                action_kind, action_status = "goal_completed", "completed"
            elif has_real_progress:
                action_kind, action_status = "goal_progress", "progressed"
            else:
                action_kind, action_status = "goal_checked", "checked"
            rt.initiative.record_action(
                kind=action_kind,
                status=action_status,
                reason=f"active_goal:{title[:80]}",
                summary=summary,
                detail={
                    "goal_id": goal_id,
                    "item_kind": item_kind,
                    "verdict": verdict_str or "unknown",
                    "mutating_tool_calls": ev.mutating_tool_calls,
                    "ok_tool_calls": ev.ok_tool_calls,
                    "steps_used": steps_used,
                    "elapsed_ms": elapsed_ms,
                },
            )
            if allow_writes and steps_used >= 2 and not verdict_failed and not looks_noop and not looks_blocked_or_error and not inactive_now:
                post_proactive_chat_briefing(
                    rt,
                    f"Autonomous progress · {title[:70]}",
                    summary,
                    urgent=False,
                )
        except Exception as exc:
            logger.debug("Autonomous worker finalize failed for %s", goal_id, exc_info=True)
            try:
                rt.initiative.record_action(
                    kind="goal_failed",
                    status="failed",
                    reason=f"active_goal:{title[:80]}",
                    summary=f"Worker settlement raised {type(exc).__name__}: {str(exc)[:180]}",
                    detail={"goal_id": goal_id, "item_kind": item_kind},
                )
            except Exception:
                logger.debug("Suppressed exception", exc_info=True)

    def register_worker(agent_id: str) -> None:
        rt._subagent_meta[agent_id] = {
            "agent_id": agent_id,
            "role": "autonomous_worker",
            "goal_id": goal_id,
            "read_only": not allow_writes,
            "task": f"[{domain}] {title[:180]}",
            "started_at": time.time(),
        }

    agent_id = spawn_worker(rt,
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
        on_start=register_worker,
        on_complete=_finalize_autonomous_worker,
    )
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
    except Exception:
        logger.debug("Suppressed exception", exc_info=True)
    facts: list[dict[str, Any]] = []
    try:
        raw_facts = rt.memory.list_facts() if hasattr(rt.memory, "list_facts") else []
        for f in raw_facts[:30]:
            if isinstance(f, Mapping):
                facts.append(dict(f))
            elif hasattr(f, "key") and hasattr(f, "value"):
                facts.append({"key": f.key, "value": f.value})
    except Exception:
        logger.debug("Suppressed exception", exc_info=True)
    loop_allowed, loop_reason, loop_model = _learning_loop_gate(rt)
    active_loop = _build_learning_loop(rt, model=loop_model) if loop_allowed else None
    if loop_allowed and active_loop is None:
        loop_allowed, loop_reason = False, "autodream_unavailable"
    cycle = rt.autodream.run_cycle(
        checkpoints=checkpoints,
        facts=facts,
        synthesis_context=predictive_synthesis_context(rt),
        learning_loop=active_loop,
    )
    try:
        gap_summary = ingest_status_learning_gaps(rt, learning_loop=active_loop, allow_rebuild=loop_allowed)
    except Exception:
        logger.debug("Gap proposal ingestion failed during AutoDream cycle", exc_info=True)
        gap_summary = {"enabled": False, "ingested": 0, "proposals_only": 0, "durable_cards_created": 0, "skipped": 0, "blocked": 0, "proposal_ids": [], "outcomes": []}
    if active_loop is not None:
        initiative = getattr(rt, "initiative", None)
        if initiative is not None and callable(getattr(initiative, "record_action", None)):
            try:
                attempts = int(getattr(active_loop, "research_attempts", 0) or 0)
                if attempts > 0:
                    verified_n = int(gap_summary.get("ingested") or 0)
                    initiative.record_action(
                        kind="learning_loop",
                        status="acted",
                        reason="autodream_learning_loop",
                        summary=f"AutoDream learning loop attempted research {attempts} time(s); {verified_n} verified status-gap skill proposal(s) pending owner approval.",
                        detail={"research_attempts": attempts, "ingested_status": verified_n},
                    )
                    if verified_n > 0:
                        bus = getattr(rt, "global_bus", None)
                        if bus is not None and hasattr(bus, "publish"):
                            bus.publish("autodream.proposals_ready", {"count": verified_n, "proposal_ids": list(gap_summary.get("proposal_ids") or [])})
            except Exception:
                logger.debug("Could not record learning_loop initiative action", exc_info=True)
    if isinstance(cycle, dict):
        cycle = dict(cycle)
        cycle["learning_loop"] = {"active": active_loop is not None, "reason": loop_reason}
        cycle["status_gap_proposals"] = gap_summary
    return cycle


_FALSY = frozenset({"0", "false", "no", "off"})


def _learning_loop_env_disabled() -> bool:
    for var in ("JAEGER_AUTODREAM_LEARNING_LOOP_ENABLED", "JAEGER_AUTODREAM_RESEARCH_ENABLED"):
        raw = os.environ.get(var, "").strip().lower()
        if raw in _FALSY:
            return True
    return False


def _autonomous_learning_model(rt: Any) -> Any:
    """Resolve the autonomous background model, guarded by preflight; None when unavailable."""
    from .turn_model_router import UnconfiguredModel, base_model, guard_with_preflight

    background = getattr(rt, "_background_model", None)
    if callable(background):
        model = background(is_autonomous=True)
    else:
        model = base_model(rt) if getattr(rt, "model", None) is not None else None
    if model is None or isinstance(model, UnconfiguredModel) or not callable(getattr(model, "complete", None)):
        return None
    return guard_with_preflight(rt, model, is_autonomous=True, allow_local_fallback=True)


def _learning_loop_gate(rt: Any) -> tuple[bool, str, Any]:
    """Allow the learning loop only under the same network policy as autonomous_goal_step.

    Requires proactive/balanced auto_goal_mode, owner_autonomy on, and an autonomy mode other
    than ASK_ON_WRITE. Missing or unreadable initiative/grant state fails closed.
    """
    if _learning_loop_env_disabled():
        return False, "disabled_by_env", None
    try:
        model = _autonomous_learning_model(rt)
    except Exception:
        logger.debug("Could not resolve autonomous model for learning loop", exc_info=True)
        model = None
    if model is None:
        return False, "model_unavailable", None
    from .turn_model_router import UnconfiguredModel

    if isinstance(model, UnconfiguredModel):
        return False, "model_unavailable", None

    initiative = getattr(rt, "initiative", None)
    if initiative is None or not callable(getattr(initiative, "get_config", None)):
        return False, "initiative_unavailable", None
    try:
        cfg = initiative.get_config()
        if not isinstance(cfg, Mapping):
            return False, "initiative_unavailable", None
        if not cfg.get("enabled", True):
            return False, "initiative_disabled", None
        auto_mode = str(cfg.get("auto_goal_mode") or "").strip().lower()
        if auto_mode not in ("proactive", "balanced"):
            return False, ('initiative_manual_mode' if auto_mode == 'manual' else f"initiative_mode_not_network_allowed:{auto_mode or 'unset'}"), None
        if callable(getattr(initiative, "status", None)):
            st = initiative.status() or {}
            max_h = int(cfg.get("max_actions_per_hour") or 1)
            if int(st.get("actions_last_hour") or 0) >= max_h:
                return False, "initiative_hourly_budget_exhausted", None
    except Exception:
        logger.debug("Initiative gate check failed; failing closed for learning loop", exc_info=True)
        return False, "initiative_check_error", None

    grants = getattr(rt, "authorized_grants", None)
    if grants is None or not callable(getattr(grants, "get_settings", None)):
        return False, "owner_autonomy_unavailable", None
    try:
        if not getattr(grants.get_settings(), "owner_autonomy", False):
            return False, "owner_autonomy_disabled", None
    except Exception:
        logger.debug("Owner autonomy check failed; failing closed for learning loop", exc_info=True)
        return False, "owner_autonomy_check_error", None

    if getattr(rt, "_autonomy_mode", None) == AutonomyMode.ASK_ON_WRITE:
        return False, "autonomy_ask_on_write", None

    return True, "enabled", model


def _build_learning_loop(rt: Any, *, model: Any, research_fn: Any = None) -> Any:
    """Build a bounded ClosedLearningLoop backed by DeepResearchEngine + configured ModelPort."""
    from jaeger_cognition.learning_loop import ClosedLearningLoop

    autodream = getattr(rt, "autodream", None)
    if autodream is None:
        return None
    eff_research = research_fn
    if eff_research is None:
        from jaeger_orchestration.deep_research import DeepResearchEngine
        from jaeger_tools.web_search import web_search

        engine = DeepResearchEngine(
            search_fn=lambda q, lim: web_search(q, limit=lim, provider="auto", timeout_s=8.0, include_telemetry=True),
            model=model,
            reports_dir=(Path(rt.state_dir) / "reports") if getattr(rt, "state_dir", None) else None,
        )
        eff_research = lambda topic: engine.run(topic, max_queries=1, results_per_query=3, max_sources=3, fetch_pages=True, save=False)
    return ClosedLearningLoop(autodream, research_fn=eff_research, model=model)


def _record_durable_status_gap_proposal(rt: Any, prop: Mapping[str, Any], slug: str) -> bool:
    """Persist a deduplicated, owner-visible proposal card on rt.board for a D10 status learning gap.

    Returns True if a new durable card was created, False if already present or board unavailable.
    Never creates fake skills and never auto-executes.
    """
    board = getattr(rt, "board", None)
    if board is None or not callable(getattr(board, "create_card", None)):
        return False
    dedupe_tag = f"gap:{slug[:34]}"
    try:
        if callable(getattr(board, "list_cards", None)):
            for existing in board.list_cards(limit=500):
                tags = getattr(existing, "tags", ()) or ()
                if dedupe_tag in tags:
                    return False
    except Exception:
        logger.debug("Could not scan rt.board for existing status gap card %s", dedupe_tag, exc_info=True)
        return False

    title = str(prop.get("title") or f"Status learning gap: {slug}").strip()
    summary = str(prop.get("summary") or "Module status learning gap detected.").strip()
    artifact = prop.get("suggested_artifact") if isinstance(prop.get("suggested_artifact"), Mapping) else {}
    ev_ids = [str(e) for e in (artifact.get("evidence_ids") or ()) if str(e).strip()]
    gap_ids = [str(g) for g in (artifact.get("gap_ids") or ()) if str(g).strip()]
    notes_lines = [
        f"Proposal type: {prop.get('type', 'skill_draft')} (proposal-only; requires owner decision).",
        f"Summary: {summary}",
    ]
    if gap_ids:
        notes_lines.append(f"Gap IDs: {', '.join(gap_ids[:8])}")
    if ev_ids:
        notes_lines.append(f"Evidence IDs: {', '.join(ev_ids[:8])}")
    try:
        board.create_card(
            title=f"[Learning Gap Proposal] {title[:140]}",
            column="todo",
            priority=2,
            tags=["learning-gap", "jaeger-status", "proposal-only", "needs-decision", dedupe_tag],
            notes=chr(10).join(notes_lines),
        )
    except Exception:
        logger.debug("Failed to create durable board card for status gap %s", slug, exc_info=True)
        return False

    initiative = getattr(rt, "initiative", None)
    if initiative is not None and callable(getattr(initiative, "record_action", None)):
        try:
            initiative.record_action(
                kind="learning_gap_proposal",
                status="proposed",
                reason=f"jaeger_status:{slug[:80]}",
                summary=f"Queued status learning-gap proposal: {title[:120]}",
                detail={"slug": slug, "gap_ids": gap_ids[:8], "evidence_ids": ev_ids[:8], "proposal_only": True},
            )
        except Exception:
            logger.debug("Could not record initiative entry for status gap %s", slug, exc_info=True)
    return True


def ingest_status_learning_gaps(
    rt: Any,
    *,
    max_proposals: int = 3,
    research_fn: Any = None,
    learning_loop: Any = None,
    model: Any = None,
    allow_rebuild: bool = True,
) -> dict[str, Any]:
    """Bridge rt.module_status.learning_gap_proposals() (D10) into ClosedLearningLoop or durable board cards.

    Non-skill proposals and fallback gaps (when the loop cannot run) become deduplicated
    proposal-only Kanban cards tagged needs-decision (never fabricating fake skills or auto-executing).
    """
    module_status = getattr(rt, "module_status", None)
    status_enabled = module_status is not None and callable(getattr(module_status, "learning_gap_proposals", None))
    autodream = getattr(rt, "autodream", None)
    if not status_enabled or autodream is None or not callable(getattr(autodream, "submit_skill_proposal", None)):
        return {"enabled": status_enabled, "ingested": 0, "proposals_only": 0, "durable_cards_created": 0, "skipped": 0, "blocked": 0, "proposal_ids": [], "outcomes": []}

    try:
        raw_proposals = list(module_status.learning_gap_proposals() or ())
    except Exception:
        logger.debug("Failed to collect module_status.learning_gap_proposals()", exc_info=True)
        return {"enabled": True, "ingested": 0, "proposals_only": 0, "durable_cards_created": 0, "skipped": 0, "blocked": 0, "proposal_ids": [], "outcomes": []}

    if not raw_proposals:
        return {"enabled": True, "ingested": 0, "proposals_only": 0, "durable_cards_created": 0, "skipped": 0, "blocked": 0, "proposal_ids": [], "outcomes": []}

    from jaeger_cognition.learning_loop import ClosedLearningLoop

    if learning_loop is not None:
        loop = learning_loop
    elif not allow_rebuild:
        loop = ClosedLearningLoop(autodream, research_fn=None, model=None)
    else:
        eff_model = model
        if eff_model is None:
            allowed, _reason, gated_model = _learning_loop_gate(rt)
            eff_model = gated_model if allowed else None
        if eff_model is not None:
            loop = _build_learning_loop(rt, model=eff_model, research_fn=research_fn)
        else:
            loop = ClosedLearningLoop(autodream, research_fn=None, model=None)

    outcomes = loop.run_batch(raw_proposals, max_proposals=max_proposals, max_research_attempts=max_proposals)

    durable_cards = 0
    card_cap = max(1, min(int(max_proposals or 3), 20))
    for prop, outcome in zip(raw_proposals, outcomes):
        if durable_cards >= card_cap:
            break
        if outcome.stage in ("proposal_only", "proposal_only_no_research", "proposal_only_no_model") and _record_durable_status_gap_proposal(rt, prop, outcome.gap_slug):
            durable_cards += 1

    ingested_ids = [o.proposal_id for o in outcomes if o.verified and o.proposal_id]
    proposals_only_n = sum(1 for o in outcomes if o.stage in ("proposal_only", "proposal_only_no_research", "proposal_only_no_model"))
    blocked_n = sum(1 for o in outcomes if o.status == "blocked")
    skipped_n = sum(1 for o in outcomes if o.status == "skipped")
    return {
        "enabled": True,
        "ingested": len(ingested_ids),
        "proposals_only": proposals_only_n,
        "durable_cards_created": durable_cards,
        "skipped": skipped_n,
        "blocked": blocked_n,
        "proposal_ids": ingested_ids,
        "outcomes": [o.to_dict() for o in outcomes],
    }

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
    """Periodic safe self-maintenance: sync MEMORY.md/USER.md, checkpoint SQLite WALs & run AutoDream."""
    if rt.governor.snapshot().get("estop_active"):
        return {"acted": False}
    from jaeger_reliability.storage_guard import checkpoint_sqlite_databases

    wal_info = checkpoint_sqlite_databases(rt.state_dir) if getattr(rt, "state_dir", None) else {"checked": [], "errors": {}}
    sync_info = sync_memory_md(rt)
    dream = run_autodream_cycle(rt)
    return {
        "acted": True,
        "summary": (
            f"{dream.get('summary', 'AutoDream complete')} · "
            f"memory_imported={sync_info.get('imported', 0)} · "
            f"wal_checked={len(wal_info.get('checked') or ())}"
        ),
        "sync": sync_info,
        "wal_checkpoint": wal_info,
        "autodream": dream,
    }
