"""Execute a single turn with per-turn budgets, evidence, and middleware."""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any

from jaeger_models.http_transport import ModelCallCancelled

from .auto_recovery import RecoveryInterruptedError
from .backstop import MAX_TOOL_CALLS
from .budget import TurnBudget, TurnBudgetLimits
from .check_binding import capture_shell_check, snapshot_before_shell_check
from .convergence import _CODE_EDIT_TOOLS, _VERIFY_TOOLS, TaskConvergenceController
from .liveness import ACTIVE_LIVENESS_WATCHDOG, TurnLivenessWatchdog
from .read_budget import synthesize_on_read_budget
from .skill_hints import attach_request_skill_hints
from .task_evidence import unchanged_write
from .tool_calls import (
    maybe_retry_tool_parse_error,
    normalize_tool_calls,
    unique_adjacent_reads,
    unwrap_bridge_calls,
)
from .turn_harness import (
    _drain_step_mailbox,
    _finalize_step_budget_exhausted,
    _finalize_tool_budget_exhausted,
    _maybe_goal_continuation_nudge,
    _maybe_retry_bare_intent_first_step,
    _maybe_retry_empty_first_step,
    _start_liveness_watchdog,
    checkpoint_investigation,
    checkpoint_progress,
    repeated_failure_hint,
    resume_progress,
)
from .verification_hints import attach_proof_hints
from .verification_receipt import TurnVerificationReceipt

if TYPE_CHECKING:
    from .loop import AgentLoop

logger = logging.getLogger(__name__)
_TOOL_TEXT = re.compile(r"<(?:ai:)?tool_call>\s*(?:<function=|<function_name>|\{)", re.IGNORECASE)


def _unexecuted_action(text: str) -> bool:
    # An example inside a fenced block or inline code is ordinary documentation.
    return any(_TOOL_TEXT.search(part) for part in text.split("`")[::2])


class TurnVerdict(str, Enum):
    COMPLETE = "complete"
    LOOP_HALTED = "loop_halted"
    BUDGET_EXHAUSTED = "budget_exhausted"
    ERROR = "error"


