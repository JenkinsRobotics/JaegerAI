"""Goal continuation, liveness watchdog, and mailbox helpers for turn execution."""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from jaeger_contracts import ToolResult

from .liveness import TurnLivenessWatchdog
from .read_budget import FILE_MUTATION_TOOLS, FILE_READ_TOOLS

if TYPE_CHECKING:
    from .loop import AgentLoop
    from .turn import TurnContext

_GOAL_DEFER_RE = re.compile(
    r"\b(?:"
    r"would you like me to|want me to go ahead|shall i (?:proceed|continue|implement|start)|"
    r"let me know if you(?:'d| would)? like|once you (?:confirm|approve)|"
    r"ready to proceed|i can now (?:implement|proceed|apply|build)|"
    r"here is a proposed (?:diff|patch|implementation)|"
    r"if you(?:'d| would) like me to (?:proceed|continue|implement|run)|"
    r"no files(?:,\s*\w+)*(?:,?\s+or\s+\w+)?\s+were\s+(?:modified|changed|edited|touched)|"
    r"next step is (?:executing|implementing|running|building|starting)|"
    r"(?:next step|next verification):\s+\S+|"
    r"awaiting (?:your |owner )?(?:confirmation|approval|go-ahead|switch)"
    r")\b",
    re.IGNORECASE,
)


def _maybe_retry_empty_first_step(
    loop: AgentLoop,
    ctx: TurnContext,
    *,
    step: int,
    total_steps: int,
    empty_retries: int,
    has_tools: bool,
) -> int | None:
    """Retry once with tools still enabled if step 1 returns empty content, zero tools, and no streamed text."""
    if (
        not has_tools
        or len(ctx.tool_history) > 0
        or ctx.metadata.get("_streamed_answer_on_call")
        or step >= total_steps
        or empty_retries >= 1
    ):
        return None
    loop._emit("turn.empty_retry", {"step": step, "retry": empty_retries + 1})
    ctx.messages.append({
        "role": "user",
        "content": (
            "[Empty response retry] Your previous turn produced no text and no tool calls. "
            "Use your available tools now to inspect the requested files/logs and complete the task."
        ),
    })
    return empty_retries + 1


_BARE_INTENT_STEP1_RE = re.compile(
    r"(?:^|(?:,\s*(?:so|and|then)\s+|\b(?:so|first|now),?\s+))"
    r"(?:i(?:['’]ll| will)|let me|i am going to|i['’]m going to)\s+"
    r"(?:start by|first|now|begin by|go ahead and|"
    r"audit|inspect|check|investigate|trace|review|examine|locate|look into|look up|"
    r"search|find|fetch|query|pull|diagnose|list|compare|read|run|fix|report back|summarize|verify)\b",
    re.IGNORECASE,
)
_BARE_INTENT_FINDING_RE = re.compile(
    r"(```|\b(?:but|however|already|proves?|proven|found|finding|verdict|confirmed|failed|passed|blocked|root cause|error:|traceback|line \d+|lines \d+)\b)",
    re.IGNORECASE,
)
_IMPERATIVE_ACTION_RE = re.compile(
    r"\b(?:fix|build|implement|finish|complete|deploy|ship|refactor|update|patch|repair|create|add|remove|migrate|wire|do it(?: all)?|make it|get it done)\b",
    re.IGNORECASE,
)
_PURE_QUESTION_START_RE = re.compile(
    r"^\s*(?:how\s+(?:does|do|is|are|can)|what\s+(?:is|are|does|do)|why\s+(?:does|do|is|are)|when\s+(?:does|do)|where\s+(?:is|are)|explain|describe|compare|summarize|tell\s+me)\b",
    re.IGNORECASE,
)
_ACTION_PLAN_ONLY_RE = re.compile(
    r"(?:###?\s*(?:✅\s*)?(?:action\s+plan|execution\s+plan|implementation\s+plan|plan\b)|"
    r"####?\s*step[- ]by[- ]step|\bstep[- ]by[- ]step\s*:|\bi['’]ll\s+(?:drive|start|tackle|handle|fix|build|implement)\b)",
    re.IGNORECASE,
)


