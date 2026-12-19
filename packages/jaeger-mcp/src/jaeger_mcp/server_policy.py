"""Fail-closed loopback, approval, and budget policies for the JaegerAI MCP Server."""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, Literal, Mapping

# Tools that must never be invoked over the external MCP bridge (prevents
# recursive MCP loops, interactive UI deadlocks, or self-restarting the gateway).
BLOCKED_EXACT_TOOLS: frozenset[str] = frozenset({
    "ask_user",
    "gateway_restart",
    "tool_call",
    "tool_describe",
    "tool_search",
})
BLOCKED_PREFIXES: tuple[str, ...] = ("mcp__",)

LOOPBACK_HOSTS: frozenset[str] = frozenset({
    "127.0.0.1",
    "::1",
    "localhost",
    "::ffff:127.0.0.1",
})

ToolClassification = Literal["blocked", "read_only", "mutating", "unknown"]
ApprovalHook = Callable[[str, Mapping[str, Any], str], bool]


def is_tool_blocked(name: str) -> bool:
    """Return True if *name* is unconditionally blocked over the MCP bridge."""
    if not name or name in BLOCKED_EXACT_TOOLS:
        return True
    return any(name.startswith(prefix) for prefix in BLOCKED_PREFIXES)


def is_loopback_host(host: str | None, *, allow_testclient: bool = False) -> bool:
    """Return True only for loopback client hosts (optionally ASGI testclient)."""
    if not host:
        return False
    normalized = host.strip().lower()
    if normalized in LOOPBACK_HOSTS:
        return True
    return allow_testclient and normalized == "testclient"


def classify_tool_access(name: str, tool_meta: Mapping[str, Any] | None) -> ToolClassification:
    """Classify a tool's access level fail-closed.

    - Blocked tools -> "blocked"
    - Tools missing from the live catalog -> "unknown" (gated like mutating)
    - Tools explicitly marked read_only=True without a mutating/destructive tier -> "read_only"
    - Everything else -> "mutating"
    """
    if is_tool_blocked(name):
        return "blocked"
    if tool_meta is None:
        return "unknown"
    tier = str(tool_meta.get("tier") or "").strip().lower()
    if tier in ("destructive", "mutating", "write", "shell"):
        return "mutating"
    if tool_meta.get("read_only") is True:
        return "read_only"
    return "mutating"


@dataclass(frozen=True)
class ApprovalDecision:
    allowed: bool
    classification: ToolClassification
    code: str
    reason: str


@dataclass(frozen=True)
class MCPApprovalPolicy:
    """Approval gate for MCP tools/call.

    Read-only tools are permitted by default. Mutating, destructive, shell,
    write, and unknown tools are denied by default unless explicitly listed in
    approved_mutating_tools or approved by approval_hook.
    """

    allow_read_only: bool = True
    approved_mutating_tools: frozenset[str] = frozenset()
    approval_hook: ApprovalHook | None = None

    def evaluate(
        self,
        name: str,
        arguments: Mapping[str, Any],
        session_id: str,
        tool_meta: Mapping[str, Any] | None,
    ) -> ApprovalDecision:
        classification = classify_tool_access(name, tool_meta)
        if classification == "blocked":
            return ApprovalDecision(
                allowed=False,
                classification="blocked",
                code="tool_blocked",
                reason=f"Tool {name!r} is not callable over the MCP bridge.",
            )
        if classification == "read_only":
            if self.allow_read_only:
                return ApprovalDecision(
                    allowed=True,
                    classification="read_only",
                    code="allowed_read_only",
                    reason="Read-only tool permitted by default.",
                )
            return ApprovalDecision(
                allowed=False,
                classification="read_only",
                code="read_only_disabled",
                reason=f"Read-only tool {name!r} is disabled by MCP server policy.",
            )

        if name in self.approved_mutating_tools:
            return ApprovalDecision(
                allowed=True,
                classification=classification,
                code="allowed_preapproved",
                reason=f"Tool {name!r} is explicitly pre-approved by MCP policy.",
            )
        if self.approval_hook is not None and bool(self.approval_hook(name, arguments, session_id)):
            return ApprovalDecision(
                allowed=True,
                classification=classification,
                code="allowed_by_hook",
                reason=f"Tool {name!r} was approved by the MCP approval hook.",
            )
        kind_label = "unknown" if classification == "unknown" else "mutating/non-read-only"
        return ApprovalDecision(
            allowed=False,
            classification=classification,
            code="approval_required",
            reason=(
                f"Approval required: {kind_label} tool {name!r} is gated over MCP. "
                "Only read-only tools run by default; explicit approval is required."
            ),
        )


