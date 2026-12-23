"""Phase 0 red-baseline regression for ContextGuard plain-dict tool schema accounting."""

from __future__ import annotations

from jaeger_memory.context_guard import ContextBudget, ContextGuard


def test_context_guard_counts_plain_dict_tool_schemas() -> None:
    """Tool schemas passed as OpenAI dicts must be counted accurately, not as 1 token."""
    guard = ContextGuard(ContextBudget(ctx_window=64000))
    small = [{"type": "function", "function": {"name": "a", "description": "x" * 10, "parameters": {"type": "object"}}}]
    medium = [{"type": "function", "function": {"name": "b", "description": "x" * 10_000, "parameters": {"type": "object"}}}]
    large = [{"type": "function", "function": {"name": "c", "description": "x" * 50_000, "parameters": {"type": "object"}}}]

    t_small = guard.estimate_messages_tokens([], system_prompt="", tools=small)
    t_med = guard.estimate_messages_tokens([], system_prompt="", tools=medium)
    t_large = guard.estimate_messages_tokens([], system_prompt="", tools=large)

    assert t_med > 2000
    assert t_large > t_med > t_small