@dataclass
class TurnContext:
    session_id: str
    messages: list[dict[str, Any]]
    step: int = 0
    tool_history: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class _TurnState:
    """Accumulate evidence and usage for this run only."""

    loop: AgentLoop
    ctx: TurnContext
    convergence: TaskConvergenceController
    has_edit_tool: bool
    has_verify_tool: bool
    mailbox: Any = None
    cancel_scope: Any = None
    resources: TurnBudget = field(default_factory=lambda: TurnBudget(TurnBudgetLimits()))
    receipt: TurnVerificationReceipt = field(default_factory=TurnVerificationReceipt)
    served_model: str | None = None
    served_models: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=lambda: {
        "prompt_tokens": 0, "completion_tokens": 0, "cache_read_tokens": 0, "model_calls": 0,
    })

    def finish(self, content: str, step: int, *, budget=False, checkpoint=False) -> dict[str, Any]:
        loop, ctx = self.loop, self.ctx
        evidence = self.convergence.evidence
        outcome = evidence.assessment()
        if label := self.convergence.inline_run:
            proof = outcome.setdefault("verification", {"artifacts": [], "runs": [], "issues": []})
            proof["runs"] = [*proof["runs"], {"command": label, "exit_code": 0}]
        if not outcome.get("error"):
            issue = ""
            if loop._verify_after_edit and self.convergence.missing_test_result(content):
                issue = "I changed the code but couldn't confirm a passing test after the last edit."
            elif (self.convergence.test_run_requested and not self.convergence.inline_run
                  and self.receipt.unsupported_pass(content)):
                issue = "I couldn't confirm a passing test run for this request. The result remains unverified."
            elif _unexecuted_action(content):
                issue = "The model printed a tool request as text. That action did not run."
            elif evidence.answer and content.strip() and not budget:
                checked = evidence.answer.checked_answer(content)
                if checked is None:
                    issue = "I couldn't confirm a single matching value in the file and the reply."
                else:
                    content = checked
            if issue:
                proof = outcome.setdefault("verification", {"artifacts": [], "runs": [], "issues": []})
                proof["issues"].append(issue)
                outcome.update(verdict="incomplete", ok=False, content=issue, error=issue)
        if not content.strip() and not outcome.get("error"):
            error = "The model returned no usable final answer."
            if ctx.tool_history:
                succeeded = sum(row["ok"] is True for row in ctx.tool_history)
                failed = len(ctx.tool_history) - succeeded
                error += f" Of the tool calls, {succeeded} succeeded and {failed} failed. Review their results before retrying."
            outcome.update(verdict="incomplete", ok=False, content=error, error=error)
        if outcome:
            content = outcome.get("content", content)
            ctx.messages[-1]["content"] = content
        verdict = outcome.get("verdict", TurnVerdict.BUDGET_EXHAUSTED.value if budget else TurnVerdict.COMPLETE.value)
        if checkpoint:
            outcome["checkpoint_id"] = (
                loop._memory.save_checkpoint(loop._session_id, {"messages": ctx.messages, "step": step, "progress": checkpoint_progress(loop, ctx, verdict)})
                if loop._memory is not None else None
            )
        if not budget or outcome.get("error"):
            loop._emit("turn.complete", {"step": step, "verdict": verdict})
        return {
            "verdict": verdict, "content": content, "steps": step,
            "messages": ctx.messages, "tool_calls": list(ctx.tool_history),
            "usage": dict(self.usage),
            "served_model": self.served_model,
            "served_models": list(self.served_models),
            **({"hinted_skills": ctx.metadata["hinted_skills"]} if ctx.metadata.get("hinted_skills") else {}),
            "provider_confirmed": bool(self.served_model),
            "context_compactions": int(getattr(loop, "_compactions_in_turn", 0)),
            "verification_receipt": self.receipt.to_dict(), "resource_budget": self.resources.snapshot(),
            **({"context_receipt": receipt.to_dict()} if (receipt := getattr(loop, "last_context_receipt", None)) is not None else {}),
            **outcome,
        }

    def record_usage(self, resp_obj: Any) -> None:
        loop, ctx, usage_totals = self.loop, self.ctx, self.usage
        if not isinstance(resp_obj, Mapping):
            return
        usage_totals["model_calls"] += 1
        self.resources.observe_iteration(ctx.step)
        sm = str(resp_obj.get("served_model") or "").strip()
        if sm:
            self.served_model = sm
            if sm not in self.served_models:
                self.served_models.append(sm)
        u = resp_obj.get("usage")
        if not isinstance(u, Mapping):
            return
        try:
            pt = max(0, int(u.get("prompt_tokens") or u.get("input_tokens") or 0))
            usage_totals["prompt_tokens"] += pt
            completion = max(0, int(u.get("completion_tokens") or u.get("output_tokens") or 0))
            usage_totals["completion_tokens"] += completion
            self.resources.observe_usage(prompt_tokens=pt, completion_tokens=completion)
            usage_totals["cache_read_tokens"] += max(
                0, int(u.get("cache_read_tokens") or u.get("cached_tokens") or u.get("cache_read_input_tokens") or 0)
            )
            cc = max(0, int(u.get("cache_creation_tokens") or u.get("cache_creation_input_tokens") or 0))
            if cc > 0:
                usage_totals["cache_creation_tokens"] = usage_totals.get("cache_creation_tokens", 0) + cc
            if pt > 0:
                loop._context_guard.observed_call(
                    pt,
                    ctx.messages,
                    system_prompt=loop._effective_system_prompt(),
                    tools=loop._model_tool_schemas(),
                )
        except (TypeError, ValueError):
            logger.debug("Ignoring malformed model usage counters")

    def summarize(self, instruction: str, *, recovery: bool = False) -> str | None:
        """Only an actual blank reply qualifies for one retry. Errors and tool proposals do not."""
        touch_cb = self.ctx.metadata.get("_liveness_touch")
        if callable(touch_cb):
            touch_cb("summarize_start")
        self.ctx.messages.append({"role": "user", "content": instruction})
        try:
            reply = self.loop._invoke_model(
                self.ctx, allow_tools=False, allow_recovery=not recovery,
                cancel_event=getattr(self.mailbox, "abort_event", None),
                mailbox=self.mailbox, cancel_scope=self.cancel_scope,
            )
            if callable(touch_cb):
                touch_cb("summarize_done")
            self.record_usage(reply)
            if not reply.get("tool_calls") and not self._interrupted():
                return str(reply.get("content") or "").strip()
        except ModelCallCancelled:
            raise
        except (RuntimeError, ValueError, TypeError, OSError, KeyError, AttributeError) as exc:
            self.loop._emit("turn.summary_failed", {"error_type": type(exc).__name__})
        finally:
            self.ctx.messages.pop()
        return None

    def _interrupted(self) -> bool:
        return bool(getattr(self.cancel_scope, "is_cancelled", False) or self.mailbox)

    def recover_empty(self, prompt: str) -> str:
        ctx = self.ctx
        if self._interrupted() or ctx.metadata.get("_streamed_answer_on_call"):
            return ""
        self.loop._emit("turn.empty_recovery", {"step": ctx.step})
        # Finish from existing evidence only. Hold the candidate until its shape is validated.
        ctx.metadata["_pending_verification"] = True
        return self.summarize(
            "Your previous response had no text. Answer the user's request directly and concisely "
            f"using the information already gathered above. Do not call tools.\nUser request: {prompt[:300]}",
            recovery=True,
        ) or ""

    def apply_steer(self, content: str) -> None:
        """A correction supersedes response formatting at either mailbox boundary."""
        self.ctx.metadata["steered"] = True
        self.convergence.evidence.drop_answer_constraint()
        self.update_verification()
        self.ctx.messages.append({"role": "user", "content": f"[STEER] {content}"})

    def update_verification(self) -> None:
        proof = self.convergence.evidence
        self.ctx.metadata["_pending_verification"] = bool(
            proof.answer or proof.assessment().get("error")
            or (not proof.command and self.loop._verify_after_edit and self.has_verify_tool
                and self.convergence.needs_verification)
        )

    def literal_reply(self) -> str | None:
        """Only one successful, requested file read may supply a literal reply."""
        proof = self.convergence.evidence
        history = self.ctx.tool_history
        if (
            proof.answer and proof.answer.literal
            and len(history) == 1 and history[0]["tool"] == "read_file" and history[0]["ok"]
            and proof.reads == {proof.answer.path: "read"} and not proof.assessment().get("error")
        ):
            return proof.answer.literal
        return None

    def record_batch(self, batch_results, before=None, prior_runs=0) -> str | None:
        loop, ctx, step = self.loop, self.ctx, self.ctx.step
        strategy_hint: str | None = None
        step_read_counted = False
        for tc, res in batch_results:
            tc_id = str(tc.get("id") or f"call_{step}")
            t_name = loop._resolve_tool_name(str(tc.get("name") or ""))
            t_args = tc.get("arguments", {})
            is_ro = loop._is_call_read_only(tc)
            count_this_read = not step_read_counted
            if is_ro:
                step_read_counted = True
            runs = self.convergence.evidence.runs
            previous = prior_runs, len(self.receipt.commands_run)
            self.receipt.record_tool(
                t_name,
                t_args,
                ok=bool(res.ok),
                returncode=(res.metadata or {}).get("returncode") if isinstance(res.metadata, Mapping) else None,
                output=str(res.output or ""),
                unchanged=unchanged_write(t_name, res), result=res,
            )
            hint = self.convergence.record_tool_result(
                t_name,
                t_args if isinstance(t_args, Mapping) else None,
                ok=res.ok,
                unchanged=unchanged_write(t_name, res),
                verified_write=(
                    t_name == res.tool_name == "write_file" and res.ok
                    and isinstance(res.metadata, Mapping) and res.metadata.get("write_verified") is True
                ),
                returncode=res.metadata.get("returncode") if isinstance(res.metadata, Mapping) else None,
                shell_receipt=res if t_name == res.tool_name and t_name in {"shell", "execute_code"} else None,
                missing_python=(
                    t_name == res.tool_name == "shell" and not res.ok and not res.truncated
                    and isinstance(res.metadata, Mapping) and res.metadata.get("process_diagnostic") is True
                    and bool(re.fullmatch(
                        r"\[stderr\]\n/bin/sh: (?:\d+: |line \d+: )?python: (?:command )?not found",
                        (res.output or "").strip(),
                    ))
                ),
                read_only=is_ro,
                has_check_back=bool(ctx.metadata.get("has_check_back")),
                has_edit_tool=self.has_edit_tool,
                has_verify_tool=self.has_verify_tool,
                verify_edits=loop._verify_after_edit,
                count_read_stall=count_this_read,
            )
            capture_shell_check(before, previous, t_name, res, self.receipt.commands_run, runs)
            if hint:
                strategy_hint = hint
            res_meta = res.metadata if isinstance(res.metadata, Mapping) else {}
            if (res.ok and t_name in ("tool_search", "tool_describe")) or (
                not res.ok and t_name == "tool_call" and res_meta.get("error_code") == "invalid_arguments"
            ):
                matched = res_meta.get("matched_tools")
                if isinstance(matched, Sequence) and not isinstance(matched, (str, bytes)):
                    promoted = loop._promote_tools(matched)
                    if promoted:
                        loop._emit("tools.promoted", {"step": step, "tools": promoted})
            hist_entry: dict[str, Any] = {"tool": t_name, "arguments": t_args, "ok": res.ok}
            if res_meta.get("error_code"):
                hist_entry["error_code"] = str(res_meta["error_code"])
            if res_meta.get("target_tool"):
                hist_entry["target_tool"] = str(res_meta["target_tool"])
            if res.ok and res.output:
                loop.read_budget.confirm_read(t_name, t_args)
            self.resources.observe_tool_result(res_meta.get("tool_cost"))
            ctx.tool_history.append(hist_entry)
            loop._emit("tool.result", {"step": step, "tool": t_name, "ok": res.ok})
            raw_tool_text = res.output if res.ok else f"ERROR: {res.error}"
            # Only local process tools explicitly prepare bounded, scrubbed failure evidence.
            # An arbitrary failed tool can carry sensitive payloads in its output.
            if (
                not res.ok and res.output and res.tool_name in {"shell", "execute_code"}
                and (res.metadata or {}).get("process_diagnostic") is True
            ):
                raw_tool_text += "\n" + res.output
            if len(raw_tool_text) > 12_000:
                raw_tool_text = _bounded_output(loop, t_name, raw_tool_text)
            if t_name == "read_file" and isinstance(t_args, Mapping):
                self.convergence.evidence.record_visible_read(t_args, res, raw_tool_text)
            ctx.messages.append({
                "role": "tool",
                "name": t_name,
                "tool_call_id": tc_id,
                "content": raw_tool_text,
            })
        return strategy_hint

    def halted(self) -> dict[str, Any] | None:
        loop, ctx, step = self.loop, self.ctx, self.ctx.step
        if loop._reliability is not None and loop._reliability.check_loop(ctx.tool_history):
            loop._emit("turn.loop_halted", {"step": step})
            last_err = next(
                (
                    f"{m.get('name')}: {str(m.get('content') or '').splitlines()[0][:180]}"
                    for m in reversed(ctx.messages)
                    if m.get("role") == "tool" and str(m.get("content") or "").startswith("ERROR:")
                ),
                "",
            )
            halt_msg = (
                f"Halted: repeated tool-call loop detected. Last error — {last_err}"
                if last_err
                else "Halted: repeated tool-call loop detected."
            )
            return {
                "verdict": TurnVerdict.LOOP_HALTED.value,
                "content": halt_msg,
                "steps": step,
                "messages": ctx.messages,
                "tool_calls": list(ctx.tool_history),
                "usage": dict(self.usage),
            }
        return None


