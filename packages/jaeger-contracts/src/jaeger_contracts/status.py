"""Zero-dependency module status, evidence, and impact contracts (10-status).

Defines the pure domain models and ``ModuleStatusPort`` protocol used to
compute module maturity, health, change impact, learning gaps, repair
priorities, and tool eligibility from recorded evidence.

By design, ``ModuleStatusPort`` exposes ``record_evidence`` and intentionally
omits any ``set_status`` mutator: agents may contribute evidence, but status
is always derived deterministically from evidence and module metadata.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable


class MaturityLevel(str, Enum):
    """Seven-step module maturity ladder matching ``docs/requirements/master_registry.json``."""

    MISSING = "missing"
    DESIGNED = "designed"
    IMPLEMENTED = "implemented"
    UNIT_TESTED = "unit_tested"
    INTEGRATION_TESTED = "integration_tested"
    LIVE_VERIFIED = "live_verified"
    SUSTAINED_PROVEN = "sustained_proven"

    @property
    def score(self) -> int:
        return MATURITY_SCORES[self]

    @property
    def rank(self) -> int:
        return MATURITY_ORDER.index(self)

    def at_least(self, other: MaturityLevel) -> bool:
        return self.score >= other.score


MATURITY_ORDER: tuple[MaturityLevel, ...] = (
    MaturityLevel.MISSING,
    MaturityLevel.DESIGNED,
    MaturityLevel.IMPLEMENTED,
    MaturityLevel.UNIT_TESTED,
    MaturityLevel.INTEGRATION_TESTED,
    MaturityLevel.LIVE_VERIFIED,
    MaturityLevel.SUSTAINED_PROVEN,
)

MATURITY_SCORES: dict[MaturityLevel, int] = {
    MaturityLevel.MISSING: 0,
    MaturityLevel.DESIGNED: 15,
    MaturityLevel.IMPLEMENTED: 40,
    MaturityLevel.UNIT_TESTED: 55,
    MaturityLevel.INTEGRATION_TESTED: 70,
    MaturityLevel.LIVE_VERIFIED: 85,
    MaturityLevel.SUSTAINED_PROVEN: 100,
}


class HealthState(str, Enum):
    """Runtime and verification health classification for a Jaeger module."""

    HEALTHY = "healthy"
    DEGRADED = "degraded"
    FAILING = "failing"
    DISABLED = "disabled"
    NOT_INSTALLED = "not_installed"
    UNKNOWN = "unknown"
    STALE = "stale"


class EvidenceOutcome(str, Enum):
    """Normalized outcome of an evidence record."""

    PASS = "pass"
    FAIL = "fail"
    PARTIAL = "partial"
    ERROR = "error"
    SKIPPED = "skipped"


class EvidenceKind(str, Enum):
    """Canonical sources of module verification and runtime evidence."""

    ASSIGNMENT_RESULT = "assignment_result"
    TASK_BOARD_RESULT = "task_board_result"
    TURN_VERIFICATION_RECEIPT = "turn_verification_receipt"
    SELF_REPAIR_EVENT = "self_repair_event"
    READINESS_RECEIPT = "readiness_receipt"
    PACKAGE_TEST_RESULT = "package_test_result"
    REGISTRY_RECEIPT = "registry_receipt"


@dataclass(frozen=True)
class ModuleNode:
    """Static and hashed topology descriptor for a Jaeger package/module."""

    name: str
    folder: str
    category: str = ""
    python_package: str = ""
    dependencies: tuple[str, ...] = ()
    dependents: tuple[str, ...] = ()
    owned_state: tuple[str, ...] = ()
    content_hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "folder": self.folder,
            "category": self.category,
            "python_package": self.python_package,
            "dependencies": list(self.dependencies),
            "dependents": list(self.dependents),
            "owned_state": list(self.owned_state),
            "content_hash": self.content_hash,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ModuleNode:
        return cls(
            name=str(raw["name"]),
            folder=str(raw["folder"]),
            category=str(raw.get("category") or ""),
            python_package=str(raw.get("python_package") or ""),
            dependencies=tuple(str(item) for item in (raw.get("dependencies") or ())),
            dependents=tuple(str(item) for item in (raw.get("dependents") or ())),
            owned_state=tuple(str(item) for item in (raw.get("owned_state") or ())),
            content_hash=str(raw.get("content_hash") or ""),
        )


class EvidenceConflictError(ValueError):
    """Raised when an evidence_id is replayed with a conflicting payload."""


def _freeze_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({str(k): _freeze_value(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_value(v) for v in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(_freeze_value(v) for v in value)
    return value


def _unfreeze_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _unfreeze_value(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [_unfreeze_value(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_unfreeze_value(v) for v in value), key=str)
    return value


def canonical_evidence_details_json(details: Mapping[str, Any] | None) -> str:
    """Serialize evidence details deterministically for content hashing and comparison."""
    return json.dumps(
        _unfreeze_value(details or {}),
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def compute_evidence_id(
    *,
    module: str,
    kind: EvidenceKind | str,
    source: str,
    outcome: EvidenceOutcome | str,
    commit_sha: str,
    package_hash: str,
    timestamp: float,
    producer: str,
    receipt_ref: str = "",
    details: Mapping[str, Any] | None = None,
) -> str:
    """Compute the canonical SHA-256 content digest for an Evidence payload."""
    kind_val = kind.value if isinstance(kind, EvidenceKind) else str(kind)
    outcome_val = outcome.value if isinstance(outcome, EvidenceOutcome) else str(outcome)
    details_json = canonical_evidence_details_json(details)
    payload = json.dumps(
        [
            str(module),
            kind_val,
            str(source),
            outcome_val,
            str(commit_sha),
            str(package_hash),
            float(timestamp),
            str(producer),
            str(receipt_ref or ""),
            details_json,
        ],
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Evidence:
    """Immutable evidence record contributed by verification or runtime producers."""

    evidence_id: str
    module: str
    kind: EvidenceKind
    source: str
    outcome: EvidenceOutcome
    commit_sha: str
    package_hash: str
    timestamp: float
    producer: str
    receipt_ref: str = ""
    details: Mapping[str, Any] = field(default_factory=dict)
    idempotency_key: str = ""

    def __post_init__(self) -> None:
        frozen_details = _freeze_value(dict(self.details or {}))
        object.__setattr__(self, "details", frozen_details)
        digest = compute_evidence_id(
            module=self.module,
            kind=self.kind,
            source=self.source,
            outcome=self.outcome,
            commit_sha=self.commit_sha,
            package_hash=self.package_hash,
            timestamp=float(self.timestamp),
            producer=self.producer,
            receipt_ref=self.receipt_ref,
            details=frozen_details,
        )
        if not self.evidence_id or not self.evidence_id.strip():
            object.__setattr__(self, "evidence_id", digest)
        if not self.idempotency_key or not self.idempotency_key.strip():
            object.__setattr__(self, "idempotency_key", digest)

    def content_digest(self) -> str:
        """Return the canonical SHA-256 content digest for this evidence record."""
        return compute_evidence_id(
            module=self.module,
            kind=self.kind,
            source=self.source,
            outcome=self.outcome,
            commit_sha=self.commit_sha,
            package_hash=self.package_hash,
            timestamp=float(self.timestamp),
            producer=self.producer,
            receipt_ref=self.receipt_ref,
            details=self.details,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "module": self.module,
            "kind": self.kind.value,
            "source": self.source,
            "outcome": self.outcome.value,
            "commit_sha": self.commit_sha,
            "package_hash": self.package_hash,
            "timestamp": self.timestamp,
            "producer": self.producer,
            "receipt_ref": self.receipt_ref,
            "details": _unfreeze_value(self.details),
            "idempotency_key": self.idempotency_key,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> Evidence:
        return cls(
            evidence_id=str(raw["evidence_id"]),
            module=str(raw["module"]),
            kind=EvidenceKind(str(raw["kind"])),
            source=str(raw["source"]),
            outcome=EvidenceOutcome(str(raw["outcome"])),
            commit_sha=str(raw["commit_sha"]),
            package_hash=str(raw["package_hash"]),
            timestamp=float(raw["timestamp"]),
            producer=str(raw["producer"]),
            receipt_ref=str(raw.get("receipt_ref") or ""),
            details=dict(raw.get("details") or {}),
            idempotency_key=str(raw.get("idempotency_key") or ""),
        )


@dataclass(frozen=True)
class ModuleStatus:
    """Computed maturity and health snapshot for a single module."""

    module: str
    maturity: MaturityLevel
    health: HealthState
    package_hash: str = ""
    evidence_ids: tuple[str, ...] = ()
    reasons: tuple[str, ...] = ()
    degraded_by: tuple[str, ...] = ()
    last_evidence_at: float | None = None
    computed_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "module": self.module,
            "maturity": self.maturity.value,
            "health": self.health.value,
            "package_hash": self.package_hash,
            "evidence_ids": list(self.evidence_ids),
            "reasons": list(self.reasons),
            "degraded_by": list(self.degraded_by),
            "last_evidence_at": self.last_evidence_at,
            "computed_at": self.computed_at,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ModuleStatus:
        last_ev = raw.get("last_evidence_at")
        return cls(
            module=str(raw["module"]),
            maturity=MaturityLevel(str(raw["maturity"])),
            health=HealthState(str(raw["health"])),
            package_hash=str(raw.get("package_hash") or ""),
            evidence_ids=tuple(str(item) for item in (raw.get("evidence_ids") or ())),
            reasons=tuple(str(item) for item in (raw.get("reasons") or ())),
            degraded_by=tuple(str(item) for item in (raw.get("degraded_by") or ())),
            last_evidence_at=float(last_ev) if last_ev is not None else None,
            computed_at=float(raw.get("computed_at") or 0.0),
        )


@dataclass(frozen=True)
class ImpactReport:
    """Change-impact assessment for a set of repository paths."""

    paths: tuple[str, ...]
    affected_modules: tuple[str, ...]
    transitive_dependents: tuple[str, ...]
    module_statuses: tuple[ModuleStatus, ...]
    evidence_ids: tuple[str, ...]
    requires_owner_approval: bool = False
    approval_reasons: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "paths": list(self.paths),
            "affected_modules": list(self.affected_modules),
            "transitive_dependents": list(self.transitive_dependents),
            "module_statuses": [status.to_dict() for status in self.module_statuses],
            "evidence_ids": list(self.evidence_ids),
            "requires_owner_approval": self.requires_owner_approval,
            "approval_reasons": list(self.approval_reasons),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ImpactReport:
        return cls(
            paths=tuple(str(item) for item in (raw.get("paths") or ())),
            affected_modules=tuple(str(item) for item in (raw.get("affected_modules") or ())),
            transitive_dependents=tuple(str(item) for item in (raw.get("transitive_dependents") or ())),
            module_statuses=tuple(
                ModuleStatus.from_dict(item) for item in (raw.get("module_statuses") or ())
            ),
            evidence_ids=tuple(str(item) for item in (raw.get("evidence_ids") or ())),
            requires_owner_approval=bool(raw.get("requires_owner_approval", False)),
            approval_reasons=tuple(str(item) for item in (raw.get("approval_reasons") or ())),
        )


@dataclass(frozen=True)
class LearningGap:
    """Proposal-only verification or capability gap surfaced from module status."""

    gap_id: str
    module: str
    kind: str
    summary: str
    severity: str
    evidence_ids: tuple[str, ...]
    proposal_only: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "gap_id": self.gap_id,
            "module": self.module,
            "kind": self.kind,
            "summary": self.summary,
            "severity": self.severity,
            "evidence_ids": list(self.evidence_ids),
            "proposal_only": self.proposal_only,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> LearningGap:
        return cls(
            gap_id=str(raw["gap_id"]),
            module=str(raw["module"]),
            kind=str(raw["kind"]),
            summary=str(raw["summary"]),
            severity=str(raw["severity"]),
            evidence_ids=tuple(str(item) for item in (raw.get("evidence_ids") or ())),
            proposal_only=bool(raw.get("proposal_only", True)),
        )


@dataclass(frozen=True)
class RepairPriority:
    """Ranked remediation candidate derived from health and dependent blast radius."""

    module: str
    health: HealthState
    score: float
    dependent_count: int
    reason: str
    recommended_action: str
    evidence_ids: tuple[str, ...]
    requires_owner_approval: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "module": self.module,
            "health": self.health.value,
            "score": self.score,
            "dependent_count": self.dependent_count,
            "reason": self.reason,
            "recommended_action": self.recommended_action,
            "evidence_ids": list(self.evidence_ids),
            "requires_owner_approval": self.requires_owner_approval,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> RepairPriority:
        return cls(
            module=str(raw["module"]),
            health=HealthState(str(raw["health"])),
            score=float(raw["score"]),
            dependent_count=int(raw["dependent_count"]),
            reason=str(raw["reason"]),
            recommended_action=str(raw["recommended_action"]),
            evidence_ids=tuple(str(item) for item in (raw.get("evidence_ids") or ())),
            requires_owner_approval=bool(raw.get("requires_owner_approval", False)),
        )


@dataclass(frozen=True)
class ToolEligibility:
    """Eligibility decision for invoking a tool backed by a tracked module."""

    tool_name: str
    module: str
    eligible: bool
    health: HealthState
    reason: str = ""
    evidence_ids: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "tool_name": self.tool_name,
            "module": self.module,
            "eligible": self.eligible,
            "health": self.health.value,
            "reason": self.reason,
            "evidence_ids": list(self.evidence_ids),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ToolEligibility:
        return cls(
            tool_name=str(raw["tool_name"]),
            module=str(raw["module"]),
            eligible=bool(raw["eligible"]),
            health=HealthState(str(raw["health"])),
            reason=str(raw.get("reason") or ""),
            evidence_ids=tuple(str(item) for item in (raw.get("evidence_ids") or ())),
        )


@runtime_checkable
class ModuleStatusPort(Protocol):
    """10-status: evidence-backed module maturity, health, impact, and eligibility contract.

    Intentionally exposes ``record_evidence`` without any ``set_status`` mutator
    so agents can contribute verifiable evidence but cannot directly overwrite
    computed module status.
    """

    @property
    def name(self) -> str: ...
    def get_node(self, module: str) -> ModuleNode | None: ...
    def list_nodes(self) -> tuple[ModuleNode, ...]: ...
    def record_evidence(self, evidence: Evidence) -> bool: ...
    def status_answer(self, module: str | None = None) -> tuple[ModuleStatus, ...]: ...
    def plan_impact(self, paths: Sequence[str]) -> ImpactReport: ...
    def learning_gaps(self) -> tuple[LearningGap, ...]: ...
    def repair_priorities(self) -> tuple[RepairPriority, ...]: ...
    def tool_eligibility(self, tool_name: str, *, module: str | None = None) -> ToolEligibility: ...


__all__ = [
    "MATURITY_ORDER",
    "MATURITY_SCORES",
    "Evidence",
    "EvidenceConflictError",
    "EvidenceKind",
    "EvidenceOutcome",
    "HealthState",
    "ImpactReport",
    "LearningGap",
    "MaturityLevel",
    "ModuleNode",
    "ModuleStatus",
    "ModuleStatusPort",
    "RepairPriority",
    "ToolEligibility",
    "canonical_evidence_details_json",
    "compute_evidence_id",
]
