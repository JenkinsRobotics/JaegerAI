"""Interactive and standing-grant tool approval coordination."""

from __future__ import annotations

import os
import threading
import time
from typing import Any, Mapping

from jaeger_authority.canonical import is_owner_actor, is_untrusted_actor
from jaeger_authority.destructive import destructive_reason, shell_command_reason
from jaeger_authority.safety_floor import catastrophic_reason
from jaeger_contracts import AutonomyMode

from ..permissions import (
    derive_permission_pattern,
    is_catastrophic_action,
    is_external_effect_tool,
)
from ..store import AGENT_SESSION_ID, MAIN_CHAT_SESSION_ID
from . import _ACTIVE_TURN_CONTEXT
from .approval_policy import resolve_effective_approval_level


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

    # 6. External side effects: governed by per-bot send_policy & daily spending_limit_usd (never auto when tainted)
    if is_external_effect_tool(tool_name, tier):
        if tainted or bot is None or bot.send_policy != "allow_connected":
            return False
        if tool_name.strip().lower() in ("spend_money", "record_business_spend"):
            raw_amt = args.get("amount_usd", args.get("amount", 0.0))
            try:
                amt = float(raw_amt or 0.0)
            except (TypeError, ValueError):
                return False
            ok_spend, _ = rt.permission_rules.check_spending_limit(
                scope_key=f"bot:{bot.bot_id}",
                amount_usd=amt,
                limit_usd=bot.spending_limit_usd,
                record=True,
            )
            return ok_spend
        return True

    # 7. FULL_ACCESS: run all non-catastrophic, non-blocked, non-external actions without nagging!
    if effective_mode == AutonomyMode.FULL_ACCESS and is_owner_actor(actor) and not tainted:
        return True

    # 8. ASK_ON_WRITE: always ask unless matched by an explicit Allow/Session rule above
    if effective_mode == AutonomyMode.ASK_ON_WRITE:
        return False

    # 9. AUTO_ACCEPT_EDITS: auto-approve local file edits only
    if effective_mode == AutonomyMode.AUTO_ACCEPT_EDITS:
        return tool_name.strip().lower() in ("write_file", "edit_file") and tier == "write_local"

    # 10. WORKSPACE_SANDBOX ('Approve for me' / Auto): non-destructive work under standing grants auto-approves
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


def request_tool_approval(rt: Any, proposal: Any, verdict: Any) -> bool:
    """Non-dropping approval gate routing interactive & background approvals to Main Chat SSE."""
    if standing_grant_auto_approves(rt, proposal):
        return True
    has_ui_listener = has_live_ui(rt)
    turn_ctx = _ACTIVE_TURN_CONTEXT.get()
    from_worker = False
    if turn_ctx is None:
        # Never silently drop background approvals in 0ms: persist a non-blocking card on Main Chat!
        session_id = MAIN_CHAT_SESSION_ID
        generation = 0
        from_worker = True
    else:
        session_id, generation = turn_ctx
        if session_id == AGENT_SESSION_ID:
            session_id = MAIN_CHAT_SESSION_ID
            generation = 0
            from_worker = True

    tool_name = str(getattr(proposal, "tool_name", "tool") or "tool")
    args = dict(getattr(proposal, "arguments", {}) or {})
    preview = str(args.get("command") or args.get("path") or args.get("file_path") or args)[:280]
    reason = str(getattr(verdict, "reason", "Approval required") or "Approval required")
    prefix = "[Background worker] " if from_worker else ""
    rule_pattern, rule_label = derive_permission_pattern(tool_name, args)
    prompt_text = f"{prefix}{reason}\nAction: {tool_name}({preview})"
    if session_id == MAIN_CHAT_SESSION_ID:
        rt.store.main_chat_session()
    effective_gen = max(1, int(generation))
    row = rt.store.create_approval(
        session_id, tool_name, prompt_text, execution_generation=effective_gen,
    )
    aid = str(row["approval_id"])

    ev = threading.Event()
    holder: list[str] = []
    with rt._approval_waiters_lock:
        rt._approval_waiters[aid] = (ev, holder)
        rt._approval_proposals[aid] = (tool_name, args)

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
    try:
        rt.hub.publish(session_id, "approval.requested", payload, generation=generation)
    except Exception:  # noqa: BLE001
        try:
            cur_gen = int(getattr(rt.hub._stream, "current_generation", lambda _s: 0)(session_id) or 0)  # noqa: SLF001
            rt.hub.publish(session_id, "approval.requested", payload, generation=cur_gen)
        except Exception:  # noqa: BLE001
            pass
    rt.global_bus.publish("approval.requested", payload)

    env_timeout = os.environ.get("JAEGER_APPROVAL_TIMEOUT_S", "").strip()
    if env_timeout:
        timeout_s = max(0.5, float(env_timeout))
    elif has_ui_listener:
        timeout_s = 300.0
    else:
        unattended_env = os.environ.get("JAEGER_UNATTENDED_APPROVAL_TIMEOUT_S", "").strip()
        timeout_s = max(0.5, float(unattended_env)) if unattended_env else 1800.0
    deadline = time.monotonic() + timeout_s
    mailbox = rt.coordinator.get_active_mailbox(session_id)
    try:
        while time.monotonic() < deadline:
            if not from_worker and mailbox is not None and mailbox.has_abort():
                return False
            if rt.governor.snapshot().get("estop_active"):
                return False
            if ev.wait(timeout=0.5):
                decision = holder[0] if holder else "denied"
                return decision in ("approve", "approved", "allow", "allow_always", "always", "yes") and not (
                    not from_worker and mailbox is not None and mailbox.has_abort()
                )
        return False
    finally:
        with rt._approval_waiters_lock:
            rt._approval_waiters.pop(aid, None)
            rt._approval_proposals.pop(aid, None)
        if rt.store.resolve_approval(aid, decision="deny", note="Approval window closed"):
            notify_approval_resolved(rt, aid, "denied", session_id)


