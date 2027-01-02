"""Pure composable AgentLoop implementing ExecutionLoopPort.

Replaces the 2,943-LOC monolithic `jaeger_agent.py` with a clean ~200-LOC loop
combining the strongest donor patterns:
- ag2 (`agent.py`, `middleware/base.py`): onion Middleware wrapping model/tool calls
- hermes-agent (`conversation_loop.py`, `turn_*.py`): explicit TurnVerdict phases
- openai-codex (`tools/parallel.rs`): RW-lock-partitioned parallel tool execution
  (consecutive read-only tool calls execute concurrently; mutating calls serialize)
- Integrated with `ModelPort`, `ToolPort`, `StateMemoryPort`, `ReliabilityPort`,
  and `EventBusPort` (zero coupling to `jaeger_ai`).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from jaeger_contracts import (
    EventBusPort,
    ModelPort,
    ReliabilityPort,
    StateMemoryPort,
    ToolPort,
    ToolResult,
)
from jaeger_memory.compactor import (
    compact_messages,
    estimate_compactor_tokens,
    should_compact,
)
from jaeger_memory.context_guard import ContextBudget, ContextGuard, ContextOverflow
from jaeger_models.invocation import complete_model
from jaeger_models.providers import bind_activity_heartbeat, invoke_model_attempt
from jaeger_tools.builtins import bind_tool_session
from jaeger_contracts.context_receipt import ContextReceipt
from jaeger_tools.registry import bind_tool_execution_controls
from .prompt_compiler import PromptKind, compile_prompt
from .read_budget import ReadBudget

from .auto_recovery import (
    invoke_with_auto_recovery,
    resolve_auto_recovery_cycles,
)
from .backstop import MAX_TOOL_CALLS
from .liveness import resolve_turn_liveness_settings
from .turn import TurnContext, execute_turn

logger = logging.getLogger(__name__)
DEFAULT_COMPACTION_SUMMARY_TIMEOUT_S = 25.0


from .loop_helpers import (
    _BRIDGE_TOOLS,
    _CORE_DIRECT_TOOLS,
    _PROGRESSIVE_THRESHOLD,
    LoopMiddleware,
    _format_deferred_catalog,
    partition_read_write_batches,
    subscription_context,
)


class AgentLoop:
    """Clean, standalone, middleware-composable ExecutionLoopPort."""

    def __init__(
        self,
        *,
        model: ModelPort,
        tools: ToolPort,
        memory: StateMemoryPort | None = None,
        reliability: ReliabilityPort | None = None,
        events: EventBusPort | None = None,
        middlewares: Sequence[LoopMiddleware] = (),
        system_prompt: str = "You are Jaeger, an autonomous engineering agent.",
        max_context_tokens: int | None = None,
        compact_threshold: float | None = None,
        session_id: str = "default",
        name: str = "jaeger_loop",
        verify_after_edit: bool = False,
        progressive_tools: bool = False,
        core_tools: Sequence[str] | None = None,
        toolset_router: Any = None,
        max_active_tools: int = 24,
        workspace: Path | None = None,
        volatile_system_suffix: str = "",
        liveness_timeout_s: float | None = None,
        liveness_poll_s: float | None = None,
        auto_recovery_cycles: int | None = None,
        auto_recovery_schedule: tuple[float, ...] | None = None,
        compaction_summary_timeout_s: float | None = None,
    ) -> None:
        self._name = name
        self._model = model
        self._tools = tools
        self._memory = memory
        self._reliability = reliability
        self._events = events
        self._middlewares = list(middlewares)
        self._system_prompt = system_prompt
        self._volatile_system_suffix = volatile_system_suffix or ""
        self._max_context_tokens = max_context_tokens
        self._compact_threshold = compact_threshold
        self._liveness_timeout_s, self._liveness_poll_s = resolve_turn_liveness_settings(
            timeout_s=liveness_timeout_s,
            poll_s=liveness_poll_s,
        )
        self._auto_recovery_cycles = resolve_auto_recovery_cycles(auto_recovery_cycles)
        self._auto_recovery_schedule = auto_recovery_schedule
        self._compaction_summary_timeout_s = max(
            0.05,
            float(
                compaction_summary_timeout_s
                if compaction_summary_timeout_s is not None
                else os.environ.get("JAEGER_COMPACTION_SUMMARY_TIMEOUT_S", str(DEFAULT_COMPACTION_SUMMARY_TIMEOUT_S))
            ),
        )
        self._window = self._resolve_window()
        self._session_id = session_id
        self._verify_after_edit = bool(verify_after_edit)
        self._progressive_tools = bool(progressive_tools)
        self._core_tools = frozenset(core_tools) if core_tools is not None else _CORE_DIRECT_TOOLS
        self._toolset_router = toolset_router
        self._max_active_tools = max(8, min(int(max_active_tools), 32))
        self._workspace = workspace
        self._active_tool_order: list[str] = []
        self._active_tool_set: set[str] = set()
        self._deferred_catalog_block: str = ""
        self._turn_tools_disabled: bool = False
        self._turn_milestone_rule: str = ""
        self._last_context_receipt: ContextReceipt | None = None
        self._read_budget = ReadBudget(workspace=self._workspace, progress_allowance=16)
        self._read_budget_refused_in_batch: bool = False
        self._read_budget_refusal_reason: str = ""
        self._compactions_in_turn: int = 0
        self._context_guard = ContextGuard(
            ContextBudget(ctx_window=self._window),
            summarizer=self._summarize_for_compaction,
            offloader=self._session_offloader(memory, session_id),
        )
        self._init_progressive_tools()

    @staticmethod
    def _session_offloader(memory: Any, session_id: str) -> Any:
        offloader = getattr(memory, "offloader", None)
        return offloader.for_session(session_id) if hasattr(offloader, "for_session") else None

    def _summarize_for_compaction(self, snippet_text: str) -> str:
        """Bounded structured LLM compaction summary with deterministic fallback on stall/error."""
        raw = str(snippet_text or "")
        if "## Goal & Constraints" in raw and "## Exact Next Step" in raw:
            prompt = raw[:18_000]
        else:
            prompt = (
                "Update the running engineering handoff summary for seamless continuation. "
                "Preserve exact file paths, architectural decisions, root causes, verified test receipts, "
                "open issues, and exact next step using concise Markdown sections:\n\n"
                + raw[:18_000]
            )
        done = threading.Event()
        box: dict[str, Any] = {}

        def _run() -> None:
            try:
                resp = self._model.complete(
                    [{"role": "user", "content": prompt}],
                    tools=[],
                    temperature=0.1,
                    max_tokens=1_100,
                )
                box["text"] = str(resp.get("content") or "").strip()
            except Exception as exc:
                logger.warning("Compaction summary LLM failed; falling back to deterministic digest", exc_info=exc)
                box["text"] = ""
            finally:
                done.set()

        worker = threading.Thread(target=_run, name="jaeger-compact-summary", daemon=True)
        worker.start()
        if not done.wait(self._compaction_summary_timeout_s):
            logger.warning(
                "Compaction summary LLM timed out after %.1fs; falling back to deterministic digest",
                self._compaction_summary_timeout_s,
            )
            self._emit("context.compaction_summary_timeout", {"timeout_s": self._compaction_summary_timeout_s})
            return ""
        return str(box.get("text") or "")

    def _init_progressive_tools(self) -> None:
        """Partition large tool catalogs into a cache-stable core prefix + append-only tail."""
        self._active_tool_order = []
        self._active_tool_set = set()
        self._deferred_catalog_block = ""
        if not self._progressive_tools:
            return
        all_tools = [t for t in (self._tools.list_tools() or ()) if isinstance(t, Mapping) and t.get("name")]
        if len(all_tools) <= _PROGRESSIVE_THRESHOLD:
            return
        # Ensure bridge tools exist before deferring; if absent, keep all tools direct.
        all_names = {str(t["name"]) for t in all_tools}
        if not ({"tool_search", "tool_call"} <= all_names):
            return
        core = [t for t in all_tools if str(t["name"]) in self._core_tools]
        deferred = [t for t in all_tools if str(t["name"]) not in self._core_tools]
        if not core or not deferred:
            return
        for td in sorted(core, key=lambda x: str(x["name"])):
            nm = str(td["name"])
            self._active_tool_order.append(nm)
            self._active_tool_set.add(nm)
        self._deferred_catalog_block = _format_deferred_catalog(deferred)

    @property
    def last_context_receipt(self) -> ContextReceipt | None:
        return self._last_context_receipt

    @property
    def read_budget(self) -> ReadBudget:
        return self._read_budget

    def _model_tool_schemas(self) -> list[Mapping[str, Any]]:
        """Return model-visible tool schemas (append-only prefix order when progressive is active)."""
        if self._turn_tools_disabled:
            return []
        all_tools = [t for t in (self._tools.list_tools() or ()) if isinstance(t, Mapping) and t.get("name")]
        if not self._active_tool_order:
            # Every tool is already direct, so the bridge has nothing to defer. Showing a
            # tool literally named "tool_call" beside the real ones makes Qwen-family models
            # (whose chat template wraps every call in <tool_call> tags) emit the target's
            # arguments under that name instead of the real tool's.
            if all(str(t["name"]) in _BRIDGE_TOOLS for t in all_tools):
                return all_tools
            return [t for t in all_tools if str(t["name"]) not in _BRIDGE_TOOLS]
        by_name = {str(t["name"]): t for t in all_tools}
        return [by_name[nm] for nm in self._active_tool_order if nm in by_name]

    def _promote_tools(self, names: Sequence[str], *, max_total: int = 64) -> list[str]:
        """Append-only promote deferred tools to the tail (preserves LLM prompt KV-cache prefix)."""
        if not self._active_tool_order:
            return []
        from .toolsets import get_default_status_filter
        status_filter = get_default_status_filter()
        added: list[str] = []
        for nm in names:
            if len(self._active_tool_order) >= max_total:
                break
            clean = str(nm or "").strip()
            if not clean or clean in self._active_tool_set:
                continue
            if status_filter is not None:
                try:
                    elig = status_filter.tool_eligibility(clean)
                    if not elig.eligible:
                        continue
                except Exception:
                    logger.debug("Status filter check failed during promotion of %s", clean, exc_info=True)
            self._active_tool_order.append(clean)
            self._active_tool_set.add(clean)
            added.append(clean)
        return added

    def _effective_system_prompt(self) -> str:
        # Strictly preserve KV-prefix cache: cache-stable base + static deferred catalog only.
        # Volatile per-turn context (self._volatile_system_suffix) is injected AFTER history in run_turn().
        return self._system_prompt + (self._deferred_catalog_block or "")

    @property
    def name(self) -> str:
        return self._name

    def _resolve_window(self) -> int:
        """Real model context window: ModelPort.profile -> JAEGER_CTX_WINDOW -> 24k fallback."""
        try:
            profile = self._model.profile(getattr(self._model, "model_id", self._model.name))
            window = int(getattr(profile, "context_window", 0) or 0)
            if window > 0:
                return window
        except Exception:
            logger.debug("Suppressed exception", exc_info=True)
        env_window = os.environ.get("JAEGER_CTX_WINDOW", "").strip()
        if env_window:
            try:
                window = int(env_window)
                if window > 0:
                    return window
            except ValueError as exc:
                logger.debug("_resolve_window: suppressed %s: %s", type(exc).__name__, exc)
        return 24_000

    def select_history(self, prompt: str, newest_first: Iterable[dict[str, str]]) -> list[dict[str, str]]:
        """Keep the newest complete session messages that fit before the current turn."""
        llm_tools = [
            {
                "name": t.get("name", ""),
                "description": t.get("description", ""),
                "schema": t.get("schema", {}),
            }
            for t in self._model_tool_schemas()
        ]
        schemas = json.dumps(llm_tools, ensure_ascii=False, separators=(",", ":"), default=str)
        used = estimate_compactor_tokens([{"content": prompt}, {"content": schemas}],
                                         system_prompt=self._effective_system_prompt())
        min_history_floor = min(int(self._window * 0.20), 2048)
        remaining = max(int(self._window * 0.75) - used, min_history_floor)
        history = []
        for message in newest_first:
            cost = 4 + estimate_compactor_tokens([message])
            if cost > remaining:
                break
            history.append(message)
            remaining -= cost
        return history[::-1]

    @staticmethod
    def _prune_stale_tool_outputs(
        messages: list[dict[str, Any]],
        *,
        keep_recent: int = 4,
        max_old_chars: int = 1600,
        offloader: Any = None,
    ) -> list[dict[str, Any]]:
        """Compact verbose outputs from earlier tool iterations while keeping recent results verbatim.

        Prevents 15-25 step tool runs from re-sending hundreds of KB of stale logs on every step.
        """
        tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
        if len(tool_indices) <= keep_recent:
            return messages
        stale_indices = set(tool_indices[:-keep_recent])
        out: list[dict[str, Any]] | None = None
        for idx in stale_indices:
            msg = messages[idx]
            content = msg.get("content")
            if not isinstance(content, str) or len(content) <= max_old_chars:
                continue
            if "[earlier tool output compacted:" in content:
                continue
            head = content[:900]
            tail = content[-500:]
            omitted = len(content) - len(head) - len(tail)
            if omitted <= 100:
                continue
            if out is None:
                out = list(messages)
            reference = f" [Full output: {offloader.retain(str(msg.get('name') or 'tool'), content).name}]" if offloader else ""
            out[idx] = {
                **msg,
                "content": f"{head}\n... [earlier tool output compacted: {omitted} chars omitted] ...{reference}\n{tail}",
            }
        return out if out is not None else messages

    def _compact(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Preserve prompt/KV cache prefix while under budget; only prune/compact near threshold.

        NEVER mutates historical tool results in-place while comfortably under the
        context window — doing so busts Anthropic/OpenAI/Ollama KV prefix caches every step.
        """
        window = self._window
        sys_msgs = [m for m in messages if m.get("role") == "system"]
        non_sys = [m for m in messages if m.get("role") != "system"]
        sys_text = "\n\n".join(str(m.get("content") or "") for m in sys_msgs) or self._system_prompt
        tool_schemas = self._model_tool_schemas()
        used = self._context_guard.estimate_messages_tokens(non_sys, system_prompt=sys_text, tools=tool_schemas)
        # Only prune stale tool outputs when genuinely approaching context pressure (>=65% of window)
        if used >= int(window * 0.65):
            messages = self._prune_stale_tool_outputs(messages, offloader=self._context_guard.offloader)
            sys_msgs = [m for m in messages if m.get("role") == "system"]
            non_sys = [m for m in messages if m.get("role") != "system"]
            used = self._context_guard.estimate_messages_tokens(non_sys, system_prompt=sys_text, tools=tool_schemas)
        if should_compact(
            messages,
            ctx_window=window,
            used_tokens=used,
            threshold=self._compact_threshold,
            system_prompt=self._system_prompt,
        ):
            before = len(messages)
            changed = False
            try:
                thresh = float(self._compact_threshold) if self._compact_threshold is not None else 0.78
                target_budget = max(256, int(window * min(0.78, thresh)))
                trim = self._context_guard.trim_to_fit(
                    non_sys,
                    system_prompt=sys_text,
                    tools=tool_schemas,
                    target_budget=target_budget,
                )
                messages = [*sys_msgs, *[dict(m) for m in trim.messages]]
                changed = bool(trim.dropped_count or trim.pruned_count or len(messages) < before)
            except ContextOverflow:
                reference = self._context_guard.archive_history(non_sys)
                messages = compact_messages(
                    messages,
                    ctx_window=window,
                    used_tokens=used,
                    threshold=self._compact_threshold,
                    system_prompt=self._system_prompt,
                    summarizer=self._summarize_for_compaction if window >= 4096 else None,
                )
                if reference:
                    messages = [{"role": "system", "content": f"Earlier conversation: {reference} (search_offloaded_output)."}, *messages]
                changed = True
            if changed:
                self._compactions_in_turn += 1
                self._emit("context.compacted", {
                    "used_tokens": used,
                    "ctx_window": window,
                    "messages_before": before,
                    "messages_after": len(messages),
                })
            return messages
        if self._max_context_tokens is not None:
            return self._memory.compact(messages, max_tokens=self._max_context_tokens) if self._memory is not None else messages
        return messages

    def _emit(self, event_type: str, payload: Mapping[str, Any]) -> None:
        if self._events is not None:
            self._events.publish(event_type, payload, session_id=self._session_id)

    def _invoke_model(
        self,
        ctx: TurnContext,
        *,
        allow_tools: bool = True,
        allow_recovery: bool = True,
        allowed_tool_names: frozenset[str] | None = None,
        cancel_event: Any = None,
        mailbox: Any = None,
        cancel_scope: Any = None,
    ) -> Mapping[str, Any]:
        def _single_provider_call(c: TurnContext) -> Mapping[str, Any]:
            tool_schemas = self._model_tool_schemas() if allow_tools else []
            if allowed_tool_names is not None:
                tool_schemas = [
                    schema for schema in tool_schemas
                    if str(schema.get("name") or "").strip().lower() in allowed_tool_names
                ]
            c.metadata["has_check_back"] = any(t.get("name") == "check_back" for t in tool_schemas)
            touch_cb = c.metadata.get("_liveness_touch")
            last_hb = 0.0

            def _heartbeat(label: str = "stream") -> None:
                nonlocal last_hb
                if not callable(touch_cb):
                    return
                now = time.monotonic()
                if now - last_hb >= 0.5:
                    last_hb = now
                    touch_cb(label)

            with bind_activity_heartbeat(_heartbeat if callable(touch_cb) else None):
                return complete_model(
                    self._model,
                    subscription_context(self, c),
                    tools=tool_schemas,
                    cancel_event=cancel_event,
                    session_id=c.session_id,
                )

        def base(c: TurnContext) -> Mapping[str, Any]:
            def _should_interrupt() -> bool:
                if cancel_scope is not None and getattr(cancel_scope, "is_cancelled", False):
                    return True
                if mailbox is not None and (mailbox.has_abort() or len(mailbox) > 0):
                    return True
                return False

            def _on_wait(info: dict[str, Any]) -> None:
                self._emit("turn.recovery_wait", {"step": c.step, **info})
                wait_cb = c.metadata.get("_on_recovery_wait")
                if callable(wait_cb):
                    wait_cb(info)

            def _on_tick() -> None:
                touch_cb = c.metadata.get("_liveness_touch")
                if callable(touch_cb):
                    touch_cb("recovery_wait")

            kwargs: dict[str, Any] = {
                "max_cycles": self._auto_recovery_cycles if allow_recovery else 0,
                "has_streamed_output": lambda: bool(c.metadata.get("_streamed_answer_on_call")),
                "reset_stream_flag": lambda: c.metadata.__setitem__("_streamed_answer_on_call", False),
                "cancel_event": cancel_event,
                "should_interrupt": _should_interrupt,
                "on_wait": _on_wait,
                "on_tick": _on_tick,
            }
            if self._auto_recovery_schedule is not None:
                kwargs["schedule"] = self._auto_recovery_schedule
                kwargs["jitter_ratio"] = 0.0
            def attempt() -> Mapping[str, Any]:
                return invoke_model_attempt(
                    lambda: _single_provider_call(c),
                    on_answer_published=lambda: c.metadata.__setitem__("_streamed_answer_on_call", True),
                )

            return invoke_with_auto_recovery(attempt, **kwargs)

        chain = base
        for mw in reversed(self._middlewares):
            prev = chain
            chain = lambda c, m=mw, nxt=prev: m.on_model_call(c, nxt)
        return chain(ctx)

    def _resolve_tool_name(self, tool_name: str) -> str:
        if self._reliability is not None and hasattr(self._reliability, "resolve_tool_alias"):
            try:
                return str(self._reliability.resolve_tool_alias(tool_name))
            except Exception as exc:
                logger.debug("_resolve_tool_name: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                return tool_name
        return tool_name

    def _invoke_tool(self, ctx: TurnContext, tool_name: str, raw_args: Any) -> ToolResult:
        tool_name = self._resolve_tool_name(tool_name)
        args: Mapping[str, Any]
        if self._reliability is not None:
            spec = getattr(self._tools, "get_spec", lambda _n: None)(tool_name)
            schema = spec.schema if spec is not None else {}
            try:
                args = self._reliability.repair_arguments(tool_name, raw_args, schema)
            except Exception as exc:
                logger.debug("_invoke_tool: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                return ToolResult(tool_name=tool_name, ok=False, error=f"Argument repair failed: {exc}")
        elif isinstance(raw_args, Mapping):
            args = dict(raw_args)
        else:
            return ToolResult(tool_name=tool_name, ok=False, error="Malformed non-dict tool arguments.")

        rv = self._read_budget.check_and_record(tool_name, args)
        if not rv.allowed:
            self._read_budget_refused_in_batch = True
            self._read_budget_refusal_reason = rv.reason or "Read budget exceeded."
            return ToolResult(
                tool_name=tool_name, ok=False, error=self._read_budget_refusal_reason,
                metadata={"read_budget_exceeded": True, "path": rv.path, "file_reads": rv.file_count},
            )

        def base(name: str, a: Mapping[str, Any]) -> ToolResult:
            return self._tools.execute(name, a)

        chain = base
        for mw in reversed(self._middlewares):
            prev = chain
            chain = lambda n, a, m=mw, nxt=prev: m.on_tool_call(ctx, n, a, nxt)
        touch_cb = ctx.metadata.get("_liveness_touch")
        cancel_ev = ctx.metadata.get("_tool_cancel_event")
        if callable(touch_cb):
            touch_cb(f"tool_start:{tool_name}")
        try:
            with (
                bind_tool_session(ctx.session_id),
                bind_tool_execution_controls(
                    cancel_event=cancel_ev,
                    heartbeat=touch_cb if callable(touch_cb) else None,
                ),
            ):
                # Local-only OTel GenAI tool span (restored from the pre-966fd4235 ToolExecutor wiring).
                # Records the tool name and ok/error type only, never arguments or results.
                try:
                    from jaeger_events import mark, tool_span
                except Exception as exc:
                    logger.debug("_invoke_tool: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
                    return chain(tool_name, args)
                with tool_span(tool_name) as current:
                    result = chain(tool_name, args)
                    if getattr(result, "ok", True) is False:
                        mark(current, **{"error.type": "tool_error"})
                    else:
                        self._read_budget.record_file_mutation(tool_name, args)
                    return result
        finally:
            if callable(touch_cb):
                touch_cb(f"tool_done:{tool_name}")

    def _is_read_only(self, tool_name: str) -> bool:
        resolved = self._resolve_tool_name(tool_name)
        if resolved == "ask_user":
            return False  # Keep the active turn context and wait before dispatching sibling tools.
        spec = getattr(self._tools, "get_spec", lambda _n: None)(resolved)
        return bool(spec and getattr(spec, "read_only", False))

    def _execute_tool_batch(
        self,
        ctx: TurnContext,
        tool_calls: Sequence[Mapping[str, Any]],
        *,
        cancel_scope: Any = None,
        call_errors: Mapping[str, str] | None = None,
        mailbox: Any = None,
    ) -> list[tuple[Mapping[str, Any], ToolResult]]:
        """RW-lock-partitioned execution with cooperative CancelScope and mailbox abort checks."""
        def _is_cancelled() -> bool:
            if mailbox is not None:
                has_abort = getattr(mailbox, "has_abort", None)
                if callable(has_abort) and has_abort():
                    return True
            if cancel_scope is None:
                return False
            checker = getattr(cancel_scope, "cancelled", None)
            if callable(checker):
                return bool(checker())
            return bool(getattr(cancel_scope, "is_cancelled", False))

        class _CombinedCancel:
            @staticmethod
            def is_set() -> bool:
                return _is_cancelled()

            @staticmethod
            def wait(timeout: float | None = None) -> bool:
                if _is_cancelled():
                    return True
                abort_ev = getattr(mailbox, "abort_event", None)
                if abort_ev is not None and hasattr(abort_ev, "wait"):
                    abort_ev.wait(timeout=timeout)
                    return _is_cancelled()
                return _is_cancelled()

        prev_cancel = ctx.metadata.get("_tool_cancel_event")
        ctx.metadata["_tool_cancel_event"] = _CombinedCancel()
        from .turn_harness import short_circuit_repeated_invalid_call

        def _run_read_only_batch(batch: list[Mapping[str, Any]]) -> list[tuple[Mapping[str, Any], ToolResult]]:
            if len(batch) == 1:
                tc = batch[0]
                return [(tc, self._invoke_tool(ctx, str(tc.get("name") or ""), tc.get("arguments", {})))]
            out: list[tuple[Mapping[str, Any], ToolResult]] = []
            with ThreadPoolExecutor(max_workers=min(8, len(batch))) as pool:
                futs = [
                    (tc, pool.submit(copy_context().run, self._invoke_tool, ctx, str(tc.get("name") or ""), tc.get("arguments", {})))
                    for tc in batch
                ]
                for tc, fut in futs:
                    if _is_cancelled() and fut.cancel():
                        out.append((
                            tc,
                            ToolResult(
                                tool_name=str(tc.get("name") or ""),
                                ok=False,
                                error="Cancelled by CancelScope/barge-in.",
                            ),
                        ))
                    else:
                        out.append((tc, fut.result()))
            return out

        results: list[tuple[Mapping[str, Any], ToolResult]] = []
        errors = call_errors or {}
        try:
            i = 0
            n = len(tool_calls)
            while i < n:
                error = errors.get(str(tool_calls[i].get("id") or ""))
                if error:
                    tc = tool_calls[i]
                    results.append((tc, ToolResult(tool_name=str(tc.get("name") or ""), ok=False, error=error)))
                    i += 1
                    continue
                if _is_cancelled():
                    tc = tool_calls[i]
                    results.append((
                        tc,
                        ToolResult(
                            tool_name=str(tc.get("name") or ""),
                            ok=False,
                            error="Cancelled by CancelScope/barge-in before execution.",
                        ),
                    ))
                    i += 1
                    continue
                blocked = short_circuit_repeated_invalid_call(ctx, tool_calls[i])
                if blocked is not None:
                    results.append((tool_calls[i], blocked))
                    i += 1
                    continue
                if self._is_call_read_only(tool_calls[i]):
                    batch: list[Mapping[str, Any]] = []
                    while (
                        i < n
                        and str(tool_calls[i].get("id") or "") not in errors
                        and short_circuit_repeated_invalid_call(ctx, tool_calls[i]) is None
                        and self._is_call_read_only(tool_calls[i])
                    ):
                        batch.append(tool_calls[i])
                        i += 1
                    results.extend(_run_read_only_batch(batch))
                else:
                    tc = tool_calls[i]
                    results.append((tc, self._invoke_tool(ctx, str(tc.get("name") or ""), tc.get("arguments", {}))))
                    i += 1
            return results
        finally:
            if prev_cancel is None:
                ctx.metadata.pop("_tool_cancel_event", None)
            else:
                ctx.metadata["_tool_cancel_event"] = prev_cancel

    def _is_call_read_only(self, tc: Mapping[str, Any]) -> bool:
        """Return True if a tool call (including deferred `tool_call` wrappers) is read-only."""
        name = str(tc.get("name") or "")
        if self._is_read_only(name):
            return True
        if name == "tool_call":
            args = tc.get("arguments")
            if isinstance(args, Mapping):
                inner = str(args.get("name") or "").strip()
                if inner:
                    return self._is_read_only(inner)
        return False

    def _apply_turn_toolset_routing(
        self, prompt: str, *, user_request: str | None = None, kind: PromptKind = "direct",
    ) -> None:
        """Compile turn policy/receipt, enforce zero-tool greetings, and pre-promote Domain Toolsets."""
        self._read_budget.reset()
        self._read_budget_refused_in_batch = False
        self._read_budget_refusal_reason = ""
        all_tools = [t for t in (self._tools.list_tools() or ()) if isinstance(t, Mapping) and t.get("name")]
        all_names = [str(t["name"]) for t in all_tools]
        raw_prompt = user_request if (user_request is not None and user_request.strip()) else prompt
        extra = [("volatile_context", self._volatile_system_suffix)] if self._volatile_system_suffix else []
        compiled = compile_prompt(
            kind, prompt=raw_prompt, base_sections=[("system_prompt", self._system_prompt)],
            available_tools=all_names, extra_sections=extra,
        )
        self._last_context_receipt = compiled.receipt
        self._turn_milestone_rule = next((s.text for s in compiled.sections if s.name == "milestone_policy"), "")
        if compiled.policy in ("greeting_zero_tools", "smalltalk_zero_tools"):
            self._turn_tools_disabled = True
            self._active_tool_order, self._active_tool_set, self._deferred_catalog_block = [], set(), ""
            return
        self._turn_tools_disabled = False
        if not self._progressive_tools or self._toolset_router is None:
            return
        if len(all_tools) <= _PROGRESSIVE_THRESHOLD:
            return
        if not ({"tool_search", "tool_call"} <= set(all_names)):
            return
        plan = self._toolset_router.select(
            prompt,
            available_tools=all_names,
            max_active=self._max_active_tools,
        )
        if not plan.active_tools:
            return
        self._active_tool_order = list(plan.active_tools)
        self._active_tool_set = set(plan.active_tools)
        deferred_set = set(plan.deferred_tools)
        deferred = [t for t in all_tools if str(t["name"]) in deferred_set]
        catalog_block = _format_deferred_catalog(deferred)
        excluded_pairs = tuple(getattr(plan, "excluded_tools", ()) or ())
        if excluded_pairs:
            # Routing retains the exact exclusions. Avoid repeating identical module
            # errors in the static prompt for every unavailable tool.
            catalog_block += f"\n[Unavailable tools excluded by module status: {len(excluded_pairs)}]"
        self._deferred_catalog_block = catalog_block

    def run_turn(
        self,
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
        return execute_turn(
            self, prompt, user_request=user_request, max_steps=max_steps, extra_slices=extra_slices,
            max_tool_calls=max_tool_calls, max_read_stall=max_read_stall,
            max_mutating_calls_per_step=max_mutating_calls_per_step, pre_slice_guard=pre_slice_guard,
            history=history, mailbox=mailbox, cancel_scope=cancel_scope,
            goal_mode=goal_mode, max_goal_continuations=max_goal_continuations,
            allow_continue_after_verify=allow_continue_after_verify,
            auto_continue_multistep=auto_continue_multistep,
        )
