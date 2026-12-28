"""Pure deterministic module maturity and health status evaluator."""

from __future__ import annotations

import time
from collections.abc import Collection, Mapping

from jaeger_contracts import (
    Evidence,
    EvidenceKind,
    EvidenceOutcome,
    HealthState,
    MaturityLevel,
    ModuleStatus,
)

from .graph import ModuleGraph
from .ledger import EvidenceLedger

_REGISTRY_UNIT_TIERS = frozenset({"direct_module", "synthetic_fixture"})
_REGISTRY_INTEGRATION_TIERS = frozenset({"gateway_api_integration"})
_REGISTRY_LIVE_TIERS = frozenset(
    {
        "conversational_model_execution",
        "real_external_integration",
        "production_verification",
    }
)
_NON_DEGRADABLE_STATES = frozenset(
    {
        HealthState.FAILING,
        HealthState.DISABLED,
        HealthState.NOT_INSTALLED,
    }
)


def _resolve_current_hash(
    module: str,
    graph: ModuleGraph,
    current_hashes: Mapping[str, str] | None,
) -> str:
    if current_hashes is not None and module in current_hashes:
        return str(current_hashes[module] or "")
    if graph.get_node(module) is not None:
        return graph.compute_package_hash(module)
    return ""


def _is_fresh(evidence: Evidence, current_hash: str) -> bool:
    if not current_hash or not evidence.package_hash:
        return False
    return evidence.package_hash == current_hash


def _maturity_for_evidence(evidence: Evidence) -> MaturityLevel | None:
    evidence_tier = str(evidence.details.get("evidence_tier") or "").strip().lower()
    if evidence_tier == "owner_acceptance":
        return MaturityLevel.SUSTAINED_PROVEN

    kind = evidence.kind
    if kind in (EvidenceKind.TURN_VERIFICATION_RECEIPT, EvidenceKind.READINESS_RECEIPT):
        return MaturityLevel.LIVE_VERIFIED
    if kind in (
        EvidenceKind.ASSIGNMENT_RESULT,
        EvidenceKind.TASK_BOARD_RESULT,
        EvidenceKind.SELF_REPAIR_EVENT,
    ):
        return MaturityLevel.INTEGRATION_TESTED
    if kind == EvidenceKind.PACKAGE_TEST_RESULT:
        return MaturityLevel.UNIT_TESTED
    if kind == EvidenceKind.REGISTRY_RECEIPT:
        if evidence_tier in _REGISTRY_LIVE_TIERS:
            return MaturityLevel.LIVE_VERIFIED
        if evidence_tier in _REGISTRY_INTEGRATION_TIERS:
            return MaturityLevel.INTEGRATION_TESTED
        if evidence_tier in _REGISTRY_UNIT_TIERS:
            return MaturityLevel.UNIT_TESTED
    return None


def _compute_maturity(
    *,
    in_graph: bool,
    records: tuple[Evidence, ...],
    current_hash: str,
) -> MaturityLevel:
    if not in_graph:
        return MaturityLevel.MISSING

    best = MaturityLevel.IMPLEMENTED
    for ev in records:
        if ev.outcome != EvidenceOutcome.PASS:
            continue
        if not _is_fresh(ev, current_hash):
            continue
        candidate = _maturity_for_evidence(ev)
        if candidate is not None and candidate.rank > best.rank:
            best = candidate
    return best