def is_imperative_action_request(prompt: str) -> bool:
    """Return True when the user asked the agent to execute/fix/build rather than answer a question."""
    text = (prompt or "").strip()
    if not text:
        return False
    if text.endswith("?") and _PURE_QUESTION_START_RE.match(text):
        return False
    if _PURE_QUESTION_START_RE.match(text) and not re.search(r"\b(?:and\s+)?(?:fix|implement|build|patch|deploy)\b", text, re.IGNORECASE):
        return False
    return bool(_IMPERATIVE_ACTION_RE.search(text))


def _maybe_retry_bare_intent_first_step(
    loop: AgentLoop,
    ctx: TurnContext,
    content: str,
    *,
    step: int,
    total_steps: int,
    has_tools: bool,
    prompt: str = "",
) -> str | None:
    """Retry once with an action-forcing nudge if step 1 returns only a bare promise or unexecuted plan with zero tool calls."""
    if not has_tools or step != 1 or step >= total_steps or len(ctx.tool_history) > 0:
        return None
    if int(ctx.metadata.get("_bare_intent_retries") or 0) >= 1:
        return None
    raw = (content or "").strip()
    if not raw:
        return None
    unexecuted_action_plan = (
        is_imperative_action_request(prompt)
        and bool(_ACTION_PLAN_ONLY_RE.search(raw))
        and not re.search(r"\b(?:verified|passed|test output|exit code|commit\s+[0-9a-f]{7})\b", raw, re.IGNORECASE)
    )
    if not unexecuted_action_plan:
        if len(raw) > 480 or _BARE_INTENT_FINDING_RE.search(raw):
            return None
        cleaned = re.sub(r"[*_`]+", "", raw).strip()
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", cleaned) if s.strip()]
        if not sentences or len(sentences) > 3 or not any(_BARE_INTENT_STEP1_RE.search(s) for s in sentences):
            return None
    ctx.metadata["_bare_intent_retries"] = 1
    loop._emit("turn.bare_intent_retry", {"step": step, "action_plan": unexecuted_action_plan})
    return (
        "[Action required] Do not stop after writing a plan or narrating future intent with zero tool execution. "
        "Execute step 1 right now using your tools, verify each change, and continue until the requested work is complete."
    )


def _maybe_goal_continuation_nudge(
    loop: AgentLoop,
    ctx: TurnContext,
    content: str,
    *,
    step: int,
    has_tools: bool,
    goal_continuations: int,
    max_goal_continuations: int,
    goal_mode: bool = True,
    prompt: str = "",
) -> str | None:
    """Prevent `/goal` and imperative multi-step turns from stopping early with deferral prose."""
    if not has_tools or goal_continuations >= max_goal_continuations:
        return None
    if not goal_mode and not is_imperative_action_request(prompt):
        return None
    low = (content or "").strip()
    if not low:
        return None
    low_norm = low.lower()
    no_tools_yet = len(ctx.tool_history) == 0
    zero_tool_completion_claim = no_tools_yet and (
        "<!-- goal_complete -->" in low_norm
        or "next step" in low_norm
        or "plan:" in low_norm
        or "action plan" in low_norm
    )
    deferred = bool(_GOAL_DEFER_RE.search(low))
    if not deferred and not zero_tool_completion_claim:
        return None
    loop._emit("turn.goal_continue", {"step": step, "continuation": goal_continuations + 1, "deferred": deferred, "goal_mode": goal_mode})
    if goal_mode:
        return (
            "[Goal harness auto-continue] `/goal` mode is active: do NOT stop to ask for confirmation, defer work, "
            "or emit `<!-- GOAL_COMPLETE -->` with zero tool execution. Execute the concrete steps right now using "
            "your tools (or Tier-1 native agents), run real verification commands, and only finish once verified."
        )
    return (
        "[Multi-step auto-continue] Do NOT stop to ask for confirmation or defer remaining steps that are already "
        "within your permissions. Continue executing and verifying the remaining requested work now, and only stop "
        "once everything requested is verified or genuinely blocked on owner input."
    )


