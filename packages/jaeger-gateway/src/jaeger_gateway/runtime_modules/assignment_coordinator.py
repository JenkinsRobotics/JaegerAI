"""Assignment worker execution, check-backs tick, bot coordination, and turn evidence."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Mapping
from typing import Any

from jaeger_contracts import SandboxProfile
from jaeger_orchestration import SpecialistBot, TurnEvidence

from ..store import AGENT_SESSION_ID
from ..visuals import INLINE_VISUALS_PROMPT_GUIDE
from .bot_dm_service import (
    append_agent_session,
    append_bot_dm_message,
    ensure_bot_dm_session,
    launch_dispatch_ready,
)
from .subagent_delegator import capture_worker_route, message_subagent, specialist_binding
from .turn_model_router import record_turn_telemetry

logger = logging.getLogger(__name__)


def extract_turn_evidence(res: Mapping[str, Any], *, model_id: str = "") -> TurnEvidence:
    """Extract harness-verified tool counts, mutating vs read-only progress, errors, artifacts, and outward actions."""
    calls = res.get("tool_calls") or []
    ok_tools = 0
    failed_tools = 0
    mutating_tools = 0
    errors: list[str] = []
    outward: list[str] = []
    outward_names = frozenset({
        "send_email", "email_send", "channel_send", "youtube_publish", "social_post",
        "spend_money", "record_business_spend",
    })
    readonly_names = frozenset({
        "read_file", "list_dir", "glob", "grep", "search_workspace", "web_search", "fetch_url",
        "list_mailboxes", "list_check_backs", "list_workers", "task_board_list", "assignment_status",
        "memory_recall", "memory_search", "business_team", "list_files", "find_files", "check_back",
    })
    readonly_shell_re = re.compile(
        r"^\s*(?:curl\s+(?:-s\s+)?(?:--max-time\s+\S+\s+)?(?:http|['\"]http)|ls\b|ps\b|cat\b|head\b|tail\b|"
        r"grep\b|rg\b|find\b|stat\b|wc\b|pwd\b|echo\b|git\s+(?:status|log|diff|show|branch)\b|"
        r"python3?\s+.*(?:status|inspect_q|poll_aether))",
        re.IGNORECASE,
    )
    for c in calls:
        if not isinstance(c, Mapping):
            continue
        tname = str(c.get("tool") or c.get("name") or "").strip()
        ok = bool(c.get("ok", True)) and not c.get("error")
        if ok:
            ok_tools += 1
            is_mutating = tname not in readonly_names
            t_args = c.get("args") if isinstance(c.get("args"), Mapping) else (c.get("arguments") if isinstance(c.get("arguments"), Mapping) else {})
            if tname in outward_names:
                outward.append(tname)
            elif tname in ("shell", "remote_exec"):
                cmd = str(t_args.get("command") or "")
                if re.search(r"\bgit\s+push\b", cmd):
                    outward.append("git push")
                if readonly_shell_re.match(cmd) and not re.search(r"\s(?:-X\s*(?:POST|PUT|DELETE|PATCH)|-d\b|--data|>>?|mv\b|rm\b|cp\b|mkdir\b|sed\s+-i|pytest\b)", cmd):
                    is_mutating = False
            elif tname == "persistent_goals" and str(t_args.get("mode") or "") == "list":
                is_mutating = False
            if is_mutating:
                mutating_tools += 1
        else:
            failed_tools += 1
            err_txt = str(c.get("error") or c.get("output") or f"{tname} failed").strip()[:220]
            if err_txt:
                errors.append(err_txt)
    content = str(res.get("content") or "")
    artifacts: list[str] = []
    for line in content.splitlines():
        m = re.match(r"^\s*[-*•]?\s*(?:\*\*)?ARTIFACT(?:\*\*)?\s*:\s*(.+)$", line, re.IGNORECASE)
        if m:
            art = m.group(1).strip().strip("*_` ")[:220]
            if art and art.lower() not in ("none", "n/a", "null"):
                artifacts.append(art)
    readonly_poll_only = ok_tools > 0 and mutating_tools == 0 and not artifacts
    return TurnEvidence(
        ok_tool_calls=ok_tools,
        failed_tool_calls=failed_tools,
        mutating_tool_calls=mutating_tools,
        readonly_poll_only=readonly_poll_only,
        errors=errors[:10],
        artifacts=artifacts[:15],
        outward_actions=outward[:10],
        steps=int(res.get("steps") or 0),
        model_id=model_id,
    )


def on_goal_status_changed(rt: Any, goal_id: str | None, status: str) -> dict[str, Any]:
    """Cascade-cancel pending check-backs and queued assignments whenever a goal is paused or completed."""
    gid = str(goal_id or "").strip()
    clean_status = str(status or "").strip().lower()
    if not gid or clean_status not in ("paused", "completed"):
        return {"cancelled_check_backs": 0, "cancelled_assignments": 0}
    cb_cnt = rt.check_backs.cancel_for_goal(gid)
    asg_ids = rt.assignments.cancel_for_goal(gid, reason=f"Goal {gid} marked {clean_status}")
    if cb_cnt or asg_ids:
        append_agent_session(
            rt,
            "dispatcher",
            f"Cascade-stopped goal `{gid}` ({clean_status}): cancelled {cb_cnt} check-back(s) and {len(asg_ids)} assignment(s).",
            kind="cascade_cancel",
            meta={"goal_id": gid, "status": clean_status, "cancelled_check_backs": cb_cnt, "cancelled_assignments": len(asg_ids)},
        )
    return {"cancelled_check_backs": cb_cnt, "cancelled_assignments": len(asg_ids)}


def enabled_specialist(rt: Any, bot_id: str) -> SpecialistBot | None:
    """Persisted IDs must not resolve to another bot through a reused display name."""
    key = str(bot_id or "").strip().lower()
    bot = rt.bot_roster.get(key)
    return bot if bot is not None and bot.bot_id == key and bot.enabled else None


class _SpecialistUnavailable(RuntimeError):
    """The named assignee disappeared before the execution lease was acquired."""


def is_specialist_free(rt: Any, bot_id: str) -> bool:
    for a in rt.subagents.list_agents(include_completed=False, limit=24):
        if a.get("status") == "running" and str(a.get("role") or "") == bot_id:
            return False
    return True


def on_assignment_parent_wake(rt: Any, parent: Any, inbox_items: list[dict[str, Any]]) -> None:
    """OpenMausBot §2 wake lane: push verified child settlement summary to parent/chat automatically."""
    lines: list[str] = []
    for it in inbox_items:
        p = it.get("payload") if isinstance(it.get("payload"), Mapping) else {}
        who = str(p.get("assignee") or "worker")
        title = str(p.get("title") or "")[:90]
        kind = str(it.get("kind") or "child_settled")
        if kind == "child_question":
            lines.append(f"- **@{who} needs an answer** on *{title}*: {str(p.get('question') or '')[:300]}")
        else:
            ev = p.get("evidence") if isinstance(p.get("evidence"), Mapping) else {}
            ok_t = int(ev.get("ok_tool_calls") or 0)
            st = str(p.get("status") or "completed")
            res_txt = str(p.get("result") or p.get("outcome_detail") or "")[:360]
            lines.append(f"- **@{who} ({st}, {ok_t} verified tool calls)** on *{title}*: {res_txt}")
    if not lines:
        return
    body = "\n".join(lines)
    append_agent_session(rt, "assignment_runtime", f"Specialists settled:\n{body}", kind="parent_wake")
    rt.mailbox.send(
        "assignment_runtime",
        AGENT_SESSION_ID,
        {"kind": "parent_wake", "message": f"Specialists finished:\n{body}"},
    )
    rt.global_bus.publish(
        "assignment.wake",
        {"parent_id": getattr(parent, "assignment_id", ""), "count": len(lines), "preview": body[:300]},
    )


def publish_assignment_start(rt: Any, started: Any, sid: str) -> None:
    """Send a running status only after the assignment owns its execution lease."""
    payload = {
        "bot_id": started.assignee,
        "session_id": sid,
        "role": "status",
        "status": "running",
        "assignment_id": started.assignment_id,
        "title": started.title,
    }
    rt.global_bus.publish("bot.dm", payload)
    try:
        rt.hub.publish(sid, "bot.dm", payload)
    except Exception:  # A stale progress stream cannot revoke an acquired lease.
        logging.getLogger(__name__).debug("Assignment progress unavailable", exc_info=True)


def run_assignment_worker(rt: Any, assignment_id: str) -> dict[str, Any]:
    """Launch a specialist worker for a standalone `coordinate_bots` or `check_back` assignment."""
    rec = rt.assignments.get(assignment_id)
    if rec is None:
        return {"ok": False, "error": f"Unknown assignment: {assignment_id}"}
    if rec.status not in ("queued", "resume"):
        return {"ok": False, "error": f"Assignment {assignment_id} is {rec.status}"}

    def unavailable() -> dict[str, Any]:
        detail = f"Specialist '{rec.assignee}' is unavailable. Restore or enable it before resuming."
        # Only park this pending assignment. Never stop a worker already in flight.
        with rt._dispatch_chat_lock:
            current = rt.assignments.get(assignment_id)
            if current and current.status in ("queued", "resume"):
                rt.assignments.change_pause(assignment_id, pause=True, note=detail)
        return {"ok": False, "assignment_id": assignment_id, "error": detail}

    bot = enabled_specialist(rt, rec.assignee)
    if bot is None:
        return unavailable()
    is_auto_origin = rec.origin in ("board", "routine", "check_back")
    route = capture_worker_route(rt, bot, is_autonomous=is_auto_origin)
    read_only = rec.mode == "consult"
    child_profile = SandboxProfile(
        workspace=rt.workspace,
        allow_network=not read_only,
        read_only_default=read_only,
    )
    is_direct_dm = rec.origin == "person" and rec.requester.startswith("sess_bot_")
    mode_line = (
        "CONSULTATION MODE: Answer from what you know or quick read-only inspection. Do not modify files or run mutating commands."
        if read_only
        else (
            "DIRECT 1-ON-1 CHAT WITH OWNER: If the owner is asking a conversational question (who you are, your capabilities, quick advice, or follow-up), reply directly and concisely right away without running unnecessary tools. If the owner asks you to inspect, build, debug, research, or run something, use your tools and report verified results."
            if is_direct_dm
            else "WORK MODE: Execute this task end-to-end with your tools and report verified results (file paths, command outputs, artifacts)."
        )
    )
    extra = f"\n[Answer / Follow-up]: {rec.answer}\n" if rec.answer else ""
    if is_direct_dm:
        try:
            recent_dm = [
                m for m in rt.store.list_messages(rec.requester, limit=12, latest=True)
                if (m.get("metadata") or {}).get("status") != "running"
            ][-8:]
            if len(recent_dm) > 1:
                transcript = "\n".join(
                    f"{m.get('role', 'user')}: {str(m.get('content') or '').strip()[:360]}"
                    for m in recent_dm[:-1]
                )
                if transcript:
                    extra = f"\n[Recent 1-on-1 DM Context]:\n{transcript}\n" + extra
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
    if rec.outcome == "continue" and rec.result:
        extra += f"\n[Continuing in place — previous progress]: {rec.result[:600]}\n"
    if rec.outcome == "restart_rerun":
        extra += "\n[Rerunning once after restart — verify any partial work before redoing.]\n"
    if rec.outcome == "owner_resume":
        extra += f"\n[Resume note]: {rec.outcome_detail}\n[Previous progress]: {rec.result[:600]}\n"

    if rec.status == "resume":
        child_results = rt.assignments.list_assignments(parent_id=assignment_id, limit=12)
        extra += "\n".join(
            f"[Child {child.assignment_id} {child.status}] "
            f"{child.question or child.outcome_detail or child.result}"[:500] for child in child_results
        )

    prompt = (
        f"[From {rec.requester} · assignment {rec.assignment_id} · {mode_line}]\n"
        f"Task: {rec.title}\n"
        f"{rec.brief}\n"
        f"{extra}\n"
        f"{INLINE_VISUALS_PROMPT_GUIDE.strip()}\n"
        "If you genuinely cannot proceed without owner input, start a line with `NEEDS INPUT: <exact question>`."
    )
    t0 = time.monotonic()

    def _on_complete(result: Mapping[str, Any]) -> None:
        try:
            res = dict(result or {})
            elapsed_ms = int((time.monotonic() - t0) * 1000)
            meta = rt._subagent_meta.get(str(res.get("agent_id") or "")) or {}
            meta.pop("inherited_route", None)
            bg_model_id = meta.get("model_id", rec.assignee)
            record_turn_telemetry(rt, model_id=str(bg_model_id), prompt=prompt[:400], result=res, elapsed_ms=elapsed_ms)
            ev = extract_turn_evidence(res, model_id=str(bg_model_id))
            full_content = str(res.get("content") or "").strip()
            summary = full_content[:4000]
            verdict = str(res.get("verdict") or "unknown").strip().lower()
            m_q = re.search(r"(?:NEEDS_OWNER_DECISION|NEEDS INPUT)\s*:\s*(.+)", full_content, re.IGNORECASE)
            needs_q = m_q.group(1).strip()[:500] if m_q else ""
            settled = rt.assignments.record_execution_end(
                assignment_id,
                verdict=verdict,
                content=summary,
                evidence=ev,
                hit_step_cap=(verdict == "budget_exhausted"),
                needs_input_question=needs_q,
                error=str(res.get("error") or ""),
            )
            asg = settled.get("assignment") or {}
            will_continue = asg.get("status") == "queued" and asg.get("outcome") == "continue"
            if not will_continue and ((rec.origin == "person" and (full_content or res.get("error"))) or needs_q):
                dm_text = (
                    f"Needs your input on **{rec.title}**:\n{needs_q}"
                    if needs_q
                    else (full_content[:6000] if full_content else f"I ran into an issue handling that request: {res.get('error')}")
                )
                append_bot_dm_message(
                    rt,
                    rec.assignee,
                    "assistant",
                    dm_text,
                    meta={
                        "assignment_id": assignment_id,
                        "goal_id": rec.goal_id,
                        "status": str(asg.get("status") or verdict),
                        "needs_input": bool(needs_q),
                        "ok_tool_calls": ev.ok_tool_calls,
                    },
                )
            if will_continue:
                run_assignment_worker(rt, assignment_id)
            elif rec.requester.startswith("sess_bot_") and asg.get("status") in ("completed", "failed", "cancelled"):
                launch_dispatch_ready(rt, rec.assignee, rec.requester)
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)

    def register_worker(agent_id: str) -> None:
        with rt._dispatch_chat_lock:
            if specialist_binding(enabled_specialist(rt, rec.assignee)) != route["specialist_binding"]:
                raise _SpecialistUnavailable(rec.assignee)
            started = rt.assignments.start_execution(assignment_id, agent_id=agent_id)
        if not started or started.status != "running" or started.agent_id != agent_id:
            raise RuntimeError("Assignment lease is no longer available.")
        rt._subagent_meta[agent_id] = {
            **route,
            "agent_id": agent_id,
            "role": rec.assignee,
            "goal_id": rec.goal_id or rec.assignment_id,
            "assignment_id": assignment_id,
            "read_only": read_only,
            "task": f"[@{rec.assignee}] {rec.title[:180]}",
            "started_at": time.time(),
        }
        if started.requester == "chief" or started.requester.startswith("sess_bot_"):
            sid = ensure_bot_dm_session(rt, rec.assignee)
            publish_assignment_start(rt, started, sid)

    try:
        agent_id = rt.subagents.spawn(
            prompt,
            role=rec.assignee,
            parent_profile=child_profile,
            requested_profile=child_profile,
            depth=max(1, rec.depth),
            parent_id=AGENT_SESSION_ID,
            max_steps=12 if read_only else (24 if rec.origin == "check_back" else 36),
            goal_id=rec.goal_id or rec.assignment_id,
            title=rec.title,
            is_autonomous=is_auto_origin,
            on_start=register_worker,
            on_complete=_on_complete,
        )
    except _SpecialistUnavailable:
        return unavailable()
    append_agent_session(
        rt,
        "chief",
        f"Dispatched @{rec.assignee} on `{rec.title}` (`{assignment_id}`)",
        kind="dispatch",
        meta={"assignment_id": assignment_id, "assignee": rec.assignee, "agent_id": agent_id},
    )

    return {"ok": True, "assignment_id": assignment_id, "agent_id": agent_id, "assignee": rec.assignee}


def check_back_and_assignments_tick(rt: Any, _ctx: dict[str, Any]) -> dict[str, Any]:
    """Fire due check-backs and launch any queued standalone/restarted assignments (zero LLM cost when idle)."""
    governor = rt.governor.snapshot()
    if governor.get("estop_active") or governor.get("active_owner_runs", 0) > 0:
        return {"acted": False}
    fired_any = False
    running_agents = [
        a for a in rt.subagents.list_agents(include_completed=False, limit=24)
        if a.get("status") == "running"
    ]
    running_cnt = len(running_agents)
    running_auto = sum(1 for a in running_agents if a.get("is_autonomous"))
    auto_enabled = bool(rt.initiative.get_config().get("enabled", True))

    cb_slots = min(2, max(0, 2 - running_auto), max(0, 3 - running_cnt)) if auto_enabled else 0
    # Leave due reminders pending until an enabled specialist can accept them.
    if cb_slots > 0 and rt.bot_roster.list_bots(enabled_only=True):
        inactive_goals = {
            g.goal_id for g in rt.learning.list_goals(status=None)
            if str(g.status or "").lower() in ("paused", "completed")
        }
        paused_plans = rt.task_board.paused_plan_ids()
        for cb in rt.check_backs.claim_due(limit=cb_slots, durable_handoff=True, skip_goal_ids=paused_plans):
            if cb.goal_id and cb.goal_id in inactive_goals:
                rt.check_backs.acknowledge_handoff(cb.check_id)
                continue
            bot = rt.bot_roster.pick_best_bot(cb.note)
            if bot is None:
                continue  # The roster changed after claiming. Keep the durable handoff.
            attempt_note = (
                f"\n[Check-back attempt {cb.attempt}/{cb.max_attempts}. "
                + (
                    "THIS IS THE FINAL ATTEMPT — do NOT schedule another check_back; summarize status or escalate with NEEDS INPUT.]"
                    if cb.attempt >= cb.max_attempts
                    else "Only schedule another check_back if real progress occurred; pass goal_id/dedupe_key.]"
                )
            )
            enq = rt.assignments.enqueue(
                assignee=bot.bot_id,
                title=f"Check-back: {cb.note[:100]}",
                brief=(
                    f"Scheduled check-back (set for '{cb.when_text}'): {cb.note}"
                    + (f"\nCondition: {cb.if_condition}" if cb.if_condition else "")
                    + attempt_note
                ),
                requester=cb.session_id,
                origin="check_back",
                reply="resume",
                goal_id=cb.goal_id,
                check_back_id=cb.check_id,
            )
            if enq.get("ok"):
                rt.check_backs.acknowledge_handoff(cb.check_id)
                fired_any = True

    for asg in rt.assignments.list_assignments(status=("queued", "resume"), limit=16, ready_only=True):
        if asg.board_item_id:
            continue
        if running_cnt >= 3:
            break
        if asg.origin in ("board", "routine", "check_back") and (not auto_enabled or running_auto >= 2):
            continue
        if not is_specialist_free(rt, asg.assignee):
            continue
        if run_assignment_worker(rt, asg.assignment_id).get("ok"):
            running_cnt += 1
            if asg.origin in ("board", "routine", "check_back"):
                running_auto += 1
            fired_any = True

    rt.board_dispatcher.poke()
    return {"acted": fired_any, "summary": "Dispatched due check-back/assignment" if fired_any else ""}


def coordinate_bots(
    rt: Any,
    *,
    bot_ids: list[str] | str,
    message: str,
    reason: str = "",
    reply: str = "resume",
    consult: bool = False,
    answer_assignment_id: str = "",
    rework: bool = False,
    record_request_in_dm: bool = True,
    requester: str = "chief",
) -> dict[str, Any]:
    """Chief of Staff coordination tool (`coordinate_bots`). Returns immediately."""
    clean_msg = str(message or "").strip()
    if not clean_msg:
        return {"ok": False, "error": "message is required"}
    if answer_assignment_id:
        prior = rt.assignments.get(answer_assignment_id)
        if prior and enabled_specialist(rt, prior.assignee) is None:
            return {"ok": False, "error": f"Specialist '{prior.assignee}' is unavailable."}
        ans = rt.assignments.answer_question(answer_assignment_id, clean_msg, answered_by="chief")
        if ans.get("ok"):
            started = run_assignment_worker(rt, answer_assignment_id)
            if not started.get("ok"):
                return started
        return ans

    targets = [bot_ids] if isinstance(bot_ids, str) else list(bot_ids or [])
    if not targets:
        best = rt.bot_roster.pick_best_bot(clean_msg)
        if best is None:
            return {"ok": False, "error": "No enabled specialist. Add or enable an agent before delegating."}
        targets = [best.bot_id]

    dispatched: list[dict[str, Any]] = []
    errors: list[str] = []
    for raw_bot in targets[:4]:
        bot = enabled_specialist(rt, str(raw_bot))
        if bot is None:
            avail = ", ".join(b.bot_id for b in rt.bot_roster.list_bots(enabled_only=True))
            errors.append(f"Unknown specialist '{raw_bot}'. Available: {avail}")
            continue
        live_match = next(
            (
                a for a in rt.subagents.list_agents(include_completed=False, limit=24)
                if a.get("status") == "running" and str(a.get("role") or "") == bot.bot_id
            ),
            None,
        )
        if live_match is not None and not rework and not consult:
            steered = message_subagent(rt, agent_id=str(live_match["agent_id"]), message=clean_msg, kind="steer")
            if record_request_in_dm and steered.get("ok"):
                append_bot_dm_message(rt, bot.bot_id, "user", f"Dispatcher: {clean_msg}", meta={"mode": "dispatcher_steer"})
            dispatched.append({"bot_id": bot.bot_id, "action": "steered_live", **steered})
            continue
        enq = rt.assignments.enqueue(
            assignee=bot.bot_id,
            title=reason.strip()[:140] or clean_msg.splitlines()[0][:140],
            brief=clean_msg,
            requester=str(requester or "chief"),
            origin="person",
            mode="consult" if consult else ("notify" if reply == "none" else "work"),
            reply=reply,
            rework=rework,
        )
        if not enq.get("ok"):
            errors.append(str(enq.get("error") or "enqueue failed"))
            continue
        aid = str(enq["assignment"]["assignment_id"])
        if not enq.get("deduped"):
            if record_request_in_dm:
                append_bot_dm_message(rt, bot.bot_id, "user", f"Dispatcher: {clean_msg}",
                                      meta={"assignment_id": aid, "mode": "dispatcher"})
            run_res = run_assignment_worker(rt, aid)
            if not run_res.get("ok"):
                errors.append(run_res["error"])
                continue
            dispatched.append({"bot_id": bot.bot_id, "action": "dispatched", **run_res})
        else:
            dispatched.append({"bot_id": bot.bot_id, "action": "deduped", "assignment_id": aid})
    return {
        "ok": bool(dispatched) and not errors,
        "dispatched": dispatched,
        "errors": errors,
        "note": (
            "Work assigned (non-blocking). End your turn; results arrive automatically when specialists finish."
            if dispatched else "No specialist was dispatched."
        ),
    }


def assignment_status(rt: Any, *, assignment_id: str = "") -> dict[str, Any]:
    if assignment_id:
        rec = rt.assignments.get(assignment_id)
        if rec is None:
            return {"ok": False, "error": f"Unknown assignment: {assignment_id}"}
        return {"ok": True, "assignment": rec.to_dict(), "events": rt.assignments.list_events(assignment_id, limit=20)}
    items = [a.to_dict() for a in rt.assignments.list_assignments(limit=20)]
    return {"ok": True, "assignments": items, "count": len(items)}
