"""Live Work View wire types (jaeger.work.live.v1)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Mapping

LIVE_WORK_SCHEMA = "jaeger.work.live.v1"
WorkHealth = Literal["up", "degraded", "down", "off", "unknown"]


def map_status_health(status_health: str) -> WorkHealth:
    """Map jaeger-status HealthState onto the Live Work health vocabulary."""
    value = str(status_health or "unknown").strip().lower()
    if value == "healthy":
        return "up"
    if value in ("degraded", "stale"):
        return "degraded"
    if value == "failing":
        return "down"
    if value in ("disabled", "not_installed"):
        return "off"
    return "unknown"


def _plain(value: Any) -> Any:
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, tuple):
        return [_plain(item) for item in value]
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    return value


@dataclass(frozen=True)
class WorkModuleHealth:
    module: str
    health: WorkHealth
    status_health: str
    maturity: str
    open_defects: tuple[str, ...]
    last_evidence_at: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "module": self.module,
            "health": self.health,
            "status_health": self.status_health,
            "maturity": self.maturity,
            "open_defects": list(self.open_defects),
            "last_evidence_at": self.last_evidence_at,
        }


@dataclass(frozen=True)
class WorkHealthSummary:
    enabled: bool
    up: int
    degraded: int
    down: int
    off: int
    unknown: int
    modules: tuple[WorkModuleHealth, ...]
    open_defect_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "up": self.up,
            "degraded": self.degraded,
            "down": self.down,
            "off": self.off,
            "unknown": self.unknown,
            "modules": [item.to_dict() for item in self.modules],
            "open_defect_count": self.open_defect_count,
        }


@dataclass(frozen=True)
class WorkToolCall:
    call_id: str
    tool: str
    file: str
    summary: str
    started_at: float
    progress: str = ""
    fraction: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "tool": self.tool,
            "file": self.file,
            "summary": self.summary,
            "started_at": self.started_at,
            "progress": self.progress,
            "fraction": self.fraction,
        }


@dataclass(frozen=True)
class WorkRun:
    run_id: str
    kind: Literal["turn", "subagent"]
    agent: str
    session_id: str
    generation: int
    status: Literal["running", "waiting_approval", "queued"]
    task: str
    plan_id: str = ""
    step_id: str = ""
    current_tool: WorkToolCall | None = None
    started_at: float = 0.0
    step_title: str = ""
    tool_name: str = ""
    file_path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "kind": self.kind,
            "agent": self.agent,
            "session_id": self.session_id,
            "generation": self.generation,
            "status": self.status,
            "task": self.task,
            "plan_id": self.plan_id,
            "step_id": self.step_id,
            "current_tool": None if self.current_tool is None else self.current_tool.to_dict(),
            "started_at": self.started_at,
            "step_title": self.step_title,
            "tool_name": self.tool_name,
            "file_path": self.file_path,
        }


@dataclass(frozen=True)
class WorkStep:
    step_id: str
    plan_id: str
    project_id: str
    key: str
    title: str
    state: str
    owner: str
    holder: str
    deliverables: tuple[str, ...]
    verification: Literal["unverified", "verified", "failed", "pending"]
    verification_detail: Mapping[str, Any]
    result: str
    active: bool
    updated_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "plan_id": self.plan_id,
            "project_id": self.project_id,
            "key": self.key,
            "title": self.title,
            "state": self.state,
            "owner": self.owner,
            "holder": self.holder,
            "deliverables": list(self.deliverables),
            "verification": self.verification,
            "verification_detail": _plain(self.verification_detail),
            "result": self.result,
            "active": self.active,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class WorkPlan:
    plan_id: str
    project_id: str
    title: str
    state: str
    steps: tuple[WorkStep, ...]
    done: int
    verified: int
    total: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "project_id": self.project_id,
            "title": self.title,
            "state": self.state,
            "steps": [step.to_dict() for step in self.steps],
            "done": self.done,
            "verified": self.verified,
            "total": self.total,
        }


@dataclass(frozen=True)
class WorkReceipt:
    receipt_id: str
    kind: Literal["self_repair_verify", "self_repair_peer", "self_repair_apply", "step_verify", "turn_verification"]
    subject: str
    outcome: Literal["pass", "fail"]
    verifier: str = ""
    checks: tuple[Mapping[str, Any], ...] = ()
    recorded_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "kind": self.kind,
            "subject": self.subject,
            "outcome": self.outcome,
            "verifier": self.verifier,
            "checks": [_plain(item) for item in self.checks],
            "recorded_at": self.recorded_at,
        }


@dataclass(frozen=True)
class LiveWorkSnapshot:
    schema: str
    cursor: int
    generated_at: float
    health: WorkHealthSummary
    runs: tuple[WorkRun, ...]
    plans: tuple[WorkPlan, ...]
    receipts: tuple[WorkReceipt, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "cursor": self.cursor,
            "generated_at": self.generated_at,
            "health": self.health.to_dict(),
            "runs": [run.to_dict() for run in self.runs],
            "plans": [plan.to_dict() for plan in self.plans],
            "receipts": [receipt.to_dict() for receipt in self.receipts],
        }


__all__ = [
    "LIVE_WORK_SCHEMA",
    "LiveWorkSnapshot",
    "WorkHealth",
    "WorkHealthSummary",
    "WorkModuleHealth",
    "WorkPlan",
    "WorkReceipt",
    "WorkRun",
    "WorkStep",
    "WorkToolCall",
    "map_status_health",
]
