"""Regression tests for audit-core.md defects D1 through D9."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from jaeger_contracts import (
    Evidence,
    EvidenceConflictError,
    EvidenceKind,
    EvidenceOutcome,
    HealthState,
    MaturityLevel,
    ModuleNode,
    compute_evidence_id,
)
from jaeger_status import (
    EvidenceLedger,
    ModuleGraph,
    ModuleStatusService,
    StatusEventIngestor,
    compute_all_statuses,
    compute_module_status,
    compute_package_content_hash,
    find_repo_root,
)


def test_d1_conflicting_payload_under_existing_evidence_id_raises() -> None:
    with EvidenceLedger(":memory:") as ledger:
        ev1 = Evidence(
            evidence_id="",
            module="jaeger-status",
            kind=EvidenceKind.PACKAGE_TEST_RESULT,
            source="pytest",
            outcome=EvidenceOutcome.PASS,
            commit_sha="aaa111",
            package_hash="hash-1",
            timestamp=1000.0,
            producer="ci",
        )
        assert ledger.append(ev1) is True
        assert ledger.append(ev1) is False

        conflicting = Evidence(
            evidence_id=ev1.evidence_id,
            module="jaeger-status",
            kind=EvidenceKind.PACKAGE_TEST_RESULT,
            source="pytest",
            outcome=EvidenceOutcome.FAIL,
            commit_sha="aaa111",
            package_hash="hash-2",
            timestamp=1000.0,
            producer="ci",
        )
        with pytest.raises(EvidenceConflictError):
            ledger.append(conflicting)

        stored = ledger.get(ev1.evidence_id)
        assert stored is not None
        assert stored.outcome == EvidenceOutcome.PASS
        assert stored.package_hash == "hash-1"
        assert ledger.count() == 1


def test_d2_evidence_id_and_idempotency_key_match_content() -> None:
    with EvidenceLedger(":memory:") as ledger:
        ev_auto = Evidence(
            evidence_id="",
            module="jaeger-status",
            kind=EvidenceKind.PACKAGE_TEST_RESULT,
            source="pytest",
            outcome=EvidenceOutcome.PASS,
            commit_sha="bbb222",
            package_hash="hash-1",
            timestamp=2000.0,
            producer="ci",
            details={"passed": 10},
        )
        expected = compute_evidence_id(
            module="jaeger-status",
            kind=EvidenceKind.PACKAGE_TEST_RESULT,
            source="pytest",
            outcome=EvidenceOutcome.PASS,
            commit_sha="bbb222",
            package_hash="hash-1",
            timestamp=2000.0,
            producer="ci",
            details={"passed": 10},
        )
        assert ev_auto.evidence_id == expected
        assert ev_auto.idempotency_key == expected
        assert ledger.append(ev_auto) is True

        forged_id = Evidence(
            evidence_id="not-a-hash",
            module="jaeger-status",
            kind=EvidenceKind.PACKAGE_TEST_RESULT,
            source="pytest",
            outcome=EvidenceOutcome.PASS,
            commit_sha="bbb222",
            package_hash="hash-1",
            timestamp=2001.0,
            producer="ci",
        )
        with pytest.raises(ValueError, match="does not match content digest"):
            ledger.append(forged_id)

        forged_key = Evidence(
            evidence_id="",
            module="jaeger-status",
            kind=EvidenceKind.PACKAGE_TEST_RESULT,
            source="pytest",
            outcome=EvidenceOutcome.PASS,
            commit_sha="bbb222",
            package_hash="hash-1",
            timestamp=2002.0,
            producer="ci",
            idempotency_key="manual-key",
        )
        with pytest.raises(ValueError, match="idempotency_key"):
            ledger.append(forged_key)

        graph = ModuleGraph(
            (
                ModuleNode(
                    name="jaeger-status",
                    folder="packages/jaeger-status",
                    content_hash="hash-1",
                ),
            )
        )
        ingestor = StatusEventIngestor(graph=graph, ledger=ledger, commit_sha="bbb222")
        inserted = ingestor.ingest_event(
            "package.test_result",
            {
                "module": "jaeger-status",
                "receipt_id": "rcpt-1",
                "passed": 5,
                "failed": 0,
                "exit_code": 0,
                "outcome": "pass",
                "package_hash": "hash-1",
            },
            timestamp=2003.0,
        )
        assert len(inserted) == 1
        assert inserted[0].evidence_id == inserted[0].content_digest()


def test_d3_and_d4_package_hash_covers_non_src_files_and_tests(tmp_path: Path) -> None:
    repo = find_repo_root()
    cases = [
        ("jaeger-browser", "worker.mjs"),
        ("jaeger-design-tokens", "tokens/jaeger-tokens.json"),
        ("jaeger-droid", "swift/jaeger_audio_tap.swift"),
        ("jaeger-status", "tests/test_ledger_and_status.py"),
    ]
    for pkg_name, rel_target in cases:
        src_pkg = repo / "packages" / pkg_name
        dst_pkg = tmp_path / pkg_name
        shutil.copytree(src_pkg, dst_pkg, ignore=shutil.ignore_patterns("__pycache__", "node_modules"))
        target_file = dst_pkg / rel_target
        assert target_file.is_file(), f"Expected {target_file} to exist"

        before = compute_package_content_hash(dst_pkg)
        target_file.write_bytes(target_file.read_bytes() + b"\n/* audit-core hash probe */\n")
        after = compute_package_content_hash(dst_pkg)
        assert after != before, f"Editing {pkg_name}/{rel_target} did not change package content hash"


def test_d5_empty_current_hash_or_empty_evidence_hash_never_looks_fresh() -> None:
    graph_no_hash = ModuleGraph(
        (ModuleNode(name="jaeger-demo", folder="packages/jaeger-demo", content_hash=""),)
    )
    with EvidenceLedger(":memory:") as ledger:
        ev = Evidence(
            evidence_id="",
            module="jaeger-demo",
            kind=EvidenceKind.PACKAGE_TEST_RESULT,
            source="pytest",
            outcome=EvidenceOutcome.PASS,
            commit_sha="ccc333",
            package_hash="old-hash",
            timestamp=100.0,
            producer="ci",
        )
        ledger.append(ev)
        status = compute_module_status("jaeger-demo", graph=graph_no_hash, ledger=ledger)
        assert status.health == HealthState.UNKNOWN
        assert status.maturity == MaturityLevel.IMPLEMENTED
        assert any("current package hash unavailable" in r for r in status.reasons)

    graph_with_hash = ModuleGraph(
        (ModuleNode(name="jaeger-demo", folder="packages/jaeger-demo", content_hash="cur-hash"),)
    )
    with EvidenceLedger(":memory:") as ledger:
        ev_no_hash = Evidence(
            evidence_id="",
            module="jaeger-demo",
            kind=EvidenceKind.READINESS_RECEIPT,
            source="readiness",
            outcome=EvidenceOutcome.PASS,
            commit_sha="oldcommit",
            package_hash="",
            timestamp=100.0,
            producer="ci",
        )
        ledger.append(ev_no_hash)
        status = compute_module_status("jaeger-demo", graph=graph_with_hash, ledger=ledger)
        assert status.health == HealthState.STALE
        assert status.maturity == MaturityLevel.IMPLEMENTED


def test_d6_dependency_degradation_preserves_stale_health() -> None:
    graph = ModuleGraph(
        (
            ModuleNode(
                name="jaeger-base",
                folder="packages/jaeger-base",
                dependencies=(),
                dependents=("jaeger-top",),
                content_hash="base-v1",
            ),
            ModuleNode(
                name="jaeger-top",
                folder="packages/jaeger-top",
                dependencies=("jaeger-base",),
                dependents=(),
                content_hash="top-v2",
            ),
        )
    )
    with EvidenceLedger(":memory:") as ledger:
        ev_base = Evidence(
            evidence_id="",
            module="jaeger-base",
            kind=EvidenceKind.PACKAGE_TEST_RESULT,
            source="pytest",
            outcome=EvidenceOutcome.FAIL,
            commit_sha="ddd444",
            package_hash="base-v1",
            timestamp=10.0,
            producer="ci",
        )
        ev_top_stale = Evidence(
            evidence_id="",
            module="jaeger-top",
            kind=EvidenceKind.PACKAGE_TEST_RESULT,
            source="pytest",
            outcome=EvidenceOutcome.PASS,
            commit_sha="ddd444",
            package_hash="top-v1",
            timestamp=20.0,
            producer="ci",
        )
        ledger.append(ev_base)
        ledger.append(ev_top_stale)

        statuses = compute_all_statuses(graph=graph, ledger=ledger)
        top = statuses["jaeger-top"]
        assert top.health == HealthState.STALE
        assert top.degraded_by == ("jaeger-base",)
        assert ev_base.evidence_id in top.evidence_ids
        assert ev_top_stale.evidence_id in top.evidence_ids
        assert any("jaeger-base" in r for r in top.reasons)


def test_d7_evidence_details_are_deeply_frozen() -> None:
    source_details = {"evidence_tier": "unit_test", "nested": {"k": [1, 2]}}
    ev = Evidence(
        evidence_id="",
        module="jaeger-status",
        kind=EvidenceKind.PACKAGE_TEST_RESULT,
        source="pytest",
        outcome=EvidenceOutcome.PASS,
        commit_sha="eee555",
        package_hash="h1",
        timestamp=10.0,
        producer="ci",
        details=source_details,
    )
    source_details["evidence_tier"] = "owner_acceptance"
    source_details["nested"]["k"].append(3)
    assert ev.details["evidence_tier"] == "unit_test"
    assert ev.details["nested"]["k"] == (1, 2)

    with pytest.raises(TypeError):
        ev.details["evidence_tier"] = "owner_acceptance"  # type: ignore[index]
    with pytest.raises(TypeError):
        ev.details["nested"]["k"] = ()  # type: ignore[index]


def test_d8_and_d9_learning_gaps_and_repair_priorities_category_ranking() -> None:
    graph = ModuleGraph(
        (
            ModuleNode(
                name="jaeger-core-mod",
                folder="packages/jaeger-core-mod",
                category="core_agent",
                content_hash="h-core",
            ),
            ModuleNode(
                name="jaeger-opt-mod",
                folder="packages/jaeger-opt-mod",
                category="optional_addon",
                content_hash="h-opt",
            ),
            ModuleNode(
                name="jaeger-core-unknown",
                folder="packages/jaeger-core-unknown",
                category="core_plumbing",
                content_hash="h-core-unk",
            ),
        )
    )
    with EvidenceLedger(":memory:") as ledger:
        svc = ModuleStatusService(graph=graph, ledger=ledger)
        gaps = svc.learning_gaps()
        by_mod = {g.module: g for g in gaps}
        assert "jaeger-opt-mod" in by_mod
        assert by_mod["jaeger-opt-mod"].severity == "low"
        assert by_mod["jaeger-opt-mod"].kind == "missing_evidence"
        assert "optional_addon" in by_mod["jaeger-opt-mod"].summary
        gap_order = [g.module for g in gaps]
        assert gap_order.index("jaeger-core-mod") < gap_order.index("jaeger-opt-mod")

        svc.record_evidence(
            Evidence(
                evidence_id="",
                module="jaeger-core-mod",
                kind=EvidenceKind.PACKAGE_TEST_RESULT,
                source="pytest",
                outcome=EvidenceOutcome.FAIL,
                commit_sha="fff666",
                package_hash="h-core",
                timestamp=10.0,
                producer="ci",
            )
        )
        svc.record_evidence(
            Evidence(
                evidence_id="",
                module="jaeger-opt-mod",
                kind=EvidenceKind.PACKAGE_TEST_RESULT,
                source="pytest",
                outcome=EvidenceOutcome.FAIL,
                commit_sha="fff666",
                package_hash="h-opt",
                timestamp=10.0,
                producer="ci",
            )
        )
        priorities = svc.repair_priorities()
        p_by_mod = {p.module: p for p in priorities}
        assert p_by_mod["jaeger-core-mod"].score > p_by_mod["jaeger-opt-mod"].score
        assert "jaeger-core-unknown" in p_by_mod
        assert p_by_mod["jaeger-core-unknown"].health == HealthState.UNKNOWN
        assert p_by_mod["jaeger-core-unknown"].score < p_by_mod["jaeger-opt-mod"].score