def _bounded_output(loop: AgentLoop, name: str, text: str) -> str:
    offloader = loop._context_guard.offloader
    if offloader is not None and hasattr(offloader, "maybe_offload"):
        try:
            return offloader.maybe_offload(name, text)[0]
        except (ValueError, TypeError, OSError, RuntimeError) as exc:
            loop._emit("tool.offload_failed", {"tool": name, "error_type": type(exc).__name__})
    return text[:6000] + f"\n... [truncated {len(text) - 9000} chars] ...\n" + text[-3000:]


def _repeated_failure_hint(ctx: TurnContext) -> str | None:
    return repeated_failure_hint(ctx)


def _bound_calls(loop, tool_calls, remaining_tool_calls, mutation_limit):
    tool_calls_truncated = len(tool_calls) > remaining_tool_calls
    if tool_calls_truncated:
        tool_calls = tool_calls[:remaining_tool_calls]
    mutation_count = 0
    bounded_tool_calls = []
    mutation_batch_truncated = False
    for tool_call in tool_calls:
        resolved_name = loop._resolve_tool_name(str(tool_call.get("name") or "")).strip().lower()
        if resolved_name in _CODE_EDIT_TOOLS:
            mutation_count += 1
            if mutation_count > mutation_limit:
                mutation_batch_truncated = True
                continue
        bounded_tool_calls.append(tool_call)
    return bounded_tool_calls, tool_calls_truncated, mutation_batch_truncated