def format_budget_exhausted_fallback(ctx: TurnContext, receipt: Any, *, limit_label: str) -> str:
    """Build a truthful factual progress report when the model summary on budget exhaustion is empty."""
    history = list(ctx.tool_history or ())
    total = len(history)
    ok_cnt = sum(1 for row in history if row.get("ok") is True)
    fail_cnt = total - ok_cnt
    lines = [f"Paused after reaching the {limit_label} ({total} tool calls: {ok_cnt} succeeded, {fail_cnt} failed)."]
    rec_dict = receipt.to_dict() if hasattr(receipt, "to_dict") else {}
    edited = list(rec_dict.get("edited_files") or ())
    if not edited:
        seen_edits: list[str] = []
        for row in history:
            if row.get("ok") is True and str(row.get("tool") or "") in {"edit_file", "write_file", "patch", "apply_patch"}:
                args = row["arguments"] if isinstance(row.get("arguments"), Mapping) else {}
                p = str(args.get("path") or args.get("file_path") or "").strip()
                if p and p not in seen_edits:
                    seen_edits.append(p)
        edited = seen_edits
    if edited:
        lines.append("Modified files: " + ", ".join(edited[:10]))
    passed_cmds = [str(c) for c in (rec_dict.get("passed_commands") or ()) if c]
    if passed_cmds:
        lines.append("Verified commands: " + "; ".join(passed_cmds[:5]))
    reads = [
        str(args["path"]).split("/")[-1][:96] for item in history
        if item.get("ok") and item.get("tool") == "read_file"
        and isinstance(args := item.get("arguments"), Mapping) and args.get("path")
    ]
    if reads:
        lines.append("Inspected " + ", ".join(dict.fromkeys(reads[-8:])) + ".")
    if fail_cnt:
        failed = [str(item.get("tool") or "tool") for item in history if not item.get("ok")]
        lines.append("Failed checks included " + ", ".join(dict.fromkeys(failed[-5:])) + ".")
    lines.append("The requested outcome is unverified. Review remaining checks before deciding.")
    return "\n".join(lines)


def _start_liveness_watchdog(
    loop: AgentLoop, ctx: TurnContext, *, mailbox: Any, cancel_scope: Any
) -> TurnLivenessWatchdog | None:
    if loop._liveness_timeout_s is None:
        return None

    def _on_liveness_timeout(snap: Any, reason: str) -> None:
        loop._emit(
            "turn.liveness_timeout",
            {
                "generation": snap.generation,
                "awake_idle_s": round(snap.awake_idle_s, 2),
                "last_activity": watchdog.last_activity_label,
                "reason": reason,
            },
        )
        if mailbox is not None and hasattr(mailbox, "abort"):
            mailbox.abort(reason)
        if cancel_scope is not None and hasattr(cancel_scope, "cancel"):
            try:
                cancel_scope.cancel(reason)
            except TypeError:
                cancel_scope.cancel()

    gen = int(ctx.metadata.get("generation") or 1)
    watchdog = TurnLivenessWatchdog(
        session_id=loop._session_id,
        timeout_s=loop._liveness_timeout_s,
        poll_s=loop._liveness_poll_s,
        generation=max(1, gen),
        on_timeout=_on_liveness_timeout,
    ).start()
    ctx.metadata["_liveness_touch"] = lambda label="": watchdog.touch(label=label)
    return watchdog


def short_circuit_repeated_invalid_call(ctx: TurnContext, tool_call: Mapping[str, Any]) -> ToolResult | None:
    """Prevent re-executing a byte-identical tool call that already failed argument validation this turn."""
    name = str(tool_call.get("name") or "").strip()
    args = tool_call.get("arguments", {})
    if not name or not isinstance(args, Mapping):
        return None
    sig = json.dumps(dict(args), sort_keys=True, default=str)
    for prior in reversed(ctx.tool_history):
        if prior.get("ok") is not False:
            continue
        code = str(prior.get("error_code") or "")
        if code not in ("invalid_arguments", "invalid_tool_call"):
            continue
        if str(prior.get("tool") or "") != name:
            continue
        prior_sig = json.dumps(prior.get("arguments", {}), sort_keys=True, default=str)
        if prior_sig == sig:
            target = str(prior.get("target_tool") or name)
            return ToolResult(
                tool_name=name,
                ok=False,
                error=(
                    f"Duplicate invalid call blocked for {target}: identical arguments already failed validation "
                    "in this turn. Fix the missing/invalid arguments or call `tool_describe` before retrying."
                ),
                metadata={
                    "error_code": code,
                    "target_tool": target,
                    "duplicate_invalid_blocked": True,
                },
            )
    return None


