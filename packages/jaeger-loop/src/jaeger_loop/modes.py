"""Execution modes for jaeger-loop: exactly ``chat``, ``agent`` and ``plan``.

Adapted from OpenCode (MIT) Tab-switched ``build`` / ``plan`` agent modes, reshaped to
Matthew's three-mode rule (parity map C1):

- ``AgentMode.CHAT``: conversation only. No tools run; every tool call is refused.
- ``AgentMode.AGENT``: the normal full authorized toolset (formerly ``build``).
- ``AgentMode.PLAN``: strictly read-only analysis and planning; denies all
  mutating tools (file edits, shell writes, external sends, hardware motion)
  with a clear guidance message so the model plans safely without side effects.

The legacy value ``"build"`` is still accepted by :meth:`AgentMode.parse` and is migrated to
``AgentMode.AGENT`` so stored settings and older clients keep working. It is never returned.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Callable, Mapping

from jaeger_contracts import ToolResult

# Old stored or client-sent values that map onto the current modes.
LEGACY_MODE_ALIASES: dict[str, str] = {"build": "agent"}


class AgentMode(str, Enum):
    CHAT = "chat"
    AGENT = "agent"
    PLAN = "plan"

    @classmethod
    def parse(cls, value: str | AgentMode | None) -> AgentMode:
        if isinstance(value, cls):
            return value
        raw = (value or cls.AGENT.value).strip().lower()
        raw = LEGACY_MODE_ALIASES.get(raw, raw)
        for mode in cls:
            if raw == mode.value:
                return mode
        raise ValueError(f"unsupported agent mode {value!r}; expected 'chat', 'agent' or 'plan'")


AGENT_MODE_VALUES: tuple[str, ...] = tuple(m.value for m in AgentMode)

CHAT_MODE_SYSTEM_NOTE = (
    "Execution mode: CHAT (conversation only). Answer directly from the conversation and what you "
    "already know. Do not call any tools; tool calls are refused in this mode. If the request needs "
    "tools, say so and suggest switching to AGENT mode."
)

PLAN_MODE_SYSTEM_NOTE = (
    "Execution mode: PLAN (strictly read-only). Inspect files, search, analyze, and produce a clear "
    "step-by-step plan, but do NOT edit files, run mutating commands, or trigger external side effects "
    "until the user switches to AGENT mode."
)


def mode_system_note(mode: AgentMode) -> str:
    """System prompt note for ``mode`` (empty for AGENT)."""
    if mode == AgentMode.CHAT:
        return CHAT_MODE_SYSTEM_NOTE
    if mode == AgentMode.PLAN:
        return PLAN_MODE_SYSTEM_NOTE
    return ""


class PlanModeMiddleware:
    """LoopMiddleware that enforces the mode's tool gating.

    CHAT refuses every tool call. PLAN refuses mutating tools. AGENT passes everything through.
    """

    def __init__(
        self,
        *,
        is_read_only: Callable[[str], bool],
        mode_getter: Callable[[], AgentMode],
        extra_allowed_tools: frozenset[str] = frozenset(),
    ) -> None:
        self._is_read_only = is_read_only
        self._mode_getter = mode_getter
        self._extra_allowed = frozenset(t.strip().lower() for t in extra_allowed_tools if t.strip())

    def on_model_call(self, ctx: Any, call_next: Callable[[Any], Mapping[str, Any]]) -> Mapping[str, Any]:
        return call_next(ctx)

    def on_tool_call(
        self,
        ctx: Any,
        tool_name: str,
        arguments: Mapping[str, Any],
        call_next: Callable[[str, Mapping[str, Any]], ToolResult],
    ) -> ToolResult:
        mode = self._mode_getter()
        if mode == AgentMode.CHAT:
            return ToolResult(
                tool_name=tool_name,
                ok=False,
                output="",
                error=(
                    f"Blocked in CHAT mode (conversation only): tool '{tool_name}' was not run. "
                    "Switch execution mode to 'agent' to use tools."
                ),
            )
        if mode == AgentMode.PLAN:
            low = (tool_name or "").strip().lower()
            if low not in self._extra_allowed and not self._is_read_only(tool_name):
                return ToolResult(
                    tool_name=tool_name,
                    ok=False,
                    output="",
                    error=(
                        f"Blocked in PLAN mode (read-only): tool '{tool_name}' can mutate state. "
                        "Switch execution mode to 'agent' to execute changes."
                    ),
                )
        return call_next(tool_name, arguments)


__all__ = [
    "AGENT_MODE_VALUES",
    "AgentMode",
    "CHAT_MODE_SYSTEM_NOTE",
    "LEGACY_MODE_ALIASES",
    "PLAN_MODE_SYSTEM_NOTE",
    "PlanModeMiddleware",
    "mode_system_note",
]