@dataclass(frozen=True)
class MCPServerBudget:
    """Per-session and per-minute execution budget for MCP tools/call."""

    max_calls_per_minute: int = 30
    max_calls_per_session: int = 100
    max_argument_bytes: int = 64_000
    max_output_chars: int = 32_000
    call_timeout_seconds: float = 30.0


@dataclass(frozen=True)
class BudgetDecision:
    allowed: bool
    code: str
    reason: str
    remaining_minute: int
    remaining_session: int


class MCPBudgetTracker:
    """Thread-safe sliding-window and per-session call budget tracker."""

    def __init__(
        self,
        budget: MCPServerBudget | None = None,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._budget = budget or MCPServerBudget()
        self._clock = clock or time.monotonic
        self._lock = threading.Lock()
        self._session_totals: dict[str, int] = {}
        self._session_windows: dict[str, deque[float]] = {}

    @property
    def budget(self) -> MCPServerBudget:
        return self._budget

    def check_and_record(self, session_id: str, argument_bytes: int) -> BudgetDecision:
        key = session_id or "mcp"
        now = self._clock()
        with self._lock:
            total = self._session_totals.get(key, 0)
            window = self._session_windows.setdefault(key, deque())
            cutoff = now - 60.0
            while window and window[0] <= cutoff:
                window.popleft()

            rem_min = max(0, self._budget.max_calls_per_minute - len(window))
            rem_sess = max(0, self._budget.max_calls_per_session - total)

            if argument_bytes > self._budget.max_argument_bytes:
                return BudgetDecision(
                    allowed=False,
                    code="payload_too_large",
                    reason=(
                        f"Arguments payload ({argument_bytes} bytes) exceeds MCP limit "
                        f"({self._budget.max_argument_bytes} bytes)."
                    ),
                    remaining_minute=rem_min,
                    remaining_session=rem_sess,
                )
            if total >= self._budget.max_calls_per_session:
                return BudgetDecision(
                    allowed=False,
                    code="session_budget_exceeded",
                    reason=(
                        f"MCP session call budget exceeded ({self._budget.max_calls_per_session} "
                        f"calls max for session {key!r})."
                    ),
                    remaining_minute=rem_min,
                    remaining_session=0,
                )
            if len(window) >= self._budget.max_calls_per_minute:
                return BudgetDecision(
                    allowed=False,
                    code="rate_limit_exceeded",
                    reason=(
                        f"MCP rate limit exceeded ({self._budget.max_calls_per_minute} "
                        f"calls/minute max for session {key!r})."
                    ),
                    remaining_minute=0,
                    remaining_session=rem_sess,
                )

            window.append(now)
            self._session_totals[key] = total + 1
            return BudgetDecision(
                allowed=True,
                code="ok",
                reason="Within MCP execution budget.",
                remaining_minute=max(0, self._budget.max_calls_per_minute - len(window)),
                remaining_session=max(0, self._budget.max_calls_per_session - (total + 1)),
            )


__all__ = [
    "ApprovalDecision",
    "ApprovalHook",
    "BLOCKED_EXACT_TOOLS",
    "BLOCKED_PREFIXES",
    "BudgetDecision",
    "LOOPBACK_HOSTS",
    "MCPApprovalPolicy",
    "MCPBudgetTracker",
    "MCPServerBudget",
    "ToolClassification",
    "classify_tool_access",
    "is_loopback_host",
    "is_tool_blocked",
]
