"""Tests for StatusEventIngestor (event-bus replay, live subscribe, receipt validation, receipt files)."""

from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable, Mapping

import pytest

from jaeger_contracts import (
    EventBusPort,
    EventEnvelope,
    EvidenceKind,
    EvidenceOutcome,
    HealthState,
    MaturityLevel,
    ModuleNode,
)
from jaeger_status import (
    EvidenceLedger,
    ModuleGraph,
    StatusEventIngestor,
    compute_module_status,
    find_repo_root,
)
from jaeger_status.ingestion import _extract_receipt_ref


class FakeEventBus:
    """Lightweight in-test EventBusPort implementation with durable history."""

    def __init__(self, *, name: str = "fake-bus") -> None:
        self._name = name
        self._seq: dict[str, int] = defaultdict(int)
        self._history: dict[str, list[EventEnvelope]] = defaultdict(list)
        self._subs: dict[str, list[Callable[[EventEnvelope], None]]] = defaultdict(list)

    @property
    def name(self) -> str:
        return self._name

    def publish(
        self,
        event_type: str,
        payload: Mapping[str, Any],
        *,
        session_id: str = "default",
        durable: bool = True,
    ) -> EventEnvelope:
        self._seq[session_id] += 1
        envelope = EventEnvelope(
            seq=self._seq[session_id],
            event_type=event_type,
            payload=dict(payload),
            session_id=session_id,
            durable=durable,
        )
        if durable:
            self._history[session_id].append(envelope)
        for handler in list(self._subs.get(event_type, ())) + list(self._subs.get("*", ())):
            handler(envelope)
        return envelope

    def subscribe(
        self,
        event_type: str,
        handler: Callable[[EventEnvelope], None],
        *,
        skip_on_replay: bool = False,
    ) -> Callable[[], None]:
        del skip_on_replay
        self._subs[event_type].append(handler)

        def unsubscribe() -> None:
            if handler in self._subs[event_type]:
                self._subs[event_type].remove(handler)

        return unsubscribe

    def history(self, session_id: str = "default", *, since_seq: int = 0) -> list[EventEnvelope]:
        return [ev for ev in self._history.get(session_id, ()) if ev.seq > since_seq]


def _make_graph() -> ModuleGraph:
    return ModuleGraph(
        (
            ModuleNode(
                name="jaeger-contracts",
                folder="packages/jaeger-contracts",
                content_hash="hash-contracts-v1",
            ),
            ModuleNode(
                name="jaeger-status",
                folder="packages/jaeger-status",
                dependencies=("jaeger-contracts",),
                content_hash="hash-status-v1",
            ),
            ModuleNode(
                name="jaeger-loop",
                folder="packages/jaeger-loop",
                dependencies=("jaeger-contracts",),
                content_hash="hash-loop-v1",
            ),
            ModuleNode(
                name="jaeger-gateway",
                folder="packages/jaeger-gateway",
                dependencies=("jaeger-contracts", "jaeger-loop"),
                content_hash="hash-gateway-v1",
            ),
        )
    )


def test_jaeger_status_src_never_imports_jaeger_events() -> None:
    src_root = Path(__file__).resolve().parents[1] / "src" / "jaeger_status"
    for py_file in src_root.rglob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith("jaeger_events"), py_file
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                assert not mod.startswith("jaeger_events"), py_file


