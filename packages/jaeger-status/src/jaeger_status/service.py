"""Evidence-backed module status query engine (ModuleStatusService).

Implements ``ModuleStatusPort`` over ``ModuleGraph`` and ``EvidenceLedger``.
Strictly stdlib + ``jaeger-contracts`` only.

Safety invariants:
- No ``set_status`` mutator exists: agents may record evidence, never set status.
- ``repair_priorities()`` is strictly advisory (never mutates code or runtime).
- Changes touching ``jaeger-loop``, ``jaeger-authority``, or ``jaeger-status``
  (or approval/policy surfaces) always require explicit owner approval.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

from jaeger_contracts import (
    Evidence,
    HealthState,
    ImpactReport,
    LearningGap,
    MaturityLevel,
    ModuleNode,
    ModuleStatus,
    RepairPriority,
    ToolEligibility,
)

from .evaluator import compute_all_statuses
from .graph import ModuleGraph
from .ledger import EvidenceLedger

OWNER_APPROVAL_MODULES: frozenset[str] = frozenset(
    {
        "jaeger-loop",
        "jaeger-authority",
        "jaeger-status",
    }
)

DEFAULT_TOOL_MODULE_PREFIXES: tuple[tuple[str, str], ...] = (
    ("mail_steward_", "jaeger-macos"),
    ("module_status", "jaeger-status"),
    ("checkpoint_", "jaeger-checkpoints"),
    ("minecraft_", "jaeger-embodiment-minecraft"),
    ("worldview_", "jaeger-worldview"),
    ("subagent_", "jaeger-orchestration"),
    ("business_", "jaeger-business"),
    ("shopping_", "jaeger-shopping"),
    ("realtime_", "jaeger-realtime"),
    ("finance_", "jaeger-finance"),
    ("youtube_", "jaeger-youtube"),
    ("browser_", "jaeger-browser"),
    ("channel_", "jaeger-channels"),
    ("routine_", "jaeger-orchestration"),
    ("travel_", "jaeger-travel"),
    ("vision_", "jaeger-vision"),
    ("avatar_", "jaeger-avatar"),
    ("memory_", "jaeger-memory"),
    ("droid_", "jaeger-droid"),
    ("apple_", "jaeger-macos"),
    ("skill_", "jaeger-skills"),
    ("board_", "jaeger-orchestration"),
    ("jp01_", "jaeger-hardware"),
    ("wake_", "jaeger-wake"),
    ("mcp_", "jaeger-mcp"),
    ("lsp_", "jaeger-lsp"),
)

_GAP_SEVERITY_ORDER: dict[str, int] = {
    "high": 0,
    "medium": 1,
    "low": 2,
}

_REPAIR_BASE_SEVERITY: dict[HealthState, float] = {
    HealthState.FAILING: 100.0,
    HealthState.DEGRADED: 60.0,
    HealthState.STALE: 30.0,
}

_CORE_CATEGORIES: frozenset[str] = frozenset({"core_agent", "core_plumbing"})

_CATEGORY_REPAIR_WEIGHT: dict[str, float] = {
    "core_agent": 1.5,
    "core_plumbing": 1.5,
    "integration": 1.2,
    "optional_addon": 1.0,
}

_CATEGORY_GAP_ORDER: dict[str, int] = {
    "core_agent": 0,
    "core_plumbing": 1,
    "integration": 2,
    "optional_addon": 3,
}

_INELIGIBLE_HEALTH_STATES: frozenset[HealthState] = frozenset(
    {
        HealthState.FAILING,
        HealthState.DISABLED,
        HealthState.NOT_INSTALLED,
    }
)

_UNKNOWN_GAP_CATEGORIES: frozenset[str] = frozenset(
    {
        "",
        "core_agent",
        "core_plumbing",
        "integration",
    }
)

_PROTECTED_PATH_TOKENS: tuple[tuple[str, str], ...] = (
    ("jaeger-loop", "jaeger-loop"),
    ("jaeger_loop", "jaeger-loop"),
    ("jaeger-authority", "jaeger-authority"),
    ("jaeger_authority", "jaeger-authority"),
    ("jaeger-status", "jaeger-status"),
    ("jaeger_status", "jaeger-status"),
)

_APPROVAL_POLICY_KEYWORDS: tuple[str, ...] = (
    "approval_mode",
    "policy",
)


def _make_gap_id(module: str, kind: str) -> str:
    digest = hashlib.sha256(f"{module}:{kind}".encode("utf-8")).hexdigest()[:12]
    return f"gap_{digest}"


def learning_gaps_to_failure_records(gaps: Sequence[LearningGap]) -> list[dict[str, Any]]:
    """Convert ``LearningGap`` items into ``FailureRecord.from_mapping``-compatible dicts."""
    records: list[dict[str, Any]] = []
    for gap in gaps:
        if gap.kind in ("failing_module", "degraded_module"):
            failure_kind = "unknown_tool_outcome"
        else:
            failure_kind = "unfulfilled_intent"

        records.append(
            {
                "kind": failure_kind,
                "tool_name": gap.module,
                "domain": gap.module,
                "intent": gap.summary,
                "error": f"{gap.kind}: {gap.summary}",
                "record_id": gap.gap_id,
                "metadata": {
                    "proposal_only": True,
                    "evidence_ids": list(gap.evidence_ids),
                    "gap_id": gap.gap_id,
                    "gap_kind": gap.kind,
                    "severity": gap.severity,
                    "module": gap.module,
                },
            }
        )
    return records


class ModuleStatusService:
    """Query engine implementing ``ModuleStatusPort`` over a ``ModuleGraph`` and ``EvidenceLedger``.

    Intentionally omits any ``set_status`` mutator: callers may append verifiable
    evidence via ``record_evidence``, and all status views are computed fresh.
    """

    def __init__(
        self,
        *,
        graph: ModuleGraph | None = None,
        ledger: EvidenceLedger | None = None,
        repo_root: Path | None = None,
        db_path: Path | str | None = None,
        disabled_modules_provider: Callable[[], Collection[str]] | None = None,
        not_installed_modules_provider: Callable[[], Collection[str]] | None = None,
        tool_module_map: Mapping[str, str] | None = None,
        tool_module_map_provider: Callable[[], Mapping[str, str]] | None = None,
    ) -> None:
        self._graph: ModuleGraph = (
            graph if graph is not None else ModuleGraph.from_repo(repo_root)
        )
        self._owns_ledger: bool = ledger is None
        self._ledger: EvidenceLedger = (
            ledger if ledger is not None else EvidenceLedger(db_path=db_path)
        )
        self._disabled_modules_provider = disabled_modules_provider
        self._not_installed_modules_provider = not_installed_modules_provider
        self._tool_module_map_provider = tool_module_map_provider
        self._tool_module_map: dict[str, str] = {
            "browser_gotchas": "jaeger-tools",
            "browser_verify_local": "jaeger-tools",
            **{
                str(k).strip().lower(): str(v).strip()
                for k, v in (tool_module_map or {}).items()
                if str(k).strip() and str(v).strip()
            },
        }

    @property
    def name(self) -> str:
        return "jaeger-status"

    @property
    def graph(self) -> ModuleGraph:
        return self._graph

    @property
    def ledger(self) -> EvidenceLedger:
        return self._ledger

    def close(self) -> None:
        if self._owns_ledger:
            self._ledger.close()

    def __enter__(self) -> ModuleStatusService:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _disabled_modules(self) -> frozenset[str]:
        if self._disabled_modules_provider is None:
            return frozenset()
        return frozenset(self._disabled_modules_provider())

    def _not_installed_modules(self) -> frozenset[str]:
        if self._not_installed_modules_provider is None:
            return frozenset()
        return frozenset(self._not_installed_modules_provider())

    def _compute_all(self, *, now: float | None = None) -> dict[str, ModuleStatus]:
        return compute_all_statuses(
            graph=self._graph,
            ledger=self._ledger,
            disabled_modules=self._disabled_modules(),
            not_installed_modules=self._not_installed_modules(),
            now=now,
        )

    def get_node(self, module: str) -> ModuleNode | None:
        return self._graph.get_node(module)

    def list_nodes(self) -> tuple[ModuleNode, ...]:
        return self._graph.list_nodes()

    def record_evidence(self, evidence: Evidence) -> bool:
        return self._ledger.append(evidence)

    def status_answer(self, module: str | None = None) -> tuple[ModuleStatus, ...]:
        computed_at = time.time()
        statuses = self._compute_all(now=computed_at)
        if module is not None:
            if module in statuses:
                return (statuses[module],)
            records = self._ledger.list_for_module(module)
            evidence_ids = tuple(dict.fromkeys(ev.evidence_id for ev in records))
            last_evidence_at = records[0].timestamp if records else None
            return (
                ModuleStatus(
                    module=module,
                    maturity=MaturityLevel.MISSING,
                    health=HealthState.UNKNOWN,
                    package_hash="",
                    evidence_ids=evidence_ids,
                    reasons=("module not in catalog",),
                    degraded_by=(),
                    last_evidence_at=last_evidence_at,
                    computed_at=computed_at,
                ),
            )
        return tuple(statuses[name] for name in sorted(statuses))

    def plan_impact(self, paths: Sequence[str]) -> ImpactReport:
        normalized_paths = tuple(str(p) for p in paths)
        affected_modules = self._graph.modules_for_paths(normalized_paths)
        affected_set = set(affected_modules)

        dependent_union: set[str] = set()
        for mod in affected_modules:
            dependent_union.update(self._graph.transitive_dependents(mod))
        transitive_dependents = tuple(sorted(dependent_union - affected_set))

        statuses = self._compute_all()
        impacted_names = sorted(affected_set | set(transitive_dependents))
        module_statuses = tuple(
            statuses[name] for name in impacted_names if name in statuses
        )
        evidence_ids = tuple(
            dict.fromkeys(
                eid for st in module_statuses for eid in st.evidence_ids
            )
        )

        approval_reasons: list[str] = []
        covered_protected: set[str] = set()
        for mod in affected_modules:
            if mod in OWNER_APPROVAL_MODULES:
                covered_protected.add(mod)
                approval_reasons.append(f"touches protected module {mod}")

        for raw_path in normalized_paths:
            lowered = raw_path.replace("\\", "/").lower()
            for token, protected_mod in _PROTECTED_PATH_TOKENS:
                if token in lowered and protected_mod not in covered_protected:
                    covered_protected.add(protected_mod)
                    approval_reasons.append(
                        f"path {raw_path!r} touches protected module {protected_mod}"
                    )
            for keyword in _APPROVAL_POLICY_KEYWORDS:
                if keyword in lowered:
                    approval_reasons.append(
                        f"path {raw_path!r} touches approval/policy surface ({keyword})"
                    )
                    break

        deduped_reasons = tuple(dict.fromkeys(approval_reasons))
        return ImpactReport(
            paths=normalized_paths,
            affected_modules=affected_modules,
            transitive_dependents=transitive_dependents,
            module_statuses=module_statuses,
            evidence_ids=evidence_ids,
            requires_owner_approval=bool(deduped_reasons),
            approval_reasons=deduped_reasons,
        )

    def learning_gaps(self) -> tuple[LearningGap, ...]:
        statuses = self._compute_all()
        gaps: list[LearningGap] = []

        for module_name, status in statuses.items():
            node = self._graph.get_node(module_name)
            detail = status.reasons[0] if status.reasons else status.health.value

            if status.health == HealthState.FAILING:
                severity = "high"
                kind = "failing_module"
                summary = f"Module {module_name} is failing: {detail}"
            elif status.health == HealthState.STALE:
                severity = "medium"
                kind = "stale_evidence"
                summary = f"Module {module_name} has stale verification evidence: {detail}"
            elif status.health == HealthState.DEGRADED:
                severity = "medium"
                kind = "degraded_module"
                summary = f"Module {module_name} is degraded: {detail}"
            elif status.health == HealthState.UNKNOWN:
                category = node.category if node is not None else ""
                if not status.evidence_ids:
                    severity = "low"
                    kind = "missing_evidence"
                    cat_label = category or "uncategorized"
                    summary = (
                        f"Module {module_name} ({cat_label}) has no recorded verification evidence"
                    )
                else:
                    continue
            else:
                continue

            gaps.append(
                LearningGap(
                    gap_id=_make_gap_id(module_name, kind),
                    module=module_name,
                    kind=kind,
                    summary=summary,
                    severity=severity,
                    evidence_ids=status.evidence_ids,
                    proposal_only=True,
                )
            )

        gaps.sort(
            key=lambda g: (
                _GAP_SEVERITY_ORDER.get(g.severity, 99),
                _CATEGORY_GAP_ORDER.get(
                    (self._graph.get_node(g.module).category if self._graph.get_node(g.module) else ""),
                    99,
                ),
                g.module,
            )
        )
        return tuple(gaps)

    def repair_priorities(self) -> tuple[RepairPriority, ...]:
        statuses = self._compute_all()
        priorities: list[RepairPriority] = []

        for module_name, status in statuses.items():
            node = self._graph.get_node(module_name)
            category = node.category if node is not None else ""
            base_severity = _REPAIR_BASE_SEVERITY.get(status.health)
            if base_severity is None:
                if status.health == HealthState.UNKNOWN and category in _CORE_CATEGORIES:
                    base_severity = 10.0
                else:
                    continue

            category_weight = _CATEGORY_REPAIR_WEIGHT.get(category, 1.0)
            dependent_count = len(self._graph.transitive_dependents(module_name))
            score = round(base_severity * category_weight * (1.0 + 0.5 * dependent_count), 3)
            reason = (
                "; ".join(status.reasons)
                if status.reasons
                else f"module {module_name} is {status.health.value}"
            )

            if status.health == HealthState.FAILING:
                recommended_action = (
                    "Investigate failing tests/receipts and prepare a scoped self_repair patch"
                )
            elif status.health == HealthState.DEGRADED:
                if status.degraded_by:
                    upstream = ", ".join(status.degraded_by)
                    recommended_action = (
                        f"Remediate failing upstream dependency ({upstream}) and re-verify {module_name}"
                    )
                else:
                    recommended_action = (
                        "Inspect partial verification receipts and prepare a scoped remediation patch"
                    )
            elif status.health == HealthState.UNKNOWN:
                recommended_action = (
                    "Run package verification to establish baseline evidence for core module"
                )
            else:
                recommended_action = (
                    "Re-run package verification to refresh stale evidence"
                )

            priorities.append(
                RepairPriority(
                    module=module_name,
                    health=status.health,
                    score=score,
                    dependent_count=dependent_count,
                    reason=reason,
                    recommended_action=recommended_action,
                    evidence_ids=status.evidence_ids,
                    requires_owner_approval=module_name in OWNER_APPROVAL_MODULES,
                )
            )

        priorities.sort(key=lambda item: (-item.score, -item.dependent_count, item.module))
        return tuple(priorities)

    def _resolve_tool_module(self, tool_name: str, *, module: str | None = None) -> str:
        if module is not None and module.strip():
            return module.strip()

        normalized = tool_name.strip().lower()
        if not normalized:
            return ""

        if self._tool_module_map_provider is not None:
            dynamic_map = self._tool_module_map_provider() or {}
            dyn_mapped = dynamic_map.get(normalized) or dynamic_map.get(tool_name.strip())
            if dyn_mapped:
                return str(dyn_mapped).strip()

        if normalized in self._tool_module_map:
            return self._tool_module_map[normalized]

        for prefix, pkg in DEFAULT_TOOL_MODULE_PREFIXES:
            if normalized.startswith(prefix):
                return pkg

        return ""

    def tool_eligibility(
        self,
        tool_name: str,
        *,
        module: str | None = None,
    ) -> ToolEligibility:
        resolved = self._resolve_tool_module(tool_name, module=module)
        if not resolved:
            return ToolEligibility(
                tool_name=tool_name,
                module="",
                eligible=True,
                health=HealthState.UNKNOWN,
                reason="unmapped tool; default allow",
                evidence_ids=(),
            )

        status = self.status_answer(resolved)[0]
        if status.health in _INELIGIBLE_HEALTH_STATES:
            detail = f" ({status.reasons[0]})" if status.reasons else ""
            return ToolEligibility(
                tool_name=tool_name,
                module=resolved,
                eligible=False,
                health=status.health,
                reason=f"module {resolved} is {status.health.value}{detail}",
                evidence_ids=status.evidence_ids,
            )

        return ToolEligibility(
            tool_name=tool_name,
            module=resolved,
            eligible=True,
            health=status.health,
            reason="",
            evidence_ids=status.evidence_ids,
        )

    def filter_tools(
        self,
        tool_names: Sequence[str],
    ) -> dict[str, tuple[bool, str]]:
        """Batch-evaluate tool eligibility with a single catalog/ledger snapshot.

        Avoids re-hashing all workspace packages once per tool during turn
        toolset routing (O(1) snapshot instead of O(N_tools * N_packages)).
        """
        statuses = self._compute_all()
        dynamic_map = (
            dict(self._tool_module_map_provider() or {})
            if self._tool_module_map_provider is not None
            else {}
        )
        results: dict[str, tuple[bool, str]] = {}
        for raw_name in tool_names:
            name = str(raw_name).strip()
            if not name or name in results:
                continue
            normalized = name.lower()
            resolved = ""
            if dynamic_map:
                dyn = dynamic_map.get(normalized) or dynamic_map.get(name)
                if dyn:
                    resolved = str(dyn).strip()
            if not resolved and normalized in self._tool_module_map:
                resolved = self._tool_module_map[normalized]
            if not resolved:
                for prefix, pkg in DEFAULT_TOOL_MODULE_PREFIXES:
                    if normalized.startswith(prefix):
                        resolved = pkg
                        break
            if not resolved:
                results[name] = (True, "unmapped tool; default allow")
                continue
            status = statuses.get(resolved)
            if status is not None and status.health in _INELIGIBLE_HEALTH_STATES:
                detail = f" ({status.reasons[0]})" if status.reasons else ""
                results[name] = (
                    False,
                    f"module {resolved} is {status.health.value}{detail}",
                )
            else:
                results[name] = (True, "")
        return results


__all__ = [
    "DEFAULT_TOOL_MODULE_PREFIXES",
    "OWNER_APPROVAL_MODULES",
    "ModuleStatusService",
    "learning_gaps_to_failure_records",
]
