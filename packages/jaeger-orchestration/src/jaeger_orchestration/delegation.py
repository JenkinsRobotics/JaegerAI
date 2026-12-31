"""Hermes-style sub-agent delegation contracts: isolated context, bounded budgets, structured results.

Provides:
- ToolBudget: clamped step, tool-call, wall-time, and optional token ceilings.
- DelegationContext: isolated sub-agent handoff boundary (no inherited mutable chat history).
- DelegationRequest: typed bundle of context + budget for SubagentOrchestrator.delegate().
- DelegationResult: normalized, bounded structured result handed back to the parent agent.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from typing import Any, Literal, Mapping, Sequence

from .plan_artifacts import MAX_EXCERPT_LEN, MAX_SUMMARY_LEN, sanitize_artifact_text

WorkspaceMode = Literal["inherit", "read_only", "worktree"]
DelegationStatus = Literal["completed", "failed", "cancelled", "budget_exhausted"]

MAX_STEPS_CEILING = 100
MAX_TOOL_CALLS_CEILING = 200
MAX_WALL_SECONDS_CEILING = 3600.0
MIN_WALL_SECONDS = 5.0
MAX_FINDINGS = 12
MAX_ARTIFACTS_TOUCHED = 30
WORKER_PRESET_ROLES: frozenset[str] = frozenset({
    "research", "planning", "writing", "creative", "technical", "review", "worker", "coder", "ops", "qa",
})


@dataclass(frozen=True)
class ToolBudget:
    """Bounded execution budget enforced on delegated sub-agents."""

    max_steps: int = 24
    max_tool_calls: int = 48
    max_wall_seconds: float = 300.0
    max_tokens: int | None = None

    def bounded(self, *, is_read_only: bool = False) -> ToolBudget:
        """Return a clamped ToolBudget, tightening tool calls for read-only workers."""
        steps = max(1, min(int(self.max_steps), MAX_STEPS_CEILING))
        tool_cap = 48 if is_read_only else MAX_TOOL_CALLS_CEILING
        tools = max(1, min(int(self.max_tool_calls), tool_cap))
        wall = max(MIN_WALL_SECONDS, min(float(self.max_wall_seconds), MAX_WALL_SECONDS_CEILING))
        tokens = None if self.max_tokens is None else max(256, int(self.max_tokens))
        return ToolBudget(
            max_steps=steps,
            max_tool_calls=tools,
            max_wall_seconds=wall,
            max_tokens=tokens,
        )

    def to_run_kwargs(self, run_sig: inspect.Signature) -> dict[str, Any]:
        """Map budget fields onto loop.run_turn keyword arguments accepted by run_sig."""
        kwargs: dict[str, Any] = {}
        if "max_steps" in run_sig.parameters:
            kwargs["max_steps"] = self.max_steps
        if "max_tool_calls" in run_sig.parameters:
            kwargs["max_tool_calls"] = self.max_tool_calls
        if "max_wall_seconds" in run_sig.parameters:
            kwargs["max_wall_seconds"] = self.max_wall_seconds
        if "max_tokens" in run_sig.parameters and self.max_tokens is not None:
            kwargs["max_tokens"] = self.max_tokens
        return kwargs

    def to_dict(self) -> dict[str, Any]:
        return {
            "max_steps": self.max_steps,
            "max_tool_calls": self.max_tool_calls,
            "max_wall_seconds": self.max_wall_seconds,
            "max_tokens": self.max_tokens,
        }


@dataclass(frozen=True)
class DelegationContext:
    """Isolated context boundary handed to a delegated sub-agent."""

    task: str
    role: str
    parent_id: str = "coordinator"
    goal_id: str = ""
    plan_id: str = ""
    step_id: str = ""
    depth: int = 1
    isolated_memory: bool = True
    context_summary: str = ""
    allowed_tools: tuple[str, ...] = ()
    denied_tools: tuple[str, ...] = ()
    workspace_mode: WorkspaceMode = "inherit"
    parent_agent_id: str = ""
    parent_assignment_id: str = ""
    role_preset: str = ""
    deliverables: tuple[str, ...] = ()
    output_schema: dict[str, Any] | None = None
    batch_id: str = ""

    def build_isolated_prompt(self) -> str:
        """Build a clean child prompt containing only explicit handoff context and the task."""
        clean_task = str(self.task or "").strip()
        clean_summary = sanitize_artifact_text(self.context_summary, max_len=MAX_EXCERPT_LEN)
        if not clean_summary:
            return clean_task
        return f"[Isolated Handoff Context]\n{clean_summary}\n\n[Task]\n{clean_task}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "parent_id": self.parent_id,
            "goal_id": self.goal_id,
            "plan_id": self.plan_id,
            "step_id": self.step_id,
            "depth": self.depth,
            "isolated_memory": self.isolated_memory,
            "context_summary": sanitize_artifact_text(self.context_summary, max_len=MAX_EXCERPT_LEN),
            "allowed_tools": list(self.allowed_tools),
            "denied_tools": list(self.denied_tools),
            "workspace_mode": self.workspace_mode,
            "parent_agent_id": self.parent_agent_id or self.parent_id,
            "parent_assignment_id": self.parent_assignment_id,
            "role_preset": self.role_preset or self.role,
            "deliverables": list(self.deliverables),
            "output_schema": dict(self.output_schema) if self.output_schema is not None else None,
            "batch_id": self.batch_id,
        }


@dataclass(frozen=True)
class DelegationRequest:
    """Typed delegation request pairing isolated context with a bounded tool budget."""

    context: DelegationContext
    budget: ToolBudget = field(default_factory=ToolBudget)
    title: str = ""
    is_autonomous: bool = False
    user_request: str | None = None


def _string_tuple(raw: Any, *, max_items: int, max_len: int = MAX_SUMMARY_LEN) -> tuple[str, ...]:
    if not isinstance(raw, (list, tuple)):
        return ()
    out: list[str] = []
    for item in raw:
        text = sanitize_artifact_text(item, max_len=max_len)
        if text:
            out.append(text)
        if len(out) >= max_items:
            break
    return tuple(out)


@dataclass(frozen=True)
class DelegationResult:
    """Structured, bounded result returned from a delegated sub-agent to its parent."""

    agent_id: str
    role: str
    parent_id: str
    plan_id: str
    step_id: str
    goal_id: str
    status: DelegationStatus
    verdict: str
    summary: str
    findings: tuple[str, ...] = ()
    artifacts_touched: tuple[str, ...] = ()
    verification: Mapping[str, Any] = field(default_factory=dict)
    budget_used: Mapping[str, Any] = field(default_factory=dict)
    error: str = ""
    evidence_verified: bool = False
    verification_status: str = "unverified"
    verified_check: Mapping[str, Any] = field(default_factory=dict)
    tool_summary: Mapping[str, int] = field(default_factory=dict)

    @classmethod
    def from_raw_result(
        cls,
        raw: Mapping[str, Any],
        *,
        agent_id: str,
        context: DelegationContext,
        budget: ToolBudget,
        elapsed_s: float,
        trusted_check: tuple[dict[str, Any], dict[str, Any]] | None = None,
    ) -> DelegationResult:
        """Normalize a raw loop result into a structured DelegationResult."""
        verdict = str(raw.get("verdict") or "").strip().lower()
        steps_used = int(raw.get("steps") or 0)
        tool_calls_raw = raw.get("tool_calls")
        if isinstance(tool_calls_raw, Sequence) and not isinstance(tool_calls_raw, (str, bytes)):
            tool_calls_used = len(tool_calls_raw)
        else:
            tool_calls_used = int(raw.get("tool_calls_count") or 0)

        over_budget = (
            verdict == "budget_exhausted"
            or steps_used > budget.max_steps
            or tool_calls_used > budget.max_tool_calls
            or elapsed_s > budget.max_wall_seconds
        )
        raw_status = str(raw.get("status") or "").strip().lower()
        if raw_status == "cancelled" or verdict == "cancelled":
            status: DelegationStatus = "cancelled"
        elif over_budget:
            status = "budget_exhausted"
            if not verdict:
                verdict = "budget_exhausted"
        elif raw_status == "failed" or raw.get("ok") is False or verdict in {
            "incomplete", "error", "failed", "loop_halted", "interrupted",
        }:
            status = "failed"
        else:
            status = "completed"

        findings = _string_tuple(raw.get("findings"), max_items=MAX_FINDINGS)
        artifacts = _string_tuple(
            raw.get("artifacts_touched") or raw.get("files_changed") or raw.get("artifacts"),
            max_items=MAX_ARTIFACTS_TOUCHED,
            max_len=160,
        )
        ver_map = dict(raw["verification"]) if isinstance(raw.get("verification"), Mapping) else {}
        receipt = raw.get("verification_receipt") if isinstance(raw.get("verification_receipt"), Mapping) else {}
        ok_calls = 0
        failed_calls = 0
        if isinstance(tool_calls_raw, Sequence) and not isinstance(tool_calls_raw, (str, bytes)):
            for tc in tool_calls_raw:
                if isinstance(tc, Mapping):
                    if tc.get("ok") is False or tc.get("error"):
                        failed_calls += 1
                    else:
                        ok_calls += 1
        ver_status_raw = str(ver_map.get("status") or "").strip().lower()
        ver_runs = ver_map.get("runs") if isinstance(ver_map.get("runs"), Sequence) else ()
        ver_issues = ver_map.get("issues") if isinstance(ver_map.get("issues"), Sequence) else ()
        # A completed turn, a status string or an unrelated green command is not a check.
        commands = receipt.get("commands_run")
        last = ver_runs[-1] if ver_runs else None
        evidence_verified = (
            status == "completed" and ok_calls > 0 and not ver_issues
            and ver_status_raw in ("", "verified") and not receipt.get("unverified_edits")
            and isinstance(last, Mapping) and type(last.get("exit_code")) is int
            and last["exit_code"] == 0 and isinstance(last.get("command"), str)
            and bool(last["command"].strip()) and isinstance(commands, list)
            and trusted_check is not None and trusted_check[0].get("assignment_id") == agent_id
            and last == trusted_check[1]
            and any(
                isinstance(row, Mapping) and row == trusted_check[0]
                and type(receipt.get("edit_epoch")) is int and receipt["edit_epoch"] >= 0
                and type(row.get("edit_epoch")) is int and row["edit_epoch"] == receipt["edit_epoch"]
                and row.get("command") == last.get("actual_command", last["command"])
                and bool(row.get("command"))
                and row.get("ok") is True and type(row.get("exit_code")) is int
                and row["exit_code"] == 0 and row.get("kind") in ("test", "typecheck", "health")
                and receipt.get({"test": "unit_tests_passed", "typecheck": "typecheck_passed",
                                 "health": "health_checks_passed"}[row["kind"]]) is True
                for row in commands
            )
        )
        if status != "completed":
            verification_status = "failed" if status in ("failed", "budget_exhausted") else "cancelled"
        elif evidence_verified:
            verification_status = "verified"
        elif ok_calls == 0:
            verification_status = "unverified_narrative"
        else:
            verification_status = "unverified_tools_only"
        tool_summary = {
            "total": tool_calls_used,
            "ok": ok_calls,
            "failed": failed_calls,
        }
        summary = sanitize_artifact_text(raw.get("summary") or raw.get("content") or "", max_len=MAX_EXCERPT_LEN)
        error = sanitize_artifact_text(raw.get("error") or "", max_len=MAX_SUMMARY_LEN)

        return cls(
            agent_id=agent_id,
            role=context.role,
            parent_id=context.parent_id,
            plan_id=context.plan_id,
            step_id=context.step_id,
            goal_id=context.goal_id,
            status=status,
            verdict=verdict or status,
            summary=summary,
            findings=findings,
            artifacts_touched=artifacts,
            verification=ver_map,
            budget_used={
                "steps": steps_used,
                "max_steps": budget.max_steps,
                "tool_calls": tool_calls_used,
                "max_tool_calls": budget.max_tool_calls,
                "elapsed_s": round(max(0.0, float(elapsed_s)), 3),
                "max_wall_seconds": budget.max_wall_seconds,
            },
            error=error,
            evidence_verified=evidence_verified,
            verification_status=verification_status,
            verified_check=dict(trusted_check[0]) if evidence_verified and trusted_check else {},
            tool_summary=tool_summary,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "role": self.role,
            "parent_id": self.parent_id,
            "plan_id": self.plan_id,
            "step_id": self.step_id,
            "goal_id": self.goal_id,
            "status": self.status,
            "verdict": self.verdict,
            "summary": self.summary,
            "findings": list(self.findings),
            "artifacts_touched": list(self.artifacts_touched),
            "verification": dict(self.verification),
            "budget_used": dict(self.budget_used),
            "error": self.error,
            "evidence_verified": self.evidence_verified,
            "verification_status": self.verification_status,
            "verified_check": dict(self.verified_check),
            "tool_summary": dict(self.tool_summary),
        }


__all__ = [
    "DelegationContext",
    "DelegationRequest",
    "DelegationResult",
    "DelegationStatus",
    "ToolBudget",
    "WorkspaceMode",
]


class PeerVerificationError(ValueError):
    """Raised when peer verification fails independence or captured-output requirements."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def normalize_preset_role(role: str) -> str:
    """Normalize a worker preset role; defaults to 'worker' if blank."""
    clean = str(role or "").strip().lower()
    return clean if clean else "worker"