def _compute_base_status(
    module: str,
    *,
    graph: ModuleGraph,
    ledger: EvidenceLedger,
    disabled_set: frozenset[str],
    not_installed_set: frozenset[str],
    current_hashes: Mapping[str, str] | None,
    computed_at: float,
) -> ModuleStatus:
    in_graph = graph.get_node(module) is not None
    current_hash = _resolve_current_hash(module, graph, current_hashes)
    records = ledger.list_for_module(module)
    evidence_ids = tuple(dict.fromkeys(ev.evidence_id for ev in records))
    last_evidence_at = records[0].timestamp if records else None
    maturity = _compute_maturity(
        in_graph=in_graph,
        records=records,
        current_hash=current_hash,
    )

    if module in disabled_set:
        return ModuleStatus(
            module=module,
            maturity=maturity,
            health=HealthState.DISABLED,
            package_hash=current_hash,
            evidence_ids=evidence_ids,
            reasons=("module is disabled",),
            degraded_by=(),
            last_evidence_at=last_evidence_at,
            computed_at=computed_at,
        )

    if module in not_installed_set:
        return ModuleStatus(
            module=module,
            maturity=maturity,
            health=HealthState.NOT_INSTALLED,
            package_hash=current_hash,
            evidence_ids=evidence_ids,
            reasons=("module is not installed",),
            degraded_by=(),
            last_evidence_at=last_evidence_at,
            computed_at=computed_at,
        )

    if not records:
        return ModuleStatus(
            module=module,
            maturity=MaturityLevel.IMPLEMENTED if in_graph else MaturityLevel.MISSING,
            health=HealthState.UNKNOWN,
            package_hash=current_hash,
            evidence_ids=(),
            reasons=("no evidence recorded",),
            degraded_by=(),
            last_evidence_at=None,
            computed_at=computed_at,
        )

    if not current_hash:
        return ModuleStatus(
            module=module,
            maturity=maturity,
            health=HealthState.UNKNOWN,
            package_hash="",
            evidence_ids=evidence_ids,
            reasons=("current package hash unavailable",),
            degraded_by=(),
            last_evidence_at=last_evidence_at,
            computed_at=computed_at,
        )

    latest = records[0]
    if not latest.package_hash or latest.package_hash != current_hash:
        drift_reason = (
            f"latest evidence has no package hash; cannot verify against current {current_hash}"
            if not latest.package_hash
            else f"package hash drift: latest evidence {latest.package_hash} != current {current_hash}"
        )
        return ModuleStatus(
            module=module,
            maturity=maturity,
            health=HealthState.STALE,
            package_hash=current_hash,
            evidence_ids=evidence_ids,
            reasons=(drift_reason,),
            degraded_by=(),
            last_evidence_at=last_evidence_at,
            computed_at=computed_at,
        )

    fresh_records = [ev for ev in records if _is_fresh(ev, current_hash)]
    latest_active = next(
        (ev for ev in fresh_records if ev.outcome != EvidenceOutcome.SKIPPED),
        None,
    )
    if latest_active is None:
        return ModuleStatus(
            module=module,
            maturity=maturity,
            health=HealthState.UNKNOWN,
            package_hash=current_hash,
            evidence_ids=evidence_ids,
            reasons=("only skipped evidence recorded",),
            degraded_by=(),
            last_evidence_at=last_evidence_at,
            computed_at=computed_at,
        )

    if latest_active.outcome in (EvidenceOutcome.FAIL, EvidenceOutcome.ERROR):
        health = HealthState.FAILING
        reason = (
            f"latest evidence {latest_active.evidence_id} "
            f"({latest_active.kind.value}) reported {latest_active.outcome.value}"
        )
    elif latest_active.outcome == EvidenceOutcome.PARTIAL:
        health = HealthState.DEGRADED
        reason = (
            f"latest evidence {latest_active.evidence_id} "
            f"({latest_active.kind.value}) reported partial"
        )
    else:
        health = HealthState.HEALTHY
        reason = (
            f"latest evidence {latest_active.evidence_id} "
            f"({latest_active.kind.value}) passed"
        )

    return ModuleStatus(
        module=module,
        maturity=maturity,
        health=health,
        package_hash=current_hash,
        evidence_ids=evidence_ids,
        reasons=(reason,),
        degraded_by=(),
        last_evidence_at=last_evidence_at,
        computed_at=computed_at,
    )


