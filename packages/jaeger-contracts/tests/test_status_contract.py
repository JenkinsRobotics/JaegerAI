"""Unit tests for the 10-status ModuleStatusPort contract and domain types."""

from __future__ import annotations

import ast
import dataclasses
import json
import sys
from pathlib import Path
from typing import Sequence

import pytest

from jaeger_contracts import (
    MATURITY_ORDER,
    MATURITY_SCORES,
    PORT_PROTOCOLS,
    Evidence,
    EvidenceKind,
    EvidenceOutcome,
    HealthState,
    ImpactReport,
    LearningGap,
    MaturityLevel,
    ModuleNode,
    ModuleStatus,
    ModuleStatusPort,
    RepairPriority,
    ToolEligibility,
)


class _DummyModuleStatus:
    @property
    def name(self) -> str:
        return "dummy-status"

    def get_node(self, module: str) -> ModuleNode | None:
        return ModuleNode(name=module, folder=f"packages/{module}")

    def list_nodes(self) -> tuple[ModuleNode, ...]:
        return (ModuleNode(name="jaeger-loop", folder="packages/jaeger-loop"),)

    def record_evidence(self, evidence: Evidence) -> bool:
        return True

    def status_answer(self, module: str | None = None) -> tuple[ModuleStatus, ...]:
        return (
            ModuleStatus(
                module=module or "jaeger-loop",
                maturity=MaturityLevel.UNIT_TESTED,
                health=HealthState.HEALTHY,
            ),
        )

    def plan_impact(self, paths: Sequence[str]) -> ImpactReport:
        return ImpactReport(
            paths=tuple(paths),
            affected_modules=("jaeger-loop",),
            transitive_dependents=(),
            module_statuses=self.status_answer("jaeger-loop"),
            evidence_ids=("ev-1",),
        )

    def learning_gaps(self) -> tuple[LearningGap, ...]:
        return ()

    def repair_priorities(self) -> tuple[RepairPriority, ...]:
        return ()

    def tool_eligibility(self, tool_name: str, *, module: str | None = None) -> ToolEligibility:
        return ToolEligibility(
            tool_name=tool_name,
            module=module or "jaeger-loop",
            eligible=True,
            health=HealthState.HEALTHY,
        )


def test_maturity_level_ladder_matches_master_registry() -> None:
    repo_root = Path(__file__).resolve().parents[3]
    registry_path = repo_root / "docs" / "requirements" / "master_registry.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    expected_ladder: dict[str, int] = registry["acceptance_rules"]["maturity_ladder"]

    assert [level.value for level in MaturityLevel] == list(expected_ladder.keys())
    assert [level.value for level in MATURITY_ORDER] == list(expected_ladder.keys())
    for level in MaturityLevel:
        assert level.score == expected_ladder[level.value]
        assert MATURITY_SCORES[level] == expected_ladder[level.value]

    assert MaturityLevel.SUSTAINED_PROVEN.at_least(MaturityLevel.LIVE_VERIFIED) is True
    assert MaturityLevel.IMPLEMENTED.at_least(MaturityLevel.UNIT_TESTED) is False
    assert MaturityLevel.UNIT_TESTED.at_least(MaturityLevel.UNIT_TESTED) is True
    assert MaturityLevel.MISSING.rank == 0
    assert MaturityLevel.SUSTAINED_PROVEN.rank == 6


def test_enum_values() -> None:
    assert [state.value for state in HealthState] == [
        "healthy",
        "degraded",
        "failing",
        "disabled",
        "not_installed",
        "unknown",
        "stale",
    ]
    assert [outcome.value for outcome in EvidenceOutcome] == [
        "pass",
        "fail",
        "partial",
        "error",
        "skipped",
    ]
    assert [kind.value for kind in EvidenceKind] == [
        "assignment_result",
        "task_board_result",
        "turn_verification_receipt",
        "self_repair_event",
        "readiness_receipt",
        "package_test_result",
        "registry_receipt",
    ]


def test_all_status_dataclasses_are_frozen() -> None:
    instances = [
        ModuleNode(name="jaeger-loop", folder="packages/jaeger-loop"),
        Evidence(
            evidence_id="ev-1",
            module="jaeger-loop",
            kind=EvidenceKind.PACKAGE_TEST_RESULT,
            source="pytest",
            outcome=EvidenceOutcome.PASS,
            commit_sha="abc123",
            package_hash="hash123",
            timestamp=1700000000.0,
            producer="verify",
        ),
        ModuleStatus(
            module="jaeger-loop",
            maturity=MaturityLevel.UNIT_TESTED,
            health=HealthState.HEALTHY,
        ),
        ImpactReport(
            paths=("packages/jaeger-loop/src/jaeger_loop/__init__.py",),
            affected_modules=("jaeger-loop",),
            transitive_dependents=("jaeger-ai",),
            module_statuses=(),
            evidence_ids=("ev-1",),
        ),
        LearningGap(
            gap_id="gap-1",
            module="jaeger-loop",
            kind="missing_live_verification",
            summary="No live verification receipt recorded",
            severity="medium",
            evidence_ids=("ev-1",),
        ),
        RepairPriority(
            module="jaeger-loop",
            health=HealthState.FAILING,
            score=95.0,
            dependent_count=4,
            reason="Unit test failure",
            recommended_action="Run package tests",
            evidence_ids=("ev-1",),
        ),
        ToolEligibility(
            tool_name="run_shell",
            module="jaeger-tools",
            eligible=False,
            health=HealthState.DEGRADED,
        ),
    ]

    for obj in instances:
        assert dataclasses.is_dataclass(obj)
        first_field = dataclasses.fields(obj)[0].name
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(obj, first_field, "mutated")