def _initial_context(loop: AgentLoop, prompt: str, history, user_request=None) -> tuple[TurnContext, set[str]]:
    volatile_tail = loop._volatile_system_suffix.strip()
    milestone_rule = loop._turn_milestone_rule.strip()
    if milestone_rule:
        volatile_tail = f"{volatile_tail}\n{milestone_rule}".strip() if volatile_tail else milestone_rule
    user_content = (
        f"<system-reminder>\n{volatile_tail}\n</system-reminder>\n\n{prompt}"
        if volatile_tail
        else prompt
    )
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": loop._effective_system_prompt()},
        *(dict(message) for message in history),
        {"role": "user", "content": user_content},
    ]
    ctx = TurnContext(session_id=loop._session_id, messages=messages)
    resume_progress(loop, ctx, user_request or prompt)
    used_call_ids = {str(row["tool_call_id"]) for row in messages if row.get("tool_call_id")}
    for row in messages:
        used_call_ids.update(
            str(call["id"]) for call in row.get("tool_calls") or ()
            if isinstance(call, Mapping) and call.get("id")
        )
    return ctx, used_call_ids


def _drain_deferred_lsp_notes(session_id: str, *, wait_s: float = 0.0, errors_only: bool = False) -> str | None:
    """Drain (or boundedly settle) owner-isolated deferred LSP diagnostics for ``session_id``."""
    owner = str(session_id or "").strip()
    if not owner:
        return None
    try:
        from jaeger_lsp import get_lsp_manager
    except ImportError:
        logger.debug("Optional jaeger_lsp unavailable while draining deferred notes")
        return None
    mgr = get_lsp_manager()
    notes = mgr.wait_deferred(owner, timeout_s=wait_s) if wait_s > 0 else mgr.drain_deferred(owner)
    if not notes:
        return None
    lines: list[str] = []
    for note in notes:
        diags = [d for d in note.diagnostics if (d.severity == "error" if errors_only else True)]
        if not diags:
            continue
        summary = "; ".join(f"L{d.line}: {d.message}" for d in diags[:6])
        lines.append(f"- {note.path} [{note.server_id}]: {summary}")
    if not lines:
        return None
    return (
        "[LSP deferred diagnostics] Newly introduced diagnostics arrived from the persistent language server:\n"
        + "\n".join(lines)
        + "\nInspect and fix any real errors before finishing."
    )