def repeated_failure_hint(ctx: TurnContext) -> str | None:
    """Inject a pre-halt recovery hint after 2 consecutive identical or same-target validation failures."""
    if len(ctx.tool_history) < 2:
        return None
    h1, h2 = ctx.tool_history[-2], ctx.tool_history[-1]
    if h1.get("ok") is not False or h2.get("ok") is not False:
        return None
    same_exact = (
        h1.get("tool") == h2.get("tool")
        and json.dumps(h1.get("arguments", {}), sort_keys=True, default=str)
        == json.dumps(h2.get("arguments", {}), sort_keys=True, default=str)
    )
    same_invalid = (
        str(h1.get("error_code") or "") in ("invalid_arguments", "invalid_tool_call")
        and str(h2.get("error_code") or "") in ("invalid_arguments", "invalid_tool_call")
        and str(h1.get("target_tool") or h1.get("tool") or "").strip().lower()
        == str(h2.get("target_tool") or h2.get("tool") or "").strip().lower()
    )
    if not (same_exact or same_invalid):
        return None
    target = str(h2.get("target_tool") or h2.get("tool") or "tool")
    return (
        f"LOOP WARNING: Your last 2 calls to `{target}` failed validation or repeated identically. "
        "Do NOT repeat the same invalid call again or this turn will halt. "
        "Read the exact required properties in the error above, fix the argument shape/names (or call `tool_describe`), "
        "or change your approach."
    )


def _drain_step_mailbox(
    loop: AgentLoop,
    ctx: TurnContext,
    state: Any,
    *,
    mailbox: Any,
    abort_priority: Any,
    step: int,
    total_steps: int,
    halted_verdict: str,
) -> tuple[bool, dict[str, Any] | None]:
    """Drain stop/steer messages arriving during model output. Returns (should_continue, terminal_result)."""
    if mailbox is None:
        return False, None
    incoming = mailbox.drain()
    for message in incoming:
        if message.priority == abort_priority:
            loop._emit("turn.aborted", {"step": step, "reason": message.content})
            return False, {
                "verdict": halted_verdict,
                "content": f"Aborted: {message.content}",
                "steps": step,
                "messages": ctx.messages,
                "usage": dict(state.usage),
            }
        state.apply_steer(message.content)
        if step < total_steps:
            message.acknowledge()
    if not incoming:
        return False, None
    if step < total_steps:
        return True, None
    loop._emit("turn.steer_expired", {"step": step})
    text = "The correction arrived at the step limit. The previous action was discarded. Please resume with your correction."
    return False, {
        "verdict": "incomplete",
        "content": text,
        "steps": step,
        "messages": ctx.messages,
        "tool_calls": list(ctx.tool_history),
        "usage": dict(state.usage),
    }


def _finalize_tool_budget_exhausted(
    loop: AgentLoop,
    ctx: TurnContext,
    state: Any,
    *,
    prompt: str,
    step: int,
    tool_call_limit: int,
    tool_calls_made: int,
) -> dict[str, Any]:
    loop._emit("turn.budget_exhausted", {"steps": step, "tool_calls": tool_calls_made})
    content = state.summarize(
        f"The {tool_call_limit}-call turn budget is exhausted. Give a concise progress report for "
        f"the current request ({prompt[:300]}) using existing results only. State what was verified "
        "and anything incomplete, including the next check. Do not call tools or claim unverified success."
    ) or format_budget_exhausted_fallback(ctx, state.receipt, limit_label=f"{tool_call_limit}-call turn budget")
    ctx.messages.append({"role": "assistant", "content": content})
    return state.finish(content, step, budget=True, checkpoint=True)


def _finalize_step_budget_exhausted(
    loop: AgentLoop,
    ctx: TurnContext,
    state: Any,
    *,
    prompt: str,
    total_steps: int,
    cancel_scope: Any,
    mailbox: Any,
) -> dict[str, Any]:
    loop._emit("turn.budget_exhausted", {"steps": total_steps})
    fallback = format_budget_exhausted_fallback(ctx, getattr(state, "receipt", None), limit_label=f"{total_steps}-step turn limit")
    content = fallback
    if not (cancel_scope and getattr(cancel_scope, "is_cancelled", False)) and not (
        mailbox and getattr(mailbox, "has_abort", lambda: False)()
    ):
        ctx.step = total_steps + 1
        content = state.summarize(
            "The tool-step limit for this turn has been reached. Give a concise answer or progress update "
            f"specifically for the current user request ({prompt[:300]}) using the tool results already available. "
            "State what was verified, anything incomplete or blocked, and the next step. Do not ask for or call tools."
        ) or fallback
    ctx.messages.append({"role": "assistant", "content": content})
    return state.finish(content, total_steps, budget=True, checkpoint=True)