def test_json_roundtrip_all_status_models() -> None:
    node = ModuleNode(
        name="jaeger-loop",
        folder="packages/jaeger-loop",
        category="core_agent",
        python_package="jaeger_loop",
        dependencies=("jaeger-contracts",),
        dependents=("jaeger-ai",),
        owned_state=("~/.jaeger/checkpoints.db",),
        content_hash="sha256:deadbeef",
    )
    assert ModuleNode.from_dict(json.loads(json.dumps(node.to_dict()))) == node

    evidence = Evidence(
        evidence_id="ev-42",
        module="jaeger-loop",
        kind=EvidenceKind.TURN_VERIFICATION_RECEIPT,
        source="ci",
        outcome=EvidenceOutcome.PASS,
        commit_sha="1234567890abcdef",
        package_hash="sha256:deadbeef",
        timestamp=1700000123.5,
        producer="jaeger-verify",
        receipt_ref="artifacts/receipt-42.json",
        details={"passed": 12, "failed": 0},
        idempotency_key="idem-42",
    )
    assert Evidence.from_dict(json.loads(json.dumps(evidence.to_dict()))) == evidence

    status = ModuleStatus(
        module="jaeger-loop",
        maturity=MaturityLevel.INTEGRATION_TESTED,
        health=HealthState.DEGRADED,
        package_hash="sha256:deadbeef",
        evidence_ids=("ev-42",),
        reasons=("upstream dependency degraded",),
        degraded_by=("jaeger-tools",),
        last_evidence_at=1700000123.5,
        computed_at=1700000200.0,
    )
    assert ModuleStatus.from_dict(json.loads(json.dumps(status.to_dict()))) == status

    status_no_ev = ModuleStatus(
        module="jaeger-new",
        maturity=MaturityLevel.MISSING,
        health=HealthState.UNKNOWN,
    )
    assert ModuleStatus.from_dict(json.loads(json.dumps(status_no_ev.to_dict()))) == status_no_ev

    impact = ImpactReport(
        paths=("packages/jaeger-loop/src/jaeger_loop/engine.py",),
        affected_modules=("jaeger-loop",),
        transitive_dependents=("jaeger-ai",),
        module_statuses=(status,),
        evidence_ids=("ev-42",),
        requires_owner_approval=True,
        approval_reasons=("core_agent module modified",),
    )
    assert ImpactReport.from_dict(json.loads(json.dumps(impact.to_dict()))) == impact

    gap = LearningGap(
        gap_id="gap-7",
        module="jaeger-loop",
        kind="stale_evidence",
        summary="Package hash changed since last test run",
        severity="high",
        evidence_ids=("ev-42",),
        proposal_only=True,
    )
    assert LearningGap.from_dict(json.loads(json.dumps(gap.to_dict()))) == gap

    repair = RepairPriority(
        module="jaeger-loop",
        health=HealthState.FAILING,
        score=88.5,
        dependent_count=3,
        reason="Latest test receipt failed",
        recommended_action="Investigate failing unit tests in packages/jaeger-loop",
        evidence_ids=("ev-42",),
        requires_owner_approval=True,
    )
    assert RepairPriority.from_dict(json.loads(json.dumps(repair.to_dict()))) == repair

    eligibility = ToolEligibility(
        tool_name="execute_python",
        module="jaeger-sandbox",
        eligible=False,
        health=HealthState.FAILING,
        reason="Sandbox module is failing",
        evidence_ids=("ev-42",),
    )
    assert ToolEligibility.from_dict(json.loads(json.dumps(eligibility.to_dict()))) == eligibility


def test_module_status_port_protocol_and_registry() -> None:
    dummy = _DummyModuleStatus()
    assert isinstance(dummy, ModuleStatusPort)
    assert PORT_PROTOCOLS["10-status"] is ModuleStatusPort


def test_module_status_port_safety_invariant_no_set_status() -> None:
    assert hasattr(ModuleStatusPort, "record_evidence")
    assert not hasattr(ModuleStatusPort, "set_status")


def test_status_module_has_zero_third_party_imports() -> None:
    status_path = Path(__file__).resolve().parents[1] / "src" / "jaeger_contracts" / "status.py"
    tree = ast.parse(status_path.read_text(encoding="utf-8"), filename=str(status_path))
    stdlib_names = set(sys.stdlib_module_names) | {"__future__"}

    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_roots.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                imported_roots.add(node.module.split(".")[0])

    non_stdlib = imported_roots - stdlib_names
    assert non_stdlib == set(), f"Unexpected non-stdlib imports in status.py: {sorted(non_stdlib)}"