def notify_approval_resolved(rt: Any, approval_id: str, decision: str, session_id: str = "") -> None:
    """Wake any blocked tool call waiting on this approval, save Always-Allow rule if chosen, and publish SSE."""
    clean_dec = str(decision or "denied").strip().lower()
    is_always = clean_dec in ("allow_always", "always")
    is_session = clean_dec in ("allow_session", "session")
    is_approved = is_always or is_session or clean_dec in ("approve", "approved", "allow", "yes")
    saved_rule: dict[str, Any] | None = None
    if is_approved:
        with rt._approval_waiters_lock:
            prop_info = rt._approval_proposals.get(approval_id)
        if is_session and prop_info is not None:
            try:
                t_name, t_args = prop_info
                saved_rule = rt.permission_rules.add_session_rule(
                    session_id=session_id or MAIN_CHAT_SESSION_ID,
                    tool_name=t_name,
                    arguments=t_args,
                )
            except Exception:  # noqa: BLE001
                pass
        if is_always:
            try:
                if prop_info is not None:
                    t_name, t_args = prop_info
                    saved_rule = rt.permission_rules.add_rule(tool_name=t_name, arguments=t_args)
                else:
                    rec = rt.store.get_approval(approval_id) if hasattr(rt.store, "get_approval") else None
                    if isinstance(rec, Mapping):
                        saved_rule = rt.permission_rules.add_rule(
                            tool_name=str(rec.get("tool_name") or "tool"),
                            summary=str(rec.get("prompt") or "")[:140],
                        )
            except Exception:  # noqa: BLE001
                pass
        try:
            rec = rt.store.get_approval(approval_id) if hasattr(rt.store, "get_approval") else None
            if isinstance(rec, Mapping):
                pat = str(rec.get("tool_name") or rec.get("action") or "").strip()
                if pat:
                    rt.authorized_grants.record_approval_pattern(
                        pat,
                        summary=str(rec.get("reason") or rec.get("summary") or pat)[:160],
                    )
        except Exception:  # noqa: BLE001
            pass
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
    if saved_rule:
        resolved_payload["rule"] = saved_rule
    if session_id:
        try:
            cur_gen = int(getattr(rt.hub._stream, "current_generation", lambda _s: 0)(session_id) or 0)  # noqa: SLF001
            rt.hub.publish(session_id, "approval.resolved", resolved_payload, generation=cur_gen)
        except Exception:  # noqa: BLE001
            pass
    rt.global_bus.publish("approval.resolved", {**resolved_payload, "session_id": session_id})