def test_all_six_event_sources_ingest_valid_evidence() -> None:
    graph = _make_graph()
    with EvidenceLedger(":memory:") as ledger:
        ingestor = StatusEventIngestor(
            graph=graph,
            ledger=ledger,
            commit_sha="deadbeef",
            default_producer="status-ingestor",
        )

        # 1. Assignment results
        ev_assign = ingestor.ingest_event(
            "assignment.result",
            {
                "module": "jaeger-status",
                "outcome": "completed",
                "receipt_ref": "assign-rcpt-001",
                "producer": "worker-alpha",
            },
            timestamp=1001.0,
        )
        assert len(ev_assign) == 1
        assert ev_assign[0].kind == EvidenceKind.ASSIGNMENT_RESULT
        assert ev_assign[0].outcome == EvidenceOutcome.PASS
        assert ev_assign[0].receipt_ref == "assign-rcpt-001"
        assert ev_assign[0].package_hash == "hash-status-v1"
        assert ev_assign[0].commit_sha == "deadbeef"
        assert ev_assign[0].producer == "worker-alpha"

        ev_sub_fail = ingestor.ingest_event(
            "subagent.failed",
            {
                "modules": ["jaeger-loop"],
                "verification": {"passed": False, "command": "pytest -q", "exit_code": 1},
            },
            timestamp=1002.0,
        )
        assert len(ev_sub_fail) == 1
        assert ev_sub_fail[0].kind == EvidenceKind.ASSIGNMENT_RESULT
        assert ev_sub_fail[0].outcome == EvidenceOutcome.FAIL
        assert ev_sub_fail[0].receipt_ref.startswith("verification:")

        # 2. Task board results
        ev_board = ingestor.ingest_event(
            "board.settled",
            {
                "paths": ["packages/jaeger-gateway/src/jaeger_gateway/server.py"],
                "status": "ok",
                "artifact_path": "artifacts/board-42.json",
            },
            timestamp=1003.0,
        )
        assert len(ev_board) == 1
        assert ev_board[0].module == "jaeger-gateway"
        assert ev_board[0].kind == EvidenceKind.TASK_BOARD_RESULT
        assert ev_board[0].outcome == EvidenceOutcome.PASS
        assert ev_board[0].receipt_ref == "artifacts/board-42.json"

        # 3. Turn verification receipts
        ev_turn = ingestor.ingest_event(
            "turn.verification_receipt",
            {
                "package": "jaeger-loop",
                "verdict": "passed",
                "verification_receipt": "turn-rcpt-77",
            },
            timestamp=1004.0,
        )
        assert len(ev_turn) == 1
        assert ev_turn[0].kind == EvidenceKind.TURN_VERIFICATION_RECEIPT
        assert ev_turn[0].outcome == EvidenceOutcome.PASS
        assert ev_turn[0].receipt_ref == "turn-rcpt-77"

        # 4. Self-repair events (completed + rolled_back default FAIL)
        ev_repair_ok = ingestor.ingest_event(
            "self_repair.completed",
            {
                "module": "jaeger-status",
                "status": "success",
                "repair_id": "repair-101",
            },
            timestamp=1005.0,
        )
        assert len(ev_repair_ok) == 1
        assert ev_repair_ok[0].kind == EvidenceKind.SELF_REPAIR_EVENT
        assert ev_repair_ok[0].outcome == EvidenceOutcome.PASS
        assert ev_repair_ok[0].receipt_ref == "repair-101"

        ev_repair_rb = ingestor.ingest_event(
            "self_repair.rolled_back",
            {
                "module": "jaeger-status",
                "plan_path": "plans/repair-102.json",
            },
            timestamp=1006.0,
        )
        assert len(ev_repair_rb) == 1
        assert ev_repair_rb[0].kind == EvidenceKind.SELF_REPAIR_EVENT
        assert ev_repair_rb[0].outcome == EvidenceOutcome.FAIL
        assert ev_repair_rb[0].receipt_ref == "plans/repair-102.json"

        # 5. Readiness receipts
        ev_ready = ingestor.ingest_event(
            "readiness.receipt",
            {
                "packages": ["jaeger-gateway", "jaeger-contracts"],
                "status": "healthy",
                "checks": [{"name": "healthz", "ok": True}],
            },
            timestamp=1007.0,
        )
        assert len(ev_ready) == 2
        assert {e.module for e in ev_ready} == {"jaeger-gateway", "jaeger-contracts"}
        assert all(e.kind == EvidenceKind.READINESS_RECEIPT for e in ev_ready)
        assert all(e.outcome == EvidenceOutcome.PASS for e in ev_ready)
        assert all(e.receipt_ref.startswith("readiness:checks:") for e in ev_ready)

        # 6. Per-package test results (PASS, FAIL, SKIPPED)
        ev_test_pass = ingestor.ingest_event(
            "package.test_result",
            {
                "module": "jaeger-contracts",
                "command": "pytest packages/jaeger-contracts/tests",
                "passed": 12,
                "failed": 0,
                "errors": 0,
                "exit_code": 0,
            },
            timestamp=1008.0,
        )
        assert len(ev_test_pass) == 1
        assert ev_test_pass[0].kind == EvidenceKind.PACKAGE_TEST_RESULT
        assert ev_test_pass[0].outcome == EvidenceOutcome.PASS
        assert ev_test_pass[0].receipt_ref == "pytest packages/jaeger-contracts/tests"

        ev_test_fail = ingestor.ingest_event(
            "tests.package_result",
            {
                "module": "jaeger-status",
                "receipt_id": "pytest-run-99",
                "passed": 5,
                "failed": 1,
                "errors": 0,
                "exit_code": 1,
            },
            timestamp=1009.0,
        )
        assert len(ev_test_fail) == 1
        assert ev_test_fail[0].outcome == EvidenceOutcome.FAIL

        ev_test_skip = ingestor.ingest_event(
            "package.test_result",
            {
                "module": "jaeger-loop",
                "receipt_ref": "pytest-skip-1",
                "passed": 0,
                "skipped": 4,
                "failed": 0,
                "errors": 0,
                "exit_code": 0,
            },
            timestamp=1010.0,
        )
        assert len(ev_test_skip) == 1
        assert ev_test_skip[0].outcome == EvidenceOutcome.SKIPPED

        assert ledger.count() == 11


