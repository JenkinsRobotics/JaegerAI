"""Interactive and standing-grant tool approval coordination."""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from collections.abc import Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from typing import Any

from jaeger_authority import redact_object
from jaeger_authority.canonical import is_owner_actor, is_untrusted_actor
from jaeger_authority.destructive import destructive_reason, shell_command_reason
from jaeger_authority.safety_floor import catastrophic_reason
from jaeger_contracts import AutonomyMode

from ..coordinator import ACTIVE_RUN_CONTEXT
from ..permissions import (
    derive_permission_pattern,
    is_catastrophic_action,
    is_external_effect_tool,
)
from ..store import AGENT_SESSION_ID, MAIN_CHAT_SESSION_ID, resolve_dispatch_session_id
from . import _ACTIVE_TURN_CONTEXT
from .approval_policy import (
    AutoReviewAuditStore,
    evaluate_jev_auto_review,
    resolve_effective_approval_level,
)
from .execution_mode_service import get_auto_review_config
from .turn_model_router import resolve_jev_scorer
from .worker_decisions import WorkerDecision

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _LiveApproval:
    tool: str
    arguments: dict[str, Any]
    session: str
    generation: int
    deadline: float
    once_only: bool
    mailbox: Any
    bot_id: str

    def current(self, rt: Any, *, reserve_spend: bool = False) -> bool:
        if not (
            time.monotonic() < self.deadline
            and (isinstance(self.mailbox, WorkerDecision) or not self.generation
                 or rt.hub.current_generation(self.session) == self.generation)
            and (self.mailbox is None or not self.mailbox.has_abort())
            and not rt.governor.snapshot().get("estop_active")
            and rt.permission_rules.match_block(self.tool, self.arguments) is None
        ):
            return False
        if not self.bot_id:
            return True
        bot = rt.bot_roster.get(self.bot_id)
        if bot is None or not bot.enabled or self.tool in bot.disabled_tools:
            return False
        if self.tool not in ("spend_money", "record_business_spend"):
            return True
        raw = self.arguments.get("amount_usd", self.arguments.get("amount"))
        try:
            amount = float(raw)
        except (TypeError, ValueError, OverflowError):
            logger.debug("Suppressed exception", exc_info=True)
            return False
        if isinstance(raw, bool) or not math.isfinite(amount) or amount <= 0:
            return False
        # Reserve at the execution boundary, never on inspection, timeout or denial.
        allowed, _ = rt.permission_rules.check_spending_limit(
            scope_key=f"bot:{bot.bot_id}", amount_usd=amount,
            limit_usd=bot.spending_limit_usd, record=reserve_spend,
        )
        return allowed


def _session_generation_lock(hub: Any, session_id: str):
    lock_fn = getattr(hub, "generation_lock", None) if session_id else None
    return lock_fn(session_id) if callable(lock_fn) else nullcontext()


def approval_problem(rt: Any, row: Mapping[str, Any], decision: str) -> str | None:
    """Check a live tool request before either transport records a positive decision."""
    if decision in ("deny", "denied", "reject", "cancel", "no"):
        return None
    row_sid = str(row.get("session_id") or "")
    with _session_generation_lock(getattr(rt, "hub", None), row_sid):
        return _approval_problem_locked(rt, row, decision)


def _approval_problem_locked(rt: Any, row: Mapping[str, Any], decision: str) -> str | None:
    with rt._approval_waiters_lock:
        pending = rt._approval_proposals.get(row["approval_id"])
    if isinstance(pending, _LiveApproval):
        if (
            pending.tool != row["tool_name"]
            or pending.session != row["session_id"]
            or max(1, pending.generation) != row["execution_generation"]
            or not pending.current(rt)
        ):
            return "expired"
        once_only = pending.once_only
    else:
        if str(row.get("prompt") or "").startswith("[Worker @"):
            return "expired"
        if row["tool_name"] != "schedule-proposal":
            row_sid = str(row.get("session_id") or "")
            row_gen = int(row.get("execution_generation") or 0)
            if row_sid and row_gen > 0 and rt.hub.current_generation(row_sid) != row_gen:
                return "expired"
        # Stored schedule proposals and ACP permissions have separate lifetimes.
        once_only = is_external_effect_tool(row["tool_name"])
    if once_only and decision not in ("approve", "approved", "allow", "yes"):
        return "one_time_required"
    return None