def _apply_dependency_propagation(
    module: str,
    base_status: ModuleStatus,
    graph: ModuleGraph,
    base_statuses: Mapping[str, ModuleStatus],
) -> ModuleStatus:
    if base_status.health in _NON_DEGRADABLE_STATES:
        return base_status

    failing_deps: list[str] = []
    propagated_evidence: list[str] = list(base_status.evidence_ids)
    for dep in graph.transitive_dependencies(module):
        dep_status = base_statuses.get(dep)
        if dep_status is not None and dep_status.health == HealthState.FAILING:
            failing_deps.append(dep)
            propagated_evidence.extend(dep_status.evidence_ids)

    if not failing_deps:
        return base_status

    merged_evidence_ids = tuple(dict.fromkeys(propagated_evidence))
    merged_reasons = base_status.reasons + tuple(
        f"degraded by failing dependency: {dep}" for dep in failing_deps
    )
    next_health = (
        HealthState.STALE
        if base_status.health == HealthState.STALE
        else HealthState.DEGRADED
    )
    return ModuleStatus(
        module=base_status.module,
        maturity=base_status.maturity,
        health=next_health,
        package_hash=base_status.package_hash,
        evidence_ids=merged_evidence_ids,
        reasons=merged_reasons,
        degraded_by=tuple(failing_deps),
        last_evidence_at=base_status.last_evidence_at,
        computed_at=base_status.computed_at,
    )


def compute_module_status(
    module: str,
    *,
    graph: ModuleGraph,
    ledger: EvidenceLedger,
    disabled_modules: Collection[str] = (),
    not_installed_modules: Collection[str] = (),
    current_hashes: Mapping[str, str] | None = None,
    now: float | None = None,
) -> ModuleStatus:
    """Compute the evidence-backed ``ModuleStatus`` for a single module."""
    computed_at = time.time() if now is None else float(now)
    disabled_set = frozenset(disabled_modules)
    not_installed_set = frozenset(not_installed_modules)

    base = _compute_base_status(
        module,
        graph=graph,
        ledger=ledger,
        disabled_set=disabled_set,
        not_installed_set=not_installed_set,
        current_hashes=current_hashes,
        computed_at=computed_at,
    )
    if base.health in _NON_DEGRADABLE_STATES:
        return base

    deps = graph.transitive_dependencies(module)
    if not deps:
        return base

    dep_statuses: dict[str, ModuleStatus] = {
        dep: _compute_base_status(
            dep,
            graph=graph,
            ledger=ledger,
            disabled_set=disabled_set,
            not_installed_set=not_installed_set,
            current_hashes=current_hashes,
            computed_at=computed_at,
        )
        for dep in deps
    }
    return _apply_dependency_propagation(module, base, graph, dep_statuses)


def compute_all_statuses(
    *,
    graph: ModuleGraph,
    ledger: EvidenceLedger,
    disabled_modules: Collection[str] = (),
    not_installed_modules: Collection[str] = (),
    current_hashes: Mapping[str, str] | None = None,
    now: float | None = None,
) -> dict[str, ModuleStatus]:
    """Compute ``ModuleStatus`` for every module in ``graph`` with dependency propagation."""
    computed_at = time.time() if now is None else float(now)
    disabled_set = frozenset(disabled_modules)
    not_installed_set = frozenset(not_installed_modules)

    module_names = graph.module_names()
    base_statuses: dict[str, ModuleStatus] = {
        name: _compute_base_status(
            name,
            graph=graph,
            ledger=ledger,
            disabled_set=disabled_set,
            not_installed_set=not_installed_set,
            current_hashes=current_hashes,
            computed_at=computed_at,
        )
        for name in module_names
    }
    return {
        name: _apply_dependency_propagation(name, base_statuses[name], graph, base_statuses)
        for name in module_names
    }


__all__ = ["compute_all_statuses", "compute_module_status"]