@pytest.mark.parametrize(
    ("event_type", "payload"),
    [
        # Bare prose claims with no receipt
        ("assignment.result", {"module": "jaeger-status", "summary": "all done", "verdict": "completed"}),
        ("assignment.wake", {"module": "jaeger-status", "status": "ok", "verification": {}}),
        ("subagent.completed", {"module": "jaeger-status", "verification": {"passed": True}}),
        ("subagent.report", {"module": "jaeger-status", "summary": "looks good", "ok": True}),
        ("board.settled", {"module": "jaeger-status", "summary": "board settled", "verdict": "completed"}),
        ("task_board.result", {"module": "jaeger-status", "outcome": "pass"}),
        ("chat.turn_completed", {"module": "jaeger-status", "summary": "done", "status": "completed"}),
        ("turn.verification_receipt", {"module": "jaeger-status", "verification": {"checks": []}}),
        ("loop.turn.verification_receipt", {"module": "jaeger-status", "receipt_ref": "   "}),
        # Self-repair without repair_id / receipt / plan_path
        ("self_repair.completed", {"module": "jaeger-status", "status": "completed", "summary": "fixed"}),
        ("self_repair.rolled_back", {"module": "jaeger-status", "reason": "reverted"}),
        # Readiness without receipt or non-empty checks
        ("readiness.receipt", {"module": "jaeger-status", "status": "healthy", "checks": []}),
        ("readiness.receipt", {"module": "jaeger-status", "status": "healthy"}),
        # Package test result missing command/receipt or missing numeric counts
        ("package.test_result", {"module": "jaeger-status", "passed": 10, "failed": 0, "exit_code": 0}),
        ("package.test_result", {"module": "jaeger-status", "command": "pytest", "summary": "all passed"}),
        ("tests.package_result", {"module": "jaeger-status", "receipt_id": "r-1", "passed": True}),
        # Unknown event type
        ("chat.delta", {"module": "jaeger-status", "receipt_id": "r-1"}),
        # Valid receipt but no target modules
        ("assignment.result", {"receipt_id": "r-1", "outcome": "pass"}),
    ],
)
def test_claim_without_receipt_creates_zero_evidence(
    event_type: str,
    payload: dict[str, Any],
) -> None:
    graph = _make_graph()
    with EvidenceLedger(":memory:") as ledger:
        ingestor = StatusEventIngestor(graph=graph, ledger=ledger, commit_sha="abc123")
        inserted = ingestor.ingest_event(event_type, payload, timestamp=2000.0)
        assert inserted == ()
        assert ledger.count() == 0