def checkpoint_progress(loop, ctx, status):
    """Keep a compact evidence index, never tool outputs or executable plans."""
    reads, mutations = [], []
    for item in ctx.tool_history:
        if not item.get("ok"):
            continue
        args = item.get("arguments") or {}
        if not isinstance(args, Mapping):
            continue
        name = item.get("tool")
        path = str(args.get("path") or args.get("file_path") or "")
        if path and name in FILE_READ_TOOLS:
            reads.append(path)
        elif path and name in FILE_MUTATION_TOOLS:
            mutations.append(path)
    return {
        "status": status, "workspace": str(loop._workspace), "session": ctx.session_id,
        "read": list(dict.fromkeys(reads))[-48:], "changed": list(dict.fromkeys(mutations))[-16:],
        "step": ctx.step, "calls": len(ctx.tool_history),
    }


def checkpoint_investigation(loop, ctx):
    """Stage long investigations inside the existing bounded turn, without auto-dispatch."""
    if len(ctx.tool_history) < 16 or loop._memory is None:
        return ""
    progress = checkpoint_progress(loop, ctx, "in_progress")
    stage = len(progress["read"]) // 16
    if stage <= ctx.metadata.get("_investigation_stage", 0):
        return ""
    ctx.metadata["_investigation_stage"] = stage
    try:
        saved = loop._memory.save_checkpoint(ctx.session_id, {"step": ctx.step, "progress": progress})
    except (OSError, RuntimeError, sqlite3.Error) as exc:
        loop._emit("turn.checkpoint_failed", {"step": ctx.step, "error_type": type(exc).__name__})
        return ""
    loop._emit("turn.investigation_checkpoint", {"step": ctx.step, "checkpoint_id": saved, "stage": stage})
    return ("Investigation checkpoint. Reuse evidence already gathered. Move to the next authorized "
            "implementation or verification step if ready. Otherwise narrow the remaining investigation.")


def resume_progress(loop, ctx, request):
    """Supply evidence on explicit resume without replaying tool calls or approvals."""
    if not re.match(r"^\s*(?:please\s+)?(?:resume|continue|pick up where)\b", request, re.IGNORECASE):
        return
    previous = [m for m in ctx.messages[:-1] if m.get("role") == "assistant" and not m.get("tool_calls")]
    if sum(len(str(m.get("content") or "")) for m in previous) > 12000:
        ctx.metadata["_resume_assistants"] = {m["content"] for m in previous[:-1] if isinstance(m.get("content"), str) and m["content"] != previous[-1].get("content")}
    latest = getattr(loop._memory, "latest_checkpoint", None)
    if not callable(latest) or ctx.session_id in ("", "default"):
        return
    try:
        saved = latest(ctx.session_id)
    except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
        loop._emit("turn.checkpoint_load_failed", {"error_type": type(exc).__name__})
        return
    progress = saved.get("progress") if isinstance(saved, Mapping) else None
    if not isinstance(progress, Mapping) or progress.get("session") != ctx.session_id:
        return
    if progress.get("workspace") != str(loop._workspace) or progress.get("status") not in (
        "in_progress", "budget_exhausted", "incomplete",
    ):
        return
    summary = {}
    for key in ("read", "changed"):
        paths = progress.get(key)
        if isinstance(paths, list):
            summary[key] = [p[-120:] for p in paths if isinstance(p, str) and re.fullmatch(r"[\w./-]+", p)][-24:]
    if not any(summary.values()):
        return
    note = (
        "Earlier checkpoint, historical file names only. Reuse prior findings. Check current diffs before editing. "
        "Do not replay completed actions or assume previous approvals. Only perform the current authorized request. "
        + json.dumps(summary, ensure_ascii=False)
    )
    ctx.messages[-1]["content"] += "\n\n" + note
    loop._emit("turn.checkpoint_resumed", {"step": progress.get("step")})