def has_live_ui(rt: Any) -> bool:
    """True when Nexus/WebUI has an active SSE reader or polled /v1/approvals within the last 30s."""
    return bool(
        rt.hub.has_waiters(recent_s=30.0)
        or getattr(rt.global_bus, "_subscribers", None)
        or (rt._last_ui_approval_poll_at > 0.0 and (time.monotonic() - rt._last_ui_approval_poll_at) < 30.0)
    )


def note_ui_approval_poll(rt: Any) -> None:
    rt._last_ui_approval_poll_at = time.monotonic()


def standing_grant_auto_approves(rt: Any, proposal: Any) -> bool:
    """OpenMausBot / Rakazo / Codync approval gate: fast & permissive on clean owner work, thin hard floor."""
    if rt.governor.snapshot().get("estop_active"):
        return False
    tool_name = str(getattr(proposal, "tool_name", "") or "")
    tier = str(getattr(proposal, "tier", "") or "")
    args = dict(getattr(proposal, "arguments", {}) or {})
    ctx = dict(getattr(proposal, "context", {}) or {})
    actor = str(getattr(proposal, "actor", "owner:local") or "owner:local")
    session_id = str(getattr(proposal, "session_id", "") or "")

    # 1. Hard Safety Floor (NEVER auto-approved even in Full Access)
    if is_catastrophic_action(tool_name, args) or catastrophic_reason(tool_name, args):
        return False
    if is_untrusted_actor(actor):
        return False

    # 2. Explicit Block rules win in EVERY mode (Rakazo Allow/Block list invariant)
    if rt.permission_rules.match_block(tool_name, args) is not None:
        return False

    # 3. Per-bot disabled tools & profile lookup
    bot_id = str(ctx.get("bot_id") or "").strip().lower()
    bot = rt.bot_roster.get(bot_id) if (bot_id and hasattr(rt, "bot_roster")) else None
    if bot is not None and tool_name.strip().lower() in set(bot.disabled_tools):
        return False

    # A remembered rule, connected bot, or available budget cannot authorize a new delivery.
    if is_external_effect_tool(tool_name, tier, source=getattr(proposal, "tool_source", "")):
        return False

    # 4. Explicit Allow rules (disk or in-memory 'Allow for this session')
    if rt.permission_rules.matches(tool_name, args, session_id=session_id) is not None:
        return True

    # 5. Effective approval level (global runtime mode + per-bot/conversation/chief overrides)
    tainted = bool(ctx.get("tainted"))
    effective_mode = resolve_effective_approval_level(
        bot_level=bot.approval_level if bot is not None else rt._autonomy_mode,
        conversation_level=ctx.get("conversation_level") or (rt._autonomy_mode if bot is None else None),
        chief_level=ctx.get("chief_level"),
        untrusted=bool(ctx.get("untrusted")),
    )
    if rt._autonomy_mode == AutonomyMode.ASK_ON_WRITE:
        effective_mode = AutonomyMode.ASK_ON_WRITE

    # 6. FULL_ACCESS: run all non-catastrophic, non-blocked, non-external actions without nagging!
    if effective_mode == AutonomyMode.FULL_ACCESS and is_owner_actor(actor) and not tainted:
        return True

    # 7. ASK_ON_WRITE: always ask unless matched by an explicit Allow/Session rule above
    if effective_mode == AutonomyMode.ASK_ON_WRITE:
        return False

    # 8. AUTO_ACCEPT_EDITS: auto-approve local file edits only
    if effective_mode == AutonomyMode.AUTO_ACCEPT_EDITS:
        return tool_name.strip().lower() in ("write_file", "edit_file") and tier == "write_local"

    # 9. WORKSPACE_SANDBOX ('Approve for me' / Auto): non-destructive work under standing grants auto-approves
    if destructive_reason(tool_name, args):
        return False
    if not rt.authorized_grants.get_settings().owner_autonomy:
        return False
    if tool_name == "remote_exec":
        if rt.authorized_grants.has_standing_grant("fleet_compute"):
            cmd = str(args.get("command") or "").strip()
            if cmd and not is_catastrophic_action(tool_name, args):
                reason = shell_command_reason(cmd)
                if reason is None or "unparseable shell syntax" in reason:
                    return True
        return False
    has_reversible_grant = any(
        rt.authorized_grants.has_standing_grant(scope)
        for scope in (
            "workspace_feature_dev",
            "nas_scout_and_quarantine",
            "draft_staging",
            "local_pkg_and_model_pulls",
            "fleet_compute",
            "local_staging",
        )
    )
    if not has_reversible_grant:
        return False
    if tool_name == "shell":
        cmd = str(args.get("command") or "").strip()
        if not cmd:
            return False
        reason = shell_command_reason(cmd)
        return reason is None or "unparseable shell syntax" in reason
    return True