def test_outcome_normalization_variants() -> None:
    graph = _make_graph()
    with EvidenceLedger(":memory:") as ledger:
        ingestor = StatusEventIngestor(graph=graph, ledger=ledger)
        cases = [
            ("pass", EvidenceOutcome.PASS),
            ("passed", EvidenceOutcome.PASS),
            ("ok", EvidenceOutcome.PASS),
            ("completed", EvidenceOutcome.PASS),
            ("success", EvidenceOutcome.PASS),
            ("healthy", EvidenceOutcome.PASS),
            ("partial", EvidenceOutcome.PARTIAL),
            ("degraded", EvidenceOutcome.PARTIAL),
            ("fail", EvidenceOutcome.FAIL),
            ("failed", EvidenceOutcome.FAIL),
            ("rolled_back", EvidenceOutcome.FAIL),
            ("unhealthy", EvidenceOutcome.FAIL),
            ("error", EvidenceOutcome.ERROR),
            ("crashed", EvidenceOutcome.ERROR),
            ("timeout", EvidenceOutcome.ERROR),
            ("skipped", EvidenceOutcome.SKIPPED),
        ]
        for idx, (raw, expected) in enumerate(cases, start=1):
            inserted = ingestor.ingest_event(
                "assignment.result",
                {"module": "jaeger-status", "outcome": raw, "receipt_id": f"rcpt-{idx}"},
                timestamp=3000.0 + idx,
            )
            assert len(inserted) == 1
            assert inserted[0].outcome == expected


def test_replay_cursor_resume_and_idempotency() -> None:
    graph = _make_graph()
    bus = FakeEventBus()
    assert isinstance(bus, EventBusPort)

    bus.publish(
        "assignment.result",
        {"module": "jaeger-status", "outcome": "pass", "receipt_id": "r-1"},
        session_id="sess-a",
    )
    bus.publish(
        "assignment.result",
        {"module": "jaeger-status", "summary": "unverified claim"},
        session_id="sess-a",
    )
    bus.publish(
        "package.test_result",
        {"module": "jaeger-contracts", "command": "pytest", "passed": 5, "failed": 0, "exit_code": 0},
        session_id="sess-a",
    )

    with EvidenceLedger(":memory:") as ledger:
        ingestor = StatusEventIngestor(graph=graph, ledger=ledger, commit_sha="c1")

        first = ingestor.replay_from_bus(bus, bus_id="main", session_id="sess-a")
        assert first == 2
        assert ledger.count() == 2
        assert ledger.get_cursor("main", "sess-a") == 3

        # Replaying the exact same bus again is 100% idempotent
        second = ingestor.replay_from_bus(bus, bus_id="main", session_id="sess-a")
        assert second == 0
        assert ledger.count() == 2
        assert ledger.get_cursor("main", "sess-a") == 3

        # Publish a new event after cursor -> only the new event is ingested
        bus.publish(
            "readiness.receipt",
            {"module": "jaeger-gateway", "status": "healthy", "receipt_id": "ready-1"},
            session_id="sess-a",
        )
        third = ingestor.replay_from_bus(bus, bus_id="main", session_id="sess-a")
        assert third == 1
        assert ledger.count() == 3
        assert ledger.get_cursor("main", "sess-a") == 4