def _maybe_turn_end_nudge(
    loop: AgentLoop,
    ctx: TurnContext,
    convergence: TaskConvergenceController,
    *,
    step: int,
    has_edit_tool: bool,
    has_verify_tool: bool,
    has_browser_verify: bool = False,
    has_shell: bool = False,
    lsp_checked: list[bool],
    quality_checked: list[bool] | None = None,
    quality_baseline: Mapping[str, Mapping[tuple[str, str, str], int]] | None = None,
) -> str | None:
    if not lsp_checked[0]:
        lsp_checked[0] = True
        if lsp_msg := _drain_deferred_lsp_notes(ctx.session_id, wait_s=1.5, errors_only=True):
            loop._emit("turn.lsp_deferred_nudge", {"step": step, "session_id": ctx.session_id})
            return lsp_msg
    nudge = convergence.maybe_finish_nudge(
        workspace=loop._workspace,
        has_edit_tool=has_edit_tool,
        has_verify_tool=has_verify_tool,
        verify_edits=loop._verify_after_edit,
        has_browser_verify=has_browser_verify, has_shell=has_shell,
    )
    if nudge:
        loop._emit("turn.verify_nudge", {"step": step, "files": list(convergence.mutated_files)})
        return nudge
    from .quality_gate import maybe_quality_gate_nudge

    return maybe_quality_gate_nudge(
        loop, step=step, has_edit_tool=has_edit_tool, mutated_files=convergence.mutated_files,
        quality_checked=quality_checked, quality_baseline=quality_baseline,
    )


def _check_step_interrupts(
    loop: AgentLoop,
    ctx: TurnContext,
    state: _TurnState,
    *,
    step: int,
    cancel_scope: Any,
    mailbox: Any,
    abort_priority: Any,
) -> dict[str, Any] | None:
    if cancel_scope is not None and getattr(cancel_scope, "is_cancelled", False):
        loop._emit("turn.cancelled", {"step": step})
        return {
            "verdict": TurnVerdict.LOOP_HALTED.value,
            "content": "Cancelled by CancelScope.",
            "steps": step - 1,
            "messages": ctx.messages,
            "usage": dict(state.usage),
        }
    if mailbox is not None:
        for m in mailbox.drain():
            if m.priority == abort_priority:
                loop._emit("turn.aborted", {"step": step, "reason": m.content})
                return {
                    "verdict": TurnVerdict.LOOP_HALTED.value,
                    "content": f"Aborted: {m.content}",
                    "steps": step - 1,
                    "messages": ctx.messages,
                    "usage": dict(state.usage),
                }
            state.apply_steer(m.content)
            m.acknowledge()
    return None