def _ensure_auto_review_audit(rt: Any) -> AutoReviewAuditStore:
    store = getattr(rt, "auto_review_audit", None)
    if not isinstance(store, AutoReviewAuditStore):
        store = AutoReviewAuditStore()
        rt.auto_review_audit = store
    return store


def _resolve_auto_review_scorer(rt: Any, decider_id: str = "") -> Any:
    override = getattr(rt, "_auto_review_scorer", None)
    if override is not None:
        return override
    try:
        scorer, _ = resolve_jev_scorer(rt, decider_id or "auto", samples=1, use_logprobs=True)
        return scorer
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
        return None


def run_auto_review(
    rt: Any,
    proposal: Any,
    *,
    unattended: bool = False,
    dry_run: bool = False,
    owner_prompt: str = "",
) -> tuple[bool, str, dict[str, Any]]:
    """Run local JEV Auto-review ('smart' mode) with hard safety-floor invariants.

    Never auto-approves during E-Stop, on catastrophic actions, untrusted actors,
    explicit owner block rules, bot-disabled tools, external-effect tools, or
    strict READ_ONLY / ASK_ON_WRITE modes. Fails closed on scorer unavailability/errors.
    """
    audit = _ensure_auto_review_audit(rt)
    tool_name = str(getattr(proposal, "tool_name", "") or "")
    tier = str(getattr(proposal, "tier", "") or "")
    args = dict(getattr(proposal, "arguments", {}) or {})
    ctx = dict(getattr(proposal, "context", {}) or {})
    actor = str(getattr(proposal, "actor", "owner:local") or "owner:local")
    session_id = str(getattr(proposal, "session_id", "") or "")
    bot_id = str(ctx.get("bot_id") or "").strip().lower()
    tainted = bool(ctx.get("tainted"))
    preview = str(redact_object(args))[:280]

    bot = rt.bot_roster.get(bot_id) if (bot_id and hasattr(rt, "bot_roster")) else None
    effective_mode = resolve_effective_approval_level(
        bot_level=bot.approval_level if bot is not None else rt._autonomy_mode,
        conversation_level=ctx.get("conversation_level") or (rt._autonomy_mode if bot is None else None),
        chief_level=ctx.get("chief_level"),
        untrusted=bool(ctx.get("untrusted")),
    )
    if rt._autonomy_mode == AutonomyMode.ASK_ON_WRITE:
        effective_mode = AutonomyMode.ASK_ON_WRITE
    mode_label = effective_mode.value

    def _finish(approved: bool, reason: str) -> tuple[bool, str, dict[str, Any]]:
        entry = audit.record(
            tool_name=tool_name,
            arguments_preview=preview,
            approved=approved,
            reason=reason,
            mode=mode_label,
            tainted=tainted,
            unattended=unattended,
            session_id=session_id,
            bot_id=bot_id,
            dry_run=dry_run,
        )
        if not dry_run and hasattr(rt, "global_bus") and rt.global_bus is not None:
            rt.global_bus.publish("approval.auto_reviewed", entry)
        return approved, reason, entry

    if rt.governor.snapshot().get("estop_active"):
        return _finish(False, "blocked_by_estop")
    if is_catastrophic_action(tool_name, args) or catastrophic_reason(tool_name, args):
        return _finish(False, "blocked_by_safety_floor")
    if is_untrusted_actor(actor):
        return _finish(False, "blocked_untrusted_actor")
    if rt.permission_rules.match_block(tool_name, args) is not None:
        return _finish(False, "blocked_by_owner_rule")
    if bot is not None and tool_name.strip().lower() in set(bot.disabled_tools):
        return _finish(False, "blocked_bot_disabled_tool")
    if is_external_effect_tool(tool_name, tier, source=getattr(proposal, "tool_source", "")):
        return _finish(False, "external_action_requires_owner_approval")
    if effective_mode in (AutonomyMode.READ_ONLY, AutonomyMode.ASK_ON_WRITE):
        return _finish(False, "mode_requires_owner_approval")

    cfg = get_auto_review_config(rt)
    scorer = _resolve_auto_review_scorer(rt, str(cfg.get("decider_id") or ""))
    prompt_text = owner_prompt or str(ctx.get("owner_prompt") or "")
    approved, reason = evaluate_jev_auto_review(
        scorer=scorer,
        owner_prompt=prompt_text,
        tool_name=tool_name,
        arguments=redact_object(args) if isinstance(args, Mapping) else {},
        tainted=tainted,
        min_confidence=float(cfg.get("min_confidence", 0.72)),
        tainted_confidence=float(cfg.get("tainted_confidence", 0.95)),
    )
    return _finish(approved, reason)