def test_attach_replays_history_then_ingests_live_events() -> None:
    graph = _make_graph()
    bus = FakeEventBus()

    # Pre-attach durable history
    bus.publish(
        "turn.verification_receipt",
        {"module": "jaeger-loop", "outcome": "pass", "receipt_id": "turn-1"},
        session_id="default",
    )
    bus.publish(
        "self_repair.completed",
        {"module": "jaeger-status", "outcome": "pass", "repair_id": "rep-1"},
        session_id="ops",
    )

    with EvidenceLedger(":memory:") as ledger:
        ingestor = StatusEventIngestor(graph=graph, ledger=ledger, commit_sha="c2")
        unsubscribe = ingestor.attach(bus, bus_id="bus-1", session_ids=("default", "ops"))

        assert ledger.count() == 2
        assert ledger.get_cursor("bus-1", "default") == 1
        assert ledger.get_cursor("bus-1", "ops") == 1

        # Live event published after attach
        bus.publish(
            "board.settled",
            {"touched_files": ["packages/jaeger-gateway/src/app.py"], "verdict": "ok", "receipt_ref": "board-9"},
            session_id="default",
        )
        assert ledger.count() == 3
        assert ledger.get_cursor("bus-1", "default") == 2

        # Unverified live claim advances cursor but inserts 0 rows
        bus.publish(
            "chat.turn_completed",
            {"module": "jaeger-gateway", "summary": "all good"},
            session_id="default",
        )
        assert ledger.count() == 3
        assert ledger.get_cursor("bus-1", "default") == 3

        # Unsubscribe stops live ingestion
        unsubscribe()
        bus.publish(
            "readiness.receipt",
            {"module": "jaeger-gateway", "status": "healthy", "receipt_id": "ready-after-unsub"},
            session_id="default",
        )
        assert ledger.count() == 3
        assert ledger.get_cursor("bus-1", "default") == 3

        # Re-attaching replays the missed event
        unsub2 = ingestor.attach(bus, bus_id="bus-1", session_ids=("default",))
        try:
            assert ledger.count() == 4
            assert ledger.get_cursor("bus-1", "default") == 4
        finally:
            unsub2()


def test_attach_with_real_jaeger_events_bus_if_available() -> None:
    jaeger_events = pytest.importorskip("jaeger_events")
    bus = jaeger_events.EventBus(name="real-test-bus")
    graph = _make_graph()

    bus.publish(
        "assignment.result",
        {"module": "jaeger-status", "outcome": "pass", "receipt_ref": "real-bus-1"},
        session_id="s1",
    )

    with EvidenceLedger(":memory:") as ledger:
        ingestor = StatusEventIngestor(graph=graph, ledger=ledger, commit_sha="realsha")
        unsub = ingestor.attach(bus, bus_id="real", session_ids=("s1",))
        try:
            assert ledger.count() == 1
            assert ledger.get_cursor("real", "s1") == 1

            bus.publish(
                "package.test_result",
                {"module": "jaeger-contracts", "command": "pytest", "passed": 3, "failed": 0, "exit_code": 0},
                session_id="s1",
            )
            assert ledger.count() == 2
            assert ledger.get_cursor("real", "s1") == 2

            # Replay again is idempotent
            assert ingestor.replay_from_bus(bus, bus_id="real", session_id="s1") == 0
            assert ledger.count() == 2
        finally:
            unsub()


