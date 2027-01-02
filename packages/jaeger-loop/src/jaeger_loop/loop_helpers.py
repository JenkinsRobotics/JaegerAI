"""Cohesive middleware protocol, batch partitioning, and deferred tool catalog helpers for AgentLoop."""

from __future__ import annotations

from typing import Any, Callable, Mapping, Protocol, Sequence

from jaeger_contracts import ToolResult

from .turn import TurnContext


class LoopMiddleware(Protocol):
    """Onion middleware hook around model calls and tool executions (ag2 pattern)."""

    def on_model_call(
        self,
        ctx: TurnContext,
        call_next: Callable[[TurnContext], Mapping[str, Any]],
    ) -> Mapping[str, Any]: ...

    def on_tool_call(
        self,
        ctx: TurnContext,
        tool_name: str,
        arguments: Mapping[str, Any],
        call_next: Callable[[str, Mapping[str, Any]], ToolResult],
    ) -> ToolResult: ...


def partition_read_write_batches(
    items: Sequence[Any],
    is_read_only: Callable[[Any], bool],
) -> list[tuple[bool, list[Any]]]:
    """RW-lock batch partitioner (openai-codex parallel.rs pattern).

    Groups consecutive read-only items into parallel batches ``(True, [...])``
    while keeping each mutating item as a single serial batch ``(False, [item])``.
    """
    batches: list[tuple[bool, list[Any]]] = []
    i = 0
    n = len(items)
    while i < n:
        if is_read_only(items[i]):
            run: list[Any] = []
            while i < n and is_read_only(items[i]):
                run.append(items[i])
                i += 1
            batches.append((True, run))
        else:
            batches.append((False, [items[i]]))
            i += 1
    return batches


_CORE_DIRECT_TOOLS = frozenset({
    "ask_user",
    "shell",
    "read_file",
    "write_file",
    "edit_file",
    "apply_patch",
    "search_files",
    "glob",
    "execute_code",
    "memory_remember",
    "memory_recall",
    "memory_list",
    "memory_forget",
    "session_search",
    "session_list",
    "session_delete",
    "propose_work_plan",
    "propose_scheduled_job",
    "list_scheduled_jobs",
    "manage_scheduled_job",
    "delegate_task",
    "web_search",
    "web_fetch",
    "self_health",
    "avatar_perform",
    "switch_character",
    "droid_look",
    "droid_act",
    "desk_light",
    "audio_output",
    "identify_room_people",
    "remember_person",
    "save_operator_calibration",
    "watch_along_recall",
    "open_in_browser",
    "tool_search",
    "tool_describe",
    "tool_call",
})

_PROGRESSIVE_THRESHOLD = 24
_BRIDGE_TOOLS = frozenset({"tool_search", "tool_describe", "tool_call"})


def _format_deferred_catalog(deferred_tools: Sequence[Mapping[str, Any]]) -> str:
    """Compact deterministic summary of deferred tool categories (< 450 chars, preserves KV cache)."""
    if not deferred_tools:
        return ""
    counts: dict[str, int] = {}
    total = 0
    for td in deferred_tools:
        name = str(td.get("name") or "").strip()
        if not name:
            continue
        total += 1
        prefix = name.split("_", 1)[0] if "_" in name else "other"
        counts[prefix] = counts.get(prefix, 0) + 1
    if not total:
        return ""
    top_groups = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:14]
    summary = ", ".join(f"{grp}({cnt})" for grp, cnt in top_groups)
    extra = len(counts) - len(top_groups)
    if extra > 0:
        summary += f", +{extra} more groups"
    return (
        f"\nDeferred tools ({total} not loaded to save context: {summary}): "
        "call `tool_search(query=...)` if you need a tool outside your active schemas."
    )



def subscription_context(loop: Any, ctx: TurnContext) -> list[dict[str, Any]]:
    """Project stateless CLI input without changing the stored conversation or checkpoint."""
    messages = ctx.messages
    model = str(getattr(loop._model, "model_id", ""))
    if model.partition(":")[0] not in {"agy", "agy-gemini", "agy-claude", "grok", "gemini-cli"}:
        return messages
    # Drop only exact retries immediately following an empty owner cancellation.
    # Never erase a tool action, steering, or a different instruction.
    skipped = set()
    for i in range(2, len(messages)):
        request, reply, retry = messages[i - 2:i + 1]
        if (request.get("role") == "user" and request == retry
                and reply.get("role") == "assistant" and not reply.get("tool_calls")
                and reply.get("content") == "Aborted: Stopped by owner"):
            skipped.update((i - 2, i - 1))
    if skipped:
        messages = [m for i, m in enumerate(messages) if i not in skipped]
    # Give every new batch one full pass. Keep the latest batch intact for synthesis.
    last = next((i for i in range(len(messages) - 1, -1, -1)
                 if messages[i].get("role") == "assistant" and messages[i].get("tool_calls")), None)
    offloader = loop._context_guard.offloader
    if last is not None and offloader is not None:
        recent = sum(m.get("role") == "tool" for m in messages[last + 1:])
        if recent and any(m.get("role") == "tool" and len(str(m.get("content", ""))) > 1600 for m in messages[:last]):
            try:
                messages = loop._prune_stale_tool_outputs(messages, keep_recent=recent, offloader=offloader)
            except OSError as exc:
                # Never discard evidence if the complete result could not be retained.
                loop._emit("turn.retention_failed", {"error_type": type(exc).__name__})
    prior = ctx.metadata.get("_resume_assistants", ())
    if not prior:
        return messages
    return [
        {**msg, "content": msg["content"][:600] + "\n[Older reply shortened for resume]\n" + msg["content"][-400:]}
        if msg.get("role") == "assistant" and not msg.get("tool_calls")
        and isinstance(msg.get("content"), str) and len(msg["content"]) > 1400 and msg["content"] in prior else msg
        for msg in messages
    ]