def verify_peer_receipt(
    *,
    author_id: str,
    verifier_id: str,
    captured_output: str,
    command: str = "",
    exit_code: int | None = None,
    assignment_id: str = "",
) -> dict[str, Any]:
    """Validate an independent peer verification receipt with real captured output."""
    author = str(author_id or "").strip().lower()
    verifier = str(verifier_id or "").strip().lower()
    if not author or not verifier:
        raise PeerVerificationError("missing_actor", "Both author_id and verifier_id are required.")
    if author == verifier:
        raise PeerVerificationError(
            "self_verification_forbidden",
            f"Author {author!r} cannot verify their own work; assign a different peer verifier.",
        )
    output = str(captured_output or "").strip()
    if not output:
        raise PeerVerificationError(
            "missing_captured_output",
            "Peer verification receipt requires real captured command output.",
        )
    if exit_code is not None and int(exit_code) != 0:
        raise PeerVerificationError(
            "nonzero_exit_code",
            f"Verification command exited with non-zero status {exit_code}.",
        )
    return {
        "event": "work.receipt.recorded",
        "assignment_id": str(assignment_id or ""),
        "author_id": author,
        "verifier_id": verifier,
        "command": str(command or "").strip(),
        "exit_code": 0 if exit_code is None else int(exit_code),
        "captured_output": sanitize_artifact_text(output, max_len=MAX_EXCERPT_LEN),
        "verification_status": "passed",
        "evidence_verified": True,
    }
