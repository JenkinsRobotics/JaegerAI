"""Unit tests for the append-only SQLite WAL evidence ledger and status evaluator."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from jaeger_contracts import (
    Evidence,
    EvidenceKind,
    EvidenceOutcome,
    HealthState,
    MaturityLevel,
    ModuleNode,
)
from jaeger_contracts import EvidenceConflictError
from jaeger_status import (
    DEFAULT_LEDGER_PATH,
    EvidenceLedger,
    ModuleGraph,
    compute_all_statuses,
    compute_module_status,
)


def _make_evidence(
    evidence_id: str = "",
    *,
    module: str = "jaeger-core",
    kind: EvidenceKind = EvidenceKind.PACKAGE_TEST_RESULT,
    source: str = "pytest",
    outcome: EvidenceOutcome = EvidenceOutcome.PASS,
    commit_sha: str = "abc1234",
    package_hash: str = "hash-v1",
    timestamp: float = 1000.0,
    producer: str = "ci-runner",
    receipt_ref: str = "",
    details: dict | None = None,
    idempotency_key: str = "",
) -> Evidence:
    merged_details = dict(details or {})
    if evidence_id and "test_label" not in merged_details:
        merged_details["test_label"] = evidence_id
    return Evidence(
        evidence_id="",
        module=module,
        kind=kind,
        source=source,
        outcome=outcome,
        commit_sha=commit_sha,
        package_hash=package_hash,
        timestamp=timestamp,
        producer=producer,
        receipt_ref=receipt_ref,
        details=merged_details,
        idempotency_key=idempotency_key,
    )


def _make_chain_graph() -> ModuleGraph:
    """Build a 3-node dependency chain: jaeger-app -> jaeger-mid -> jaeger-base."""
    nodes = (
        ModuleNode(
            name="jaeger-base",
            folder="packages/jaeger-base",
            dependencies=(),
            dependents=("jaeger-mid",),
            content_hash="hash-base-v1",
        ),
        ModuleNode(
            name="jaeger-mid",
            folder="packages/jaeger-mid",
            dependencies=("jaeger-base",),
            dependents=("jaeger-app",),
            content_hash="hash-mid-v1",
        ),
        ModuleNode(
            name="jaeger-app",
            folder="packages/jaeger-app",
            dependencies=("jaeger-mid",),
            dependents=(),
            content_hash="hash-app-v1",
        ),
    )
    return ModuleGraph(nodes)


def test_default_ledger_path_points_to_home_jaeger() -> None:
    assert DEFAULT_LEDGER_PATH == Path.home() / ".jaeger" / "module_status.sqlite3"


def test_ledger_enables_wal_and_enforces_append_only(tmp_path: Path) -> None:
    db_path = tmp_path / "nested" / "module_status.sqlite3"
    ledger = EvidenceLedger(db_path)
    try:
        assert db_path.is_file()

        conn = sqlite3.connect(str(db_path))
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            assert str(mode).lower() == "wal"

            ev1 = _make_evidence("ev-1")
            assert ledger.append(ev1) is True
            assert ledger.count() == 1

            with pytest.raises((sqlite3.IntegrityError, sqlite3.OperationalError), match="append-only"):
                conn.execute("UPDATE evidence SET outcome = 'fail' WHERE evidence_id = ?", (ev1.evidence_id,))

            with pytest.raises((sqlite3.IntegrityError, sqlite3.OperationalError), match="append-only"):
                conn.execute("DELETE FROM evidence WHERE evidence_id = ?", (ev1.evidence_id,))
        finally:
            conn.close()
    finally:
        ledger.close()


def test_ledger_idempotent_inserts_ordering_and_validation(tmp_path: Path) -> None:
    with EvidenceLedger(tmp_path / "status.sqlite3") as ledger:
        ev1 = _make_evidence("ev-1", timestamp=100.0)
        ev1_replay = _make_evidence("ev-1", timestamp=100.0)

        assert ledger.append(ev1) is True
        assert ledger.append(ev1_replay) is False
        assert ledger.count() == 1

        # Original cases used caller-supplied ids/keys that differ from the stored row.
        # D2 rejects a non-content evidence_id or idempotency_key with ValueError
        # instead of silently returning False, and D1 raises EvidenceConflictError
        # when the same content id is reused with a conflicting payload.
        with pytest.raises(ValueError, match="idempotency_key"):
            ledger.append(_make_evidence("ev-1-other-id", timestamp=101.0, idempotency_key="idem-1"))
        with pytest.raises(ValueError, match="evidence_id"):
            ledger.append(
                Evidence(
                    evidence_id="ev-1",
                    module="jaeger-core",
                    kind=EvidenceKind.PACKAGE_TEST_RESULT,
                    source="pytest",
                    outcome=EvidenceOutcome.PASS,
                    commit_sha="abc1234",
                    package_hash="hash-v1",
                    timestamp=102.0,
                    producer="test",
                    idempotency_key="idem-different",
                )
            )
        assert ledger.count() == 1

        # Same content-derived evidence_id with a conflicting payload is rejected (D1).
        conflicting = Evidence(
            evidence_id=ev1.evidence_id,
            module=ev1.module,
            kind=ev1.kind,
            source=ev1.source,
            outcome=EvidenceOutcome.FAIL,
            commit_sha=ev1.commit_sha,
            package_hash=ev1.package_hash,
            timestamp=ev1.timestamp,
            producer=ev1.producer,
            receipt_ref=ev1.receipt_ref,
            details=dict(ev1.details),
        )
        with pytest.raises(EvidenceConflictError):
            ledger.append(conflicting)
        assert ledger.count() == 1

        # Deterministic content-derived evidence_id / idempotency_key: identical payload deduplicates.
        ev2 = _make_evidence(timestamp=200.0)
        ev2_same_payload = _make_evidence(timestamp=200.0)
        assert ev2.evidence_id == ev2_same_payload.evidence_id
        assert ledger.append(ev2) is True
        assert ledger.append(ev2_same_payload) is False
        assert ledger.count() == 2

        # Same timestamp tie-breaks by seq DESC (newest inserted first).
        ev3 = _make_evidence(
            "ev-3",
            timestamp=200.0,
            source="pytest-second",
            details={"run": 2},
        )
        assert ledger.append(ev3) is True
        assert ledger.count() == 3

        fetched = ledger.get(ev3.evidence_id)
        assert fetched is not None
        assert fetched.evidence_id == ev3.evidence_id
        assert dict(fetched.details) == {"run": 2, "test_label": "ev-3"}
        assert fetched.idempotency_key == ev3.evidence_id
        assert ledger.get("non-existent") is None

        ordered = ledger.list_for_module("jaeger-core")
        assert [ev.evidence_id for ev in ordered] == [ev3.evidence_id, ev2.evidence_id, ev1.evidence_id]
        assert [ev.evidence_id for ev in ledger.list_for_module("jaeger-core", limit=2)] == [
            ev3.evidence_id,
            ev2.evidence_id,
        ]
        assert [ev.evidence_id for ev in ledger.list_all(limit=2)] == [ev3.evidence_id, ev2.evidence_id]

        with pytest.raises(ValueError, match="module"):
            ledger.append(_make_evidence("ev-bad-mod", module="  "))
        with pytest.raises(ValueError, match="source"):
            ledger.append(_make_evidence("ev-bad-src", source=""))
        with pytest.raises(ValueError, match="producer"):
            ledger.append(_make_evidence("ev-bad-prod", producer=""))


def test_ledger_cursor_monotonicity(tmp_path: Path) -> None:
    with EvidenceLedger(tmp_path / "status.sqlite3") as ledger:
        assert ledger.get_cursor("bus-a", "sess-1") == 0

        ledger.set_cursor("bus-a", "sess-1", 10)
        assert ledger.get_cursor("bus-a", "sess-1") == 10

        # Setting a smaller seq must never move the cursor backward.
        ledger.set_cursor("bus-a", "sess-1", 4)
        assert ledger.get_cursor("bus-a", "sess-1") == 10

        # Advancing forward updates cleanly and remains isolated per (bus_id, session_id).
        ledger.set_cursor("bus-a", "sess-1", 25)
        ledger.set_cursor("bus-a", "sess-2", 7)
        assert ledger.get_cursor("bus-a", "sess-1") == 25
        assert ledger.get_cursor("bus-a", "sess-2") == 7


def test_status_no_evidence_disabled_not_installed_and_missing(tmp_path: Path) -> None:
    graph = _make_chain_graph()
    with EvidenceLedger(tmp_path / "status.sqlite3") as ledger:
        unknown = compute_module_status("jaeger-base", graph=graph, ledger=ledger, now=500.0)
        assert unknown.health == HealthState.UNKNOWN
        assert unknown.maturity == MaturityLevel.IMPLEMENTED
        assert unknown.reasons == ("no evidence recorded",)
        assert unknown.computed_at == 500.0
        assert unknown.last_evidence_at is None

        missing = compute_module_status("jaeger-ghost", graph=graph, ledger=ledger, now=500.0)
        assert missing.health == HealthState.UNKNOWN
        assert missing.maturity == MaturityLevel.MISSING
        assert missing.reasons == ("no evidence recorded",)

        disabled = compute_module_status(
            "jaeger-base",
            graph=graph,
            ledger=ledger,
            disabled_modules=("jaeger-base",),
            now=500.0,
        )
        assert disabled.health == HealthState.DISABLED
        assert disabled.reasons == ("module is disabled",)

        not_installed = compute_module_status(
            "jaeger-base",
            graph=graph,
            ledger=ledger,
            not_installed_modules=("jaeger-base",),
            now=500.0,
        )
        assert not_installed.health == HealthState.NOT_INSTALLED
        assert not_installed.reasons == ("module is not installed",)


def test_status_fresh_outcomes_and_stale_hash_drift(tmp_path: Path) -> None:
    graph = _make_chain_graph()
    with EvidenceLedger(tmp_path / "status.sqlite3") as ledger:
        # Only skipped -> UNKNOWN
        ledger.append(
            _make_evidence(
                "ev-skip",
                module="jaeger-base",
                outcome=EvidenceOutcome.SKIPPED,
                package_hash="hash-base-v1",
                timestamp=10.0,
            )
        )
        st = compute_module_status("jaeger-base", graph=graph, ledger=ledger)
        assert st.health == HealthState.UNKNOWN

        # Fresh PASS -> HEALTHY
        ledger.append(
            _make_evidence(
                "ev-pass",
                module="jaeger-base",
                outcome=EvidenceOutcome.PASS,
                package_hash="hash-base-v1",
                timestamp=20.0,
            )
        )
        st = compute_module_status("jaeger-base", graph=graph, ledger=ledger)
        assert st.health == HealthState.HEALTHY
        assert st.maturity == MaturityLevel.UNIT_TESTED

        # Newer SKIPPED does not override latest non-skipped PASS
        ledger.append(
            _make_evidence(
                "ev-skip-2",
                module="jaeger-base",
                outcome=EvidenceOutcome.SKIPPED,
                package_hash="hash-base-v1",
                timestamp=25.0,
            )
        )
        st = compute_module_status("jaeger-base", graph=graph, ledger=ledger)
        assert st.health == HealthState.HEALTHY

        # Fresh PARTIAL -> DEGRADED
        ledger.append(
            _make_evidence(
                "ev-partial",
                module="jaeger-base",
                outcome=EvidenceOutcome.PARTIAL,
                package_hash="hash-base-v1",
                timestamp=30.0,
            )
        )
        st = compute_module_status("jaeger-base", graph=graph, ledger=ledger)
        assert st.health == HealthState.DEGRADED

        # Fresh FAIL -> FAILING
        ledger.append(
            _make_evidence(
                "ev-fail",
                module="jaeger-base",
                outcome=EvidenceOutcome.FAIL,
                package_hash="hash-base-v1",
                timestamp=40.0,
            )
        )
        st = compute_module_status("jaeger-base", graph=graph, ledger=ledger)
        assert st.health == HealthState.FAILING

        # Fresh ERROR -> FAILING
        ledger.append(
            _make_evidence(
                "ev-err",
                module="jaeger-base",
                outcome=EvidenceOutcome.ERROR,
                package_hash="hash-base-v1",
                timestamp=50.0,
            )
        )
        st = compute_module_status("jaeger-base", graph=graph, ledger=ledger)
        assert st.health == HealthState.FAILING

        # Changed package hash -> STALE (and stale evidence does not grant higher maturity)
        stale = compute_module_status(
            "jaeger-base",
            graph=graph,
            ledger=ledger,
            current_hashes={"jaeger-base": "hash-base-v2"},
        )
        assert stale.health == HealthState.STALE
        assert stale.maturity == MaturityLevel.IMPLEMENTED
        assert any("package hash drift" in r for r in stale.reasons)


def test_failing_dependency_degrades_direct_and_transitive_dependents(tmp_path: Path) -> None:
    graph = _make_chain_graph()
    with EvidenceLedger(tmp_path / "status.sqlite3") as ledger:
        ev_base = _make_evidence(
            "ev-base-fail",
            module="jaeger-base",
            outcome=EvidenceOutcome.FAIL,
            package_hash="hash-base-v1",
            timestamp=100.0,
        )
        ev_mid = _make_evidence(
            "ev-mid-pass",
            module="jaeger-mid",
            outcome=EvidenceOutcome.PASS,
            package_hash="hash-mid-v1",
            timestamp=101.0,
        )
        ev_app = _make_evidence(
            "ev-app-pass",
            module="jaeger-app",
            outcome=EvidenceOutcome.PASS,
            package_hash="hash-app-v1",
            timestamp=102.0,
        )
        ledger.append(ev_base)
        ledger.append(ev_mid)
        ledger.append(ev_app)

        statuses = compute_all_statuses(graph=graph, ledger=ledger, now=200.0)
        assert statuses["jaeger-base"].health == HealthState.FAILING
        assert statuses["jaeger-base"].degraded_by == ()

        mid = statuses["jaeger-mid"]
        assert mid.health == HealthState.DEGRADED
        assert mid.degraded_by == ("jaeger-base",)
        assert "degraded by failing dependency: jaeger-base" in mid.reasons
        assert mid.evidence_ids == (ev_mid.evidence_id, ev_base.evidence_id)

        app = statuses["jaeger-app"]
        assert app.health == HealthState.DEGRADED
        assert app.degraded_by == ("jaeger-base",)
        assert "degraded by failing dependency: jaeger-base" in app.reasons
        assert app.evidence_ids == (ev_app.evidence_id, ev_base.evidence_id)

        # Single-module lookup matches compute_all_statuses dependency propagation.
        single_app = compute_module_status("jaeger-app", graph=graph, ledger=ledger, now=200.0)
        assert single_app == app

        # Disabled / not_installed dependents are NOT overridden to DEGRADED.
        disabled_statuses = compute_all_statuses(
            graph=graph,
            ledger=ledger,
            disabled_modules=("jaeger-mid",),
            not_installed_modules=("jaeger-app",),
            now=200.0,
        )
        assert disabled_statuses["jaeger-mid"].health == HealthState.DISABLED
        assert disabled_statuses["jaeger-app"].health == HealthState.NOT_INSTALLED


def test_maturity_ladder_and_non_passing_or_stale_evidence_do_not_promote(tmp_path: Path) -> None:
    graph = _make_chain_graph()
    with EvidenceLedger(tmp_path / "status.sqlite3") as ledger:
        # Baseline: IMPLEMENTED
        assert (
            compute_module_status("jaeger-base", graph=graph, ledger=ledger).maturity
            == MaturityLevel.IMPLEMENTED
        )

        # Partial / failing / stale high-tier evidence must NOT raise maturity.
        ledger.append(
            _make_evidence(
                "ev-fail-owner",
                module="jaeger-base",
                kind=EvidenceKind.READINESS_RECEIPT,
                outcome=EvidenceOutcome.FAIL,
                package_hash="hash-base-v1",
                timestamp=10.0,
                details={"evidence_tier": "owner_acceptance"},
            )
        )
        ledger.append(
            _make_evidence(
                "ev-partial-live",
                module="jaeger-base",
                kind=EvidenceKind.TURN_VERIFICATION_RECEIPT,
                outcome=EvidenceOutcome.PARTIAL,
                package_hash="hash-base-v1",
                timestamp=11.0,
            )
        )
        ledger.append(
            _make_evidence(
                "ev-stale-owner",
                module="jaeger-base",
                kind=EvidenceKind.READINESS_RECEIPT,
                outcome=EvidenceOutcome.PASS,
                package_hash="old-hash",
                timestamp=12.0,
                details={"evidence_tier": "owner_acceptance"},
            )
        )
        assert (
            compute_module_status("jaeger-base", graph=graph, ledger=ledger).maturity
            == MaturityLevel.IMPLEMENTED
        )

        # 1. UNIT_TESTED via package_test_result
        ledger.append(
            _make_evidence(
                "ev-unit",
                module="jaeger-base",
                kind=EvidenceKind.PACKAGE_TEST_RESULT,
                outcome=EvidenceOutcome.PASS,
                package_hash="hash-base-v1",
                timestamp=20.0,
            )
        )
        assert (
            compute_module_status("jaeger-base", graph=graph, ledger=ledger).maturity
            == MaturityLevel.UNIT_TESTED
        )

        # 2. INTEGRATION_TESTED via assignment_result
        ledger.append(
            _make_evidence(
                "ev-int",
                module="jaeger-base",
                kind=EvidenceKind.ASSIGNMENT_RESULT,
                outcome=EvidenceOutcome.PASS,
                package_hash="hash-base-v1",
                timestamp=30.0,
            )
        )
        assert (
            compute_module_status("jaeger-base", graph=graph, ledger=ledger).maturity
            == MaturityLevel.INTEGRATION_TESTED
        )

        # 3. LIVE_VERIFIED via turn_verification_receipt
        ledger.append(
            _make_evidence(
                "ev-live",
                module="jaeger-base",
                kind=EvidenceKind.TURN_VERIFICATION_RECEIPT,
                outcome=EvidenceOutcome.PASS,
                package_hash="hash-base-v1",
                timestamp=40.0,
            )
        )
        assert (
            compute_module_status("jaeger-base", graph=graph, ledger=ledger).maturity
            == MaturityLevel.LIVE_VERIFIED
        )

        # 4. SUSTAINED_PROVEN via owner_acceptance evidence_tier
        ledger.append(
            _make_evidence(
                "ev-sustained",
                module="jaeger-base",
                kind=EvidenceKind.REGISTRY_RECEIPT,
                outcome=EvidenceOutcome.PASS,
                package_hash="hash-base-v1",
                timestamp=50.0,
                details={"evidence_tier": "owner_acceptance"},
            )
        )
        assert (
            compute_module_status("jaeger-base", graph=graph, ledger=ledger).maturity
            == MaturityLevel.SUSTAINED_PROVEN
        )

        # Registry receipt tiers on a fresh module (jaeger-mid)
        ledger.append(
            _make_evidence(
                "ev-reg-unit",
                module="jaeger-mid",
                kind=EvidenceKind.REGISTRY_RECEIPT,
                outcome=EvidenceOutcome.PASS,
                package_hash="hash-mid-v1",
                timestamp=10.0,
                details={"evidence_tier": "synthetic_fixture"},
            )
        )
        assert (
            compute_module_status("jaeger-mid", graph=graph, ledger=ledger).maturity
            == MaturityLevel.UNIT_TESTED
        )

        ledger.append(
            _make_evidence(
                "ev-reg-int",
                module="jaeger-mid",
                kind=EvidenceKind.REGISTRY_RECEIPT,
                outcome=EvidenceOutcome.PASS,
                package_hash="hash-mid-v1",
                timestamp=20.0,
                details={"evidence_tier": "gateway_api_integration"},
            )
        )
        assert (
            compute_module_status("jaeger-mid", graph=graph, ledger=ledger).maturity
            == MaturityLevel.INTEGRATION_TESTED
        )

        ledger.append(
            _make_evidence(
                "ev-reg-live",
                module="jaeger-mid",
                kind=EvidenceKind.REGISTRY_RECEIPT,
                outcome=EvidenceOutcome.PASS,
                package_hash="hash-mid-v1",
                timestamp=30.0,
                details={"evidence_tier": "production_verification"},
            )
        )
        assert (
            compute_module_status("jaeger-mid", graph=graph, ledger=ledger).maturity
            == MaturityLevel.LIVE_VERIFIED
        )