def dry_run_auto_review(rt: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    """Evaluate local JEV Auto-review against a hypothetical tool proposal without executing it."""
    from types import SimpleNamespace

    tool_name = str(payload.get("tool_name") or "").strip()
    if not tool_name:
        return {"ok": False, "error": "tool_name is required"}
    raw_args = payload.get("arguments")
    if raw_args is None:
        args: dict[str, Any] = {}
    elif isinstance(raw_args, Mapping):
        args = dict(raw_args)
    else:
        return {"ok": False, "error": "arguments must be a JSON object"}
    tainted = bool(payload.get("tainted", False))
    unattended = bool(payload.get("unattended", False))
    owner_prompt = str(payload.get("owner_prompt") or "")[:320]
    tier = str(payload.get("tier") or "write_local")
    bot_id = str(payload.get("bot_id") or "").strip().lower()
    proposal = SimpleNamespace(
        tool_name=tool_name,
        tier=tier,
        arguments=args,
        context={"tainted": tainted, "bot_id": bot_id, "owner_prompt": owner_prompt},
        actor="owner:local",
        session_id=str(payload.get("session_id") or ""),
        tool_source=str(payload.get("tool_source") or ""),
    )
    approved, reason, entry = run_auto_review(
        rt, proposal, unattended=unattended, dry_run=True, owner_prompt=owner_prompt,
    )
    return {"ok": True, "approved": approved, "reason": reason, "decision": entry}


def request_tool_approval(rt: Any, proposal: Any, verdict: Any, *, worker: WorkerDecision | None = None) -> bool:
    """Route delegated decisions to the owner conversation that launched this worker."""
    if worker and worker.has_abort():
        return False
    if standing_grant_auto_approves(rt, proposal):
        return True
    has_ui_listener = has_live_ui(rt)
    unattended = not has_ui_listener
    ar_cfg = get_auto_review_config(rt)
    if ar_cfg.get("enabled") or (unattended and ar_cfg.get("unattended_policy") == "auto_review"):
        approved, _reason, _entry = run_auto_review(rt, proposal, unattended=unattended, dry_run=False)
        if approved:
            return True
    if unattended and ar_cfg.get("unattended_policy") == "deny":
        audit = _ensure_auto_review_audit(rt)
        tool_name = str(getattr(proposal, "tool_name", "") or "")
        args = dict(getattr(proposal, "arguments", {}) or {})
        ctx = dict(getattr(proposal, "context", {}) or {})
        entry = audit.record(
            tool_name=tool_name,
            arguments_preview=str(redact_object(args))[:280],
            approved=False,
            reason="unattended_policy_deny",
            mode=rt._autonomy_mode.value,
            tainted=bool(ctx.get("tainted")),
            unattended=True,
            session_id=str(getattr(proposal, "session_id", "") or ""),
            bot_id=str(ctx.get("bot_id") or ""),
            dry_run=False,
        )
        if hasattr(rt, "global_bus") and rt.global_bus is not None:
            rt.global_bus.publish("approval.auto_reviewed", entry)
        return False
    turn_ctx = _ACTIVE_TURN_CONTEXT.get()
    from_worker = False
    dispatch_sid = resolve_dispatch_session_id(rt)
    if worker:
        session_id, generation = worker.origin.session_id, worker.origin.generation
        from_worker = True
    elif turn_ctx is None:
        # Never silently drop background approvals in 0ms: persist a non-blocking card on Main Chat!
        session_id = dispatch_sid
        generation = 0
        from_worker = True
    else:
        session_id, generation = turn_ctx
        if session_id == AGENT_SESSION_ID:
            session_id = dispatch_sid
            generation = 0
            from_worker = True

    tool_name = str(getattr(proposal, "tool_name", "tool") or "tool")
    args = dict(getattr(proposal, "arguments", {}) or {})
    once_only = is_external_effect_tool(
        tool_name, str(getattr(proposal, "tier", "")), source=getattr(proposal, "tool_source", ""),
    )
    if rt.permission_rules.match_block(tool_name, args) is not None:
        return False
    details = args if once_only else args.get("command") or args.get("path") or args.get("file_path") or args
    preview = str(redact_object(details))[:280]
    reason = str(getattr(verdict, "reason", "Approval required") or "Approval required")
    prefix = "[Background worker] " if from_worker else ""
    if worker:
        prefix = f"{worker.label} "
        # This decision belongs to one worker. Never grant the same action to other workers.
        once_only = True
    rule_pattern, rule_label = ("", "") if once_only else derive_permission_pattern(tool_name, args)
    prompt_text = f"{prefix}{reason}\nAction: {tool_name}({preview})"
    if session_id in {MAIN_CHAT_SESSION_ID, dispatch_sid}:
        rt.store.main_chat_session()
    effective_gen = max(1, int(generation))
    env_timeout = os.environ.get("JAEGER_APPROVAL_TIMEOUT_S", "").strip()
    if env_timeout:
        timeout_s = max(0.5, float(env_timeout))
    elif has_ui_listener:
        timeout_s = 300.0
    else:
        unattended_env = os.environ.get("JAEGER_UNATTENDED_APPROVAL_TIMEOUT_S", "").strip()
        timeout_s = max(0.5, float(unattended_env)) if unattended_env else 1800.0
    bot_id = str((getattr(proposal, "context", None) or {}).get("bot_id") or "")
    if once_only and not bot_id and not from_worker:
        lookup = session_id.removeprefix("sess_bot_") if session_id.startswith("sess_bot_") else (
            (ACTIVE_RUN_CONTEXT.get() or {}).get("agent_id")
        )
        if lookup and (bot := rt.bot_roster.get(str(lookup))) is not None:
            bot_id = bot.bot_id
    pending = _LiveApproval(
        tool_name, args, session_id, int(generation), time.monotonic() + timeout_s,
        once_only, worker if from_worker else rt.coordinator.get_active_mailbox(session_id), bot_id,
    )
    if not pending.current(rt):
        return False
    ev = threading.Event()
    holder: list[str] = []
    with rt._approval_waiters_lock:
        row = rt.store.create_approval(
            session_id, tool_name, prompt_text, execution_generation=effective_gen,
        )
        aid = str(row["approval_id"])
        rt._approval_waiters[aid] = (ev, holder)
        rt._approval_proposals[aid] = pending

    payload = {
        "approval_id": aid,
        "session_id": session_id,
        "execution_generation": effective_gen,
        "tool_name": tool_name,
        "prompt": prompt_text,
        "rule_pattern": rule_pattern,
        "rule_label": rule_label,
        "from_worker": from_worker,
    }
    if worker:
        payload["worker_id"] = worker.agent_id
    try:
        try:
            event_gen = None if worker else generation or rt.hub.current_generation(session_id)
            rt.hub.publish(session_id, "approval.requested", payload, generation=event_gen)
        except Exception:
            logger.debug("Could not stream pending approval %s", aid, exc_info=True)
            if not pending.current(rt):
                return False
        rt.global_bus.publish("approval.requested", payload)
        from jaeger_loop import pause_active_liveness_watchdog

        with pause_active_liveness_watchdog():
            while pending.current(rt):
                remaining = max(0.0, pending.deadline - time.monotonic())
                if ev.wait(timeout=min(0.25, remaining)):
                    return bool(holder and holder[0] == "approved" and pending.current(rt, reserve_spend=True))
        return False
    finally:
        closed_row = rt.store.resolve_approval(aid, decision="deny", note="Approval window closed")
        with rt._approval_waiters_lock:
            rt._approval_waiters.pop(aid, None)
            rt._approval_proposals.pop(aid, None)
        if closed_row:
            notify_approval_resolved(rt, aid, "denied", session_id)


def notify_approval_resolved(rt: Any, approval_id: str, decision: str, session_id: str = "") -> str:
    """Wake any blocked tool call waiting on this approval, save Always-Allow rule if chosen, and publish SSE."""
    with _session_generation_lock(getattr(rt, "hub", None), session_id):
        return _notify_approval_resolved_locked(rt, approval_id, decision, session_id)


def _notify_approval_resolved_locked(rt: Any, approval_id: str, decision: str, session_id: str = "") -> str:
    clean_dec = str(decision or "denied").strip().lower()
    is_always = clean_dec in ("allow_always", "always")
    is_session = clean_dec in ("allow_session", "session")
    is_approved = is_always or is_session or clean_dec in ("approve", "approved", "allow", "yes")
    saved_rule: dict[str, Any] | None = None
    with rt._approval_waiters_lock:
        prop_info = rt._approval_proposals.get(approval_id)
    proposal = (prop_info.tool, prop_info.arguments) if isinstance(prop_info, _LiveApproval) else prop_info
    if is_approved and proposal is not None:
        rec = rt.store.get_approval(approval_id)
        if (
            not rec or rec["status"] != "approved" or rec["session_id"] != session_id
            or rec["tool_name"] != proposal[0] or approval_problem(rt, rec, clean_dec)
        ):
            is_approved = False
            is_always = False
        else:
            t_name, t_args = proposal
            try:
                if is_session:
                    saved_rule = rt.permission_rules.add_session_rule(
                        session_id=session_id, tool_name=t_name, arguments=t_args,
                    )
                elif is_always:
                    saved_rule = rt.permission_rules.add_rule(tool_name=t_name, arguments=t_args)
                if not (isinstance(prop_info, _LiveApproval) and prop_info.once_only):
                    rt.authorized_grants.record_approval_pattern(t_name, summary=t_name[:160])
            except Exception:
                logger.warning("Could not save approval preference for %s", t_name, exc_info=True)
    with rt._approval_waiters_lock:
        entry = rt._approval_waiters.get(approval_id)
        if entry is not None:
            ev, holder = entry
            if not holder:
                holder.append("approved" if is_approved else "denied")
            ev.set()
    resolved_payload: dict[str, Any] = {
        "approval_id": approval_id,
        "decision": "approved" if is_approved else "denied",
        "always": is_always,
    }
    if proposal:
        resolved_payload["tool_name"] = proposal[0]
    if saved_rule:
        resolved_payload["rule"] = saved_rule
    if session_id:
        try:
            cur_gen = rt.hub.current_generation(session_id)
            rt.hub.publish(session_id, "approval.resolved", resolved_payload, generation=cur_gen)
        except Exception:
            logger.debug("Could not stream resolved approval %s", approval_id, exc_info=True)
    rt.global_bus.publish("approval.resolved", {**resolved_payload, "session_id": session_id})
    return "approved" if is_approved else "denied"