def test_ingest_real_repo_receipt_files() -> None:
    repo_root = find_repo_root()
    receipts_dir = repo_root / "docs" / "evidence" / "receipts"
    wave3_path = receipts_dir / "rcpt_wave3_isolated_runtime_qualification.json"
    skill_path = receipts_dir / "rcpt_conversational_skill_activation.json"

    assert wave3_path.is_file()
    assert skill_path.is_file()

    graph = _make_graph()
    with EvidenceLedger(":memory:") as ledger:
        ingestor = StatusEventIngestor(graph=graph, ledger=ledger)

        wave3_ev = ingestor.ingest_receipt_file(
            wave3_path,
            modules=("jaeger-gateway",),
        )
        assert len(wave3_ev) == 1
        rec1 = wave3_ev[0]
        assert rec1.kind == EvidenceKind.REGISTRY_RECEIPT
        assert rec1.outcome == EvidenceOutcome.PASS
        assert rec1.receipt_ref == "rcpt_wave3_isolated_runtime_qualification"
        assert rec1.commit_sha == "8ac9755c5232fec5ff1306159436503d17e0f63c"
        assert rec1.details["evidence_tier"] == "gateway_api_integration"
        assert rec1.package_hash == ""

        status_gateway = compute_module_status(
            "jaeger-gateway",
            graph=graph,
            ledger=ledger,
            current_hashes={"jaeger-gateway": "hash-gateway-v1"},
        )
        assert status_gateway.health == HealthState.STALE
        assert status_gateway.maturity == MaturityLevel.IMPLEMENTED

        # Idempotent re-ingest of the same receipt file
        assert ingestor.ingest_receipt_file(wave3_path, modules=("jaeger-gateway",)) == ()

        skill_ev = ingestor.ingest_receipt_file(
            skill_path,
            modules=("jaeger-loop",),
        )
        assert len(skill_ev) == 1
        rec2 = skill_ev[0]
        assert rec2.kind == EvidenceKind.REGISTRY_RECEIPT
        assert rec2.outcome == EvidenceOutcome.PARTIAL
        assert rec2.receipt_ref == "rcpt_conversational_skill_activation"
        assert rec2.commit_sha == "042e7ff76d0bea3ec13c2da6f5e45b0fc056cf66"
        assert rec2.details["evidence_tier"] == "conversational_model_execution"

        assert rec2.package_hash == ""
        status_loop = compute_module_status(
            "jaeger-loop",
            graph=graph,
            ledger=ledger,
            current_hashes={"jaeger-loop": "hash-loop-v1"},
        )
        assert status_loop.health == HealthState.STALE

        # Explicit commit_sha override works
        override_ev = ingestor.ingest_receipt_file(
            wave3_path,
            modules=("jaeger-status",),
            commit_sha="override-sha",
        )
        assert len(override_ev) == 1
        assert override_ev[0].commit_sha == "override-sha"


def test_extract_receipt_ref_helper_edge_cases() -> None:
    assert _extract_receipt_ref("assignment.result", {"verification": {"checks": [{"ok": True}]}}) is not None
    assert _extract_receipt_ref("assignment.result", {"verification": {"ok": True, "evidence": "log.txt"}}) is not None
    assert _extract_receipt_ref("assignment.result", {"verification": {"ok": True}}) is None
    assert _extract_receipt_ref("turn.verification_receipt", {"verification_receipt": {"receipt_id": "v-1"}}) == "v-1"
    assert _extract_receipt_ref("unknown.event", {"receipt_id": "r-1"}) is None


def test_provider_quota_error_does_not_degrade_module(tmp_path: Path) -> None:
    """Antigravity subscription / provider quota errors must not mark modules failing or degraded."""
    from jaeger_contracts import EventEnvelope, HealthState
    from jaeger_status.evaluator import compute_module_status
    from jaeger_status.graph import ModuleGraph
    from jaeger_status.ingestion import StatusEventIngestor
    from jaeger_status.ledger import EvidenceLedger

    repo_root = Path(__file__).resolve().parents[3]
    graph = ModuleGraph.from_repo(repo_root)
    ledger = EvidenceLedger(db_path=tmp_path / "status.sqlite3")
    try:
        ingestor = StatusEventIngestor(ledger=ledger, graph=graph, commit_sha="deadbeef")
        pass_ev = EventEnvelope(
            event_type="package.test_result",
            session_id="s1",
            seq=1,
            payload={
                "module": "jaeger-gateway",
                "command": "pytest packages/jaeger-gateway/tests",
                "passed": 10,
                "failed": 0,
                "exit_code": 0,
                "package_hash": graph.compute_package_hash("jaeger-gateway"),
            },
        )
        assert len(ingestor.ingest_envelope(pass_ev)) == 1

        quota_ev = EventEnvelope(
            event_type="subagent.failed",
            session_id="s1",
            seq=2,
            payload={
                "module": "jaeger-gateway",
                "assignment_id": "asgn_quota_1",
                "error": "RuntimeError: Antigravity subscription error: Individual quota reached. Please upgrade your subscription to increase your limits.",
            },
        )
        assert ingestor.ingest_envelope(quota_ev) == ()

        status = compute_module_status("jaeger-gateway", graph=graph, ledger=ledger)
        assert status.health == HealthState.HEALTHY
    finally:
        ledger.close()