def _execute_and_record_tool_batch(
    loop: AgentLoop, ctx: Any, state: _TurnState, tool_calls: Sequence[Mapping[str, Any]],
    *, has_edit_tool: bool, quality_baseline: dict[str, Any], cancel_scope: Any,
    call_errors: dict[str, str], mailbox: Any, step: int,
) -> tuple[int, str | None]:
    from .quality_gate import snapshot_quality_if_needed

    snapshot_quality_if_needed(loop._workspace, has_edit_tool, tool_calls, quality_baseline)
    prior_runs = len(state.convergence.evidence.runs)
    before = snapshot_before_shell_check(loop._workspace, state.convergence.evidence.command, tool_calls)
    batch_results = loop._execute_tool_batch(ctx, tool_calls, cancel_scope=cancel_scope, call_errors=call_errors, mailbox=mailbox)
    strategy_hint = state.record_batch(batch_results, before, prior_runs)
    if lsp_note := _drain_deferred_lsp_notes(ctx.session_id, wait_s=0.0):
        loop._emit("turn.lsp_deferred_delivered", {"step": step, "session_id": ctx.session_id})
        strategy_hint = f"{strategy_hint}\n\n{lsp_note}" if strategy_hint else lsp_note
    return len(batch_results), strategy_hint


def execute_turn(
    loop: AgentLoop,
    prompt: str,
    *,
    user_request: str | None = None,
    max_steps: int = 20,
    extra_slices: int = 0,
    max_tool_calls: int = MAX_TOOL_CALLS,
    max_read_stall: int = 8,
    max_mutating_calls_per_step: int = 4,
    pre_slice_guard: Any = None,
    history: Sequence[Mapping[str, Any]] = (),
    mailbox: Any = None,
    cancel_scope: Any = None,
    goal_mode: bool = False,
    max_goal_continuations: int = 3,
    allow_continue_after_verify: bool = False,
    auto_continue_multistep: bool = False,
) -> Mapping[str, Any]:
    from .primitives import MailPriority, instantiate_middlewares_for_run

    saved_middlewares = loop._middlewares
    loop._middlewares = instantiate_middlewares_for_run(saved_middlewares, loop._session_id)
    liveness_wd: TurnLivenessWatchdog | None = None
    liveness_token = None
    try:
        loop._apply_turn_toolset_routing(prompt, user_request=user_request)
        loop._compactions_in_turn = 0
        ctx, used_call_ids = _initial_context(loop, prompt, history, user_request)
        issued_call_ids: set[str] = set()
        liveness_wd = _start_liveness_watchdog(loop, ctx, mailbox=mailbox, cancel_scope=cancel_scope)
        liveness_token = ACTIVE_LIVENESS_WATCHDOG.set(liveness_wd)
        convergence = TaskConvergenceController(
            prompt if user_request is None else user_request,
            max_read_stall=max_read_stall, workspace=loop._workspace,
        )
        proof = convergence.evidence
        tool_call_limit = max(1, min(int(max_tool_calls), 400))
        tool_warning_at = max(1, int(tool_call_limit * 0.85))
        available_tool_names = {str(t.get("name") or "").strip().lower() for t in (loop._tools.list_tools() or ()) if isinstance(t, Mapping)}
        has_edit_tool = bool(available_tool_names & _CODE_EDIT_TOOLS)
        has_verify_tool = bool(available_tool_names & _VERIFY_TOOLS)
        has_browser_verify = "browser_verify_local" in available_tool_names
        has_shell = "shell" in available_tool_names
        attach_proof_hints(loop, ctx, proof, available_tool_names, prompt if user_request is None else user_request)
        attach_request_skill_hints(loop, ctx, prompt if user_request is None else user_request, available_tool_names)
        tool_calls_made, tool_budget_warned, parse_retries, goal_continuations, empty_retries = 0, False, 0, 0, 0
        lsp_checked, quality_checked, quality_baseline = [False], [False], {}
        slice_steps = max(1, max_steps)
        total_steps = slice_steps * (1 + min(8, max(0, extra_slices)))
        state = _TurnState(
            loop, ctx, convergence, has_edit_tool, has_verify_tool, mailbox, cancel_scope,
            resources=TurnBudget(TurnBudgetLimits(max_tool_calls=tool_call_limit, max_iterations=total_steps)),
            receipt=TurnVerificationReceipt(workspace=loop._workspace),
        )
        mutation_limit = max(1, min(int(max_mutating_calls_per_step), 16))

        loop._emit("turn.start", {"prompt": prompt, "max_steps": max_steps,
                                  "max_tool_calls": tool_call_limit, "max_read_stall": max_read_stall,
                                  "goal_mode": bool(goal_mode)})

        for step in range(1, total_steps + 1):
            if halted := _check_step_interrupts(
                loop, ctx, state, step=step, cancel_scope=cancel_scope, mailbox=mailbox, abort_priority=MailPriority.ABORT,
            ):
                return halted

            # Drain Stop and Steer before projecting a verified, single-field read.
            if literal := state.literal_reply():
                ctx.messages.append({"role": "assistant", "content": literal})
                return state.finish(literal, step - 1, checkpoint=True)
            ctx.step = step
            if liveness_wd is not None:
                liveness_wd.touch(label=f"step_{step}_compact")
            ctx.messages = loop._compact(ctx.messages)

            if step > slice_steps and (step - 1) % slice_steps == 0:
                if pre_slice_guard is not None and pre_slice_guard():
                    loop._emit("turn.estop_halted", {"step": step})
                    return {
                        "verdict": TurnVerdict.LOOP_HALTED.value,
                        "content": "Halted by E-Stop before continuation slice.",
                        "steps": step - 1,
                        "messages": ctx.messages,
                        "usage": dict(state.usage),
                    }
                loop._emit("turn.continued", {"step": step, "slice_steps": slice_steps})
            loop._emit("step.model_start", {"step": step})
            if liveness_wd is not None:
                liveness_wd.touch(label=f"step_{step}_model")
            try:
                resp = loop._invoke_model(
                    ctx,
                    allowed_tool_names=(
                        frozenset({"shell"}) if proof.awaiting_run and has_shell
                        else _VERIFY_TOOLS if convergence.must_verify_now else None
                    ),
                    cancel_event=getattr(mailbox, "abort_event", None),
                    mailbox=mailbox,
                    cancel_scope=cancel_scope,
                )
            except (RecoveryInterruptedError, ModelCallCancelled):
                resp = {}
            if liveness_wd is not None:
                liveness_wd.touch(label=f"step_{step}_model_done")
            state.record_usage(resp)
            should_continue, mailbox_terminal = _drain_step_mailbox(
                loop, ctx, state,
                mailbox=mailbox, abort_priority=MailPriority.ABORT,
                step=step, total_steps=total_steps, halted_verdict=TurnVerdict.LOOP_HALTED.value,
            )
            if mailbox_terminal is not None:
                return mailbox_terminal
            if should_continue:
                continue
            content = str(resp.get("content") or "")
            tool_calls, call_errors = normalize_tool_calls(
                resp.get("tool_calls"), step=step, used_ids=used_call_ids, issued_ids=issued_call_ids,
                allow_repair=loop._reliability is not None,
            )
            tool_calls = unwrap_bridge_calls(tool_calls, loop._model_tool_schemas())
            tool_calls, tool_calls_truncated, mutation_batch_truncated = _bound_calls(
                loop, unique_adjacent_reads(tool_calls, call_errors), tool_call_limit - tool_calls_made, mutation_limit,
            )

            reasoning_items = resp.get("codex_reasoning_items")
            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": content,
                **({"tool_calls": tool_calls} if tool_calls else {}),
                **(
                    {"codex_reasoning_items": list(reasoning_items)}
                    if isinstance(reasoning_items, list) and reasoning_items
                    else {}
                ),
            }
            ctx.messages.append(assistant_msg)
            if not tool_calls:
                if cancel_scope is not None and cancel_scope.is_cancelled:
                    return {"verdict": TurnVerdict.LOOP_HALTED.value, "content": content or "Cancelled.", "steps": step, "messages": ctx.messages, "usage": dict(state.usage)}
                if (retry := maybe_retry_tool_parse_error(loop, ctx, resp, step=step, total_steps=total_steps, parse_retries=parse_retries)) is not None:
                    parse_retries = retry
                    continue
                if not content.strip():
                    ctx.messages.pop()
                    if (next_empty := _maybe_retry_empty_first_step(loop, ctx, step=step, total_steps=total_steps, empty_retries=empty_retries, has_tools=bool(available_tool_names))) is not None:
                        empty_retries = next_empty
                        continue
                    content = "" if empty_retries >= 1 else state.recover_empty(prompt)
                    ctx.messages.append({"role": "assistant", "content": content})
                    return state.finish(content, step, checkpoint=True)
                if step < total_steps:
                    if nudge := _maybe_turn_end_nudge(
                        loop, ctx, convergence, step=step, has_edit_tool=has_edit_tool,
                        has_verify_tool=has_verify_tool, has_browser_verify=has_browser_verify, has_shell=has_shell,
                        lsp_checked=lsp_checked, quality_checked=quality_checked, quality_baseline=quality_baseline,
                    ):
                        ctx.messages.append({"role": "user", "content": nudge, "_synthetic_nudge": True})
                        continue
                    effective_req = prompt if user_request is None else user_request
                    if intent_nudge := _maybe_retry_bare_intent_first_step(
                        loop, ctx, content, step=step, total_steps=total_steps,
                        has_tools=bool(available_tool_names), prompt=effective_req,
                    ):
                        ctx.messages.append({"role": "user", "content": intent_nudge, "_synthetic_nudge": True})
                        continue
                    if (goal_mode or auto_continue_multistep) and (goal_nudge := _maybe_goal_continuation_nudge(
                        loop, ctx, content, step=step, has_tools=bool(available_tool_names),
                        goal_continuations=goal_continuations, max_goal_continuations=max(0, int(max_goal_continuations)),
                        goal_mode=bool(goal_mode), prompt=effective_req,
                    )):
                        goal_continuations += 1
                        ctx.messages.append({"role": "user", "content": goal_nudge, "_synthetic_nudge": True})
                        continue
                return state.finish(content, step, checkpoint=True)

            batch_count, strategy_hint = _execute_and_record_tool_batch(
                loop, ctx, state, tool_calls,
                has_edit_tool=has_edit_tool, quality_baseline=quality_baseline,
                cancel_scope=cancel_scope, call_errors=call_errors, mailbox=mailbox, step=step,
            )
            tool_calls_made += batch_count
            if getattr(loop, "_read_budget_refused_in_batch", False):
                return synthesize_on_read_budget(loop, ctx, state, prompt, step)
            if proof.awaiting_run and proof.rejected >= 3:
                ctx.messages.append({"role": "assistant", "content": ""})
                return state.finish("", step)
            state.update_verification()

            # Hard-stop guarantee: check cancellation/abort and loop detector immediately after tool batch.
            if stopped := (
                _check_step_interrupts(loop, ctx, state, step=step, cancel_scope=cancel_scope, mailbox=mailbox, abort_priority=MailPriority.ABORT)
                or state.halted()
            ):
                return stopped

            stage_hint = checkpoint_investigation(loop, ctx)
            strategy_hint = strategy_hint or stage_hint
            if mutation_batch_truncated:
                loop._emit("turn.mutation_batch_limited", {"step": step, "limit": mutation_limit})
                strategy_hint = (
                    f"PER-STEP WRITE LIMIT: executed {mutation_limit} file mutations and deferred the rest. "
                    "Inspect those results; run the narrowest targeted verification before making more edits."
                )

            force_reason = (
                convergence.force_synthesis_reason(loop._workspace, allow_continue_after_verify=bool(goal_mode or allow_continue_after_verify))
                if tool_calls_made < tool_call_limit and not tool_calls_truncated else None
            )
            if force_reason:
                loop._emit("turn.convergence_forced", {"step": step, "reason": force_reason})
                content = state.summarize(
                    f"Convergence guard: {force_reason}. Stop using tools and answer the current request now "
                    "from the evidence already gathered. If a requested side effect was not completed, say so "
                    "plainly; do not claim success."
                )
                content = state.recover_empty(prompt) if content == "" else content or ""
                ctx.messages.append({"role": "assistant", "content": content})
                return state.finish(content, step)

            if not tool_budget_warned and tool_calls_made >= tool_warning_at:
                tool_budget_warned = True
                strategy_hint = (
                    f"TOOL BUDGET: {tool_call_limit - tool_calls_made} calls remain this turn. "
                    "Use the results already gathered and finish now unless one essential action remains."
                )

            if tool_calls_made >= tool_call_limit or tool_calls_truncated:
                return _finalize_tool_budget_exhausted(
                    loop, ctx, state, prompt=prompt, step=step,
                    tool_call_limit=tool_call_limit, tool_calls_made=tool_calls_made,
                )

            if stopped := state.halted():
                return stopped
            strategy_hint = strategy_hint or loop.read_budget.progress_hint(call_errors) or _repeated_failure_hint(ctx)
            strategy_hint = strategy_hint or (proof.interaction and proof.interaction.next_hint())
            if strategy_hint and step < total_steps:
                loop._emit("turn.strategy_shift", {"step": step, "hint": strategy_hint})
                ctx.messages.append({"role": "user", "content": strategy_hint, "_synthetic_nudge": True})

        return _finalize_step_budget_exhausted(
            loop, ctx, state, prompt=prompt, total_steps=total_steps, cancel_scope=cancel_scope, mailbox=mailbox,
        )
    finally:
        if liveness_token is not None:
            ACTIVE_LIVENESS_WATCHDOG.reset(liveness_token)
        if liveness_wd is not None:
            liveness_wd.stop()
        loop._middlewares = saved_middlewares
