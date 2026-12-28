"""Comprehensive tests for ModuleStatusService (Piece 5 query engine)."""

from __future__ import annotations

import ast
from pathlib import Path

from jaeger_contracts import (
    Evidence,
    EvidenceKind,
    EvidenceOutcome,
    HealthState,
    MaturityLevel,
    ModuleNode,
    ModuleStatusPort,
)
from jaeger_status import (
    DEFAULT_TOOL_MODULE_PREFIXES,
    OWNER_APPROVAL_MODULES,
    EvidenceLedger,
    ModuleGraph,
    ModuleStatusService,
    learning_gaps_to_failure_records,
)


def _make_evidence(
    evidence_id: str,
    module: str,
    *,
    outcome: EvidenceOutcome = EvidenceOutcome.PASS,
    kind: EvidenceKind = EvidenceKind.PACKAGE_TEST_RESULT,
    package_hash: str = "hash_v1",
    timestamp: float = 1000.0,
) -> Evidence:
    return Evidence(
        evidence_id=evidence_id,
        module=module,
        kind=kind,
        source="pytest",
        outcome=outcome,
        commit_sha="abc1234",
        package_hash=package_hash,
        timestamp=timestamp,
        producer="test_queries",
    )


def _build_synthetic_graph() -> ModuleGraph:
    """Create a small deterministic graph with protected, core, integration, and optional nodes.

    Dependency topology:
      jaeger-contracts <- jaeger-authority <- jaeger-loop <- jaeger-gateway
      jaeger-contracts <- jaeger-status
      jaeger-contracts <- jaeger-finance
      jaeger-contracts <- jaeger-browser
      jaeger-contracts <- jaeger-travel
      jaeger-contracts <- jaeger-worldview (optional_addon)
    """
    nodes = (
        ModuleNode(
            name="jaeger-contracts",
            folder="packages/jaeger-contracts",
            category="core_agent",
            python_package="jaeger_contracts",
            dependencies=(),
            dependents=(
                "jaeger-authority",
                "jaeger-browser",
                "jaeger-finance",
                "jaeger-status",
                "jaeger-travel",
                "jaeger-worldview",
            ),
            content_hash="hash_contracts",
        ),
        ModuleNode(
            name="jaeger-authority",
            folder="packages/jaeger-authority",
            category="core_plumbing",
            python_package="jaeger_authority",
            dependencies=("jaeger-contracts",),
            dependents=("jaeger-loop",),
            content_hash="hash_authority",
        ),
        ModuleNode(
            name="jaeger-loop",
            folder="packages/jaeger-loop",
            category="core_agent",
            python_package="jaeger_loop",
            dependencies=("jaeger-authority",),
            dependents=("jaeger-gateway",),
            content_hash="hash_loop",
        ),
        ModuleNode(
            name="jaeger-gateway",
            folder="packages/jaeger-gateway",
            category="core_plumbing",
            python_package="jaeger_gateway",
            dependencies=("jaeger-loop",),
            dependents=(),
            content_hash="hash_gateway",
        ),
        ModuleNode(
            name="jaeger-status",
            folder="packages/jaeger-status",
            category="core_plumbing",
            python_package="jaeger_status",
            dependencies=("jaeger-contracts",),
            dependents=(),
            content_hash="hash_status",
        ),
        ModuleNode(
            name="jaeger-finance",
            folder="packages/jaeger-finance",
            category="integration",
            python_package="jaeger_finance",
            dependencies=("jaeger-contracts",),
            dependents=(),
            content_hash="hash_finance",
        ),
        ModuleNode(
            name="jaeger-browser",
            folder="packages/jaeger-browser",
            category="integration",
            python_package="jaeger_browser",
            dependencies=("jaeger-contracts",),
            dependents=(),
            content_hash="hash_browser",
        ),
        ModuleNode(
            name="jaeger-travel",
            folder="packages/jaeger-travel",
            category="integration",
            python_package="jaeger_travel",
            dependencies=("jaeger-contracts",),
            dependents=(),
            content_hash="hash_travel",
        ),
        ModuleNode(
            name="jaeger-worldview",
            folder="packages/jaeger-worldview",
            category="optional_addon",
            python_package="jaeger_worldview",
            dependencies=("jaeger-contracts",),
            dependents=(),
            content_hash="hash_worldview",
        ),
    )
    return ModuleGraph(nodes)


def test_service_implements_port_and_omits_set_status() -> None:
    graph = _build_synthetic_graph()
    with EvidenceLedger(":memory:") as ledger:
        svc = ModuleStatusService(graph=graph, ledger=ledger)
        assert isinstance(svc, ModuleStatusPort)
        assert svc.name == "jaeger-status"
        assert not hasattr(svc, "set_status")
        assert svc.get_node("jaeger-loop") is not None
        assert svc.get_node("jaeger-nonexistent") is None
        assert len(svc.list_nodes()) == len(graph.list_nodes())


def test_status_answer_single_unknown_and_all() -> None:
    graph = _build_synthetic_graph()
    with EvidenceLedger(":memory:") as ledger:
        svc = ModuleStatusService(graph=graph, ledger=ledger)
        assert svc.record_evidence(
            _make_evidence(
                "ev_fin_pass",
                "jaeger-finance",
                outcome=EvidenceOutcome.PASS,
                package_hash="hash_finance",
                timestamp=2000.0,
            )
        )

        # Single known module
        fin = svc.status_answer("jaeger-finance")
        assert len(fin) == 1
        assert fin[0].module == "jaeger-finance"
        assert fin[0].health == HealthState.HEALTHY
        assert fin[0].maturity == MaturityLevel.UNIT_TESTED
        assert fin[0].evidence_ids == ("ev_fin_pass",)

        # Unknown module returns MISSING / UNKNOWN with explicit reason
        unknown = svc.status_answer("jaeger-does-not-exist")
        assert len(unknown) == 1
        assert unknown[0].module == "jaeger-does-not-exist"
        assert unknown[0].maturity == MaturityLevel.MISSING
        assert unknown[0].health == HealthState.UNKNOWN
        assert unknown[0].reasons == ("module not in catalog",)
        assert unknown[0].evidence_ids == ()

        # All modules sorted by module name
        all_statuses = svc.status_answer()
        names = [st.module for st in all_statuses]
        assert names == sorted(names)
        assert len(all_statuses) == len(graph.list_nodes())


def test_plan_impact_direct_transitive_and_owner_approval() -> None:
    graph = _build_synthetic_graph()
    with EvidenceLedger(":memory:") as ledger:
        svc = ModuleStatusService(graph=graph, ledger=ledger)
        svc.record_evidence(
            _make_evidence("ev_auth", "jaeger-authority", package_hash="hash_authority")
        )
        svc.record_evidence(
            _make_evidence("ev_loop", "jaeger-loop", package_hash="hash_loop")
        )
        svc.record_evidence(
            _make_evidence("ev_gw", "jaeger-gateway", package_hash="hash_gateway")
        )
        svc.record_evidence(
            _make_evidence("ev_fin", "jaeger-finance", package_hash="hash_finance")
        )

        # Non-protected module: no owner approval required
        fin_impact = svc.plan_impact(["packages/jaeger-finance/src/jaeger_finance/core.py"])
        assert fin_impact.affected_modules == ("jaeger-finance",)
        assert fin_impact.transitive_dependents == ()
        assert fin_impact.requires_owner_approval is False
        assert fin_impact.approval_reasons == ()
        assert "ev_fin" in fin_impact.evidence_ids

        # Protected module with transitive dependents: jaeger-authority -> jaeger-loop -> jaeger-gateway
        auth_impact = svc.plan_impact(["packages/jaeger-authority/src/jaeger_authority/gate.py"])
        assert auth_impact.affected_modules == ("jaeger-authority",)
        assert auth_impact.transitive_dependents == ("jaeger-gateway", "jaeger-loop")
        assert auth_impact.requires_owner_approval is True
        assert any("jaeger-authority" in reason for reason in auth_impact.approval_reasons)
        assert set(auth_impact.evidence_ids) == {"ev_auth", "ev_loop", "ev_gw"}

        # Protected module jaeger-loop
        loop_impact = svc.plan_impact(["packages/jaeger-loop/src/jaeger_loop/engine.py"])
        assert loop_impact.requires_owner_approval is True
        assert any("jaeger-loop" in reason for reason in loop_impact.approval_reasons)
        assert loop_impact.transitive_dependents == ("jaeger-gateway",)

        # Protected module jaeger-status
        status_impact = svc.plan_impact(["packages/jaeger-status/src/jaeger_status/service.py"])
        assert status_impact.requires_owner_approval is True
        assert any("jaeger-status" in reason for reason in status_impact.approval_reasons)

        # Approval / policy path outside protected package still flags owner approval
        policy_impact = svc.plan_impact(["packages/jaeger-finance/src/jaeger_finance/approval_mode.py"])
        assert policy_impact.requires_owner_approval is True
        assert any("approval_mode" in reason for reason in policy_impact.approval_reasons)

        policy_impact2 = svc.plan_impact(["config/security_policy.yaml"])
        assert policy_impact2.requires_owner_approval is True
        assert any("policy" in reason for reason in policy_impact2.approval_reasons)


def test_learning_gaps_classification_ordering_and_failure_record_conversion() -> None:
    graph = _build_synthetic_graph()
    with EvidenceLedger(":memory:") as ledger:
        svc = ModuleStatusService(
            graph=graph,
            ledger=ledger,
            disabled_modules_provider=lambda: {"jaeger-travel"},
        )
        # Healthy: jaeger-contracts, jaeger-status
        svc.record_evidence(
            _make_evidence("ev_contracts", "jaeger-contracts", package_hash="hash_contracts")
        )
        svc.record_evidence(
            _make_evidence("ev_status", "jaeger-status", package_hash="hash_status")
        )
        # Failing: jaeger-authority -> also degrades jaeger-loop and jaeger-gateway
        svc.record_evidence(
            _make_evidence(
                "ev_auth_fail",
                "jaeger-authority",
                outcome=EvidenceOutcome.FAIL,
                package_hash="hash_authority",
            )
        )
        svc.record_evidence(
            _make_evidence("ev_loop_ok", "jaeger-loop", package_hash="hash_loop")
        )
        svc.record_evidence(
            _make_evidence("ev_gw_ok", "jaeger-gateway", package_hash="hash_gateway")
        )
        # Stale: jaeger-finance (hash mismatch)
        svc.record_evidence(
            _make_evidence("ev_fin_stale", "jaeger-finance", package_hash="old_hash")
        )
        # Unknown with no evidence: jaeger-browser (integration -> low gap), jaeger-worldview (optional_addon -> skipped)

        gaps = svc.learning_gaps()
        assert gaps == svc.learning_gaps()  # deterministic gap_ids and order

        by_mod = {g.module: g for g in gaps}
        assert by_mod["jaeger-authority"].severity == "high"
        assert by_mod["jaeger-authority"].kind == "failing_module"
        assert by_mod["jaeger-authority"].evidence_ids == ("ev_auth_fail",)
        assert by_mod["jaeger-authority"].proposal_only is True

        assert by_mod["jaeger-finance"].severity == "medium"
        assert by_mod["jaeger-finance"].kind == "stale_evidence"
        assert by_mod["jaeger-finance"].evidence_ids == ("ev_fin_stale",)

        assert by_mod["jaeger-loop"].severity == "medium"
        assert by_mod["jaeger-loop"].kind == "degraded_module"
        assert "ev_auth_fail" in by_mod["jaeger-loop"].evidence_ids

        assert by_mod["jaeger-browser"].severity == "low"
        assert by_mod["jaeger-browser"].kind == "missing_evidence"
        assert by_mod["jaeger-browser"].evidence_ids == ()

        # Healthy, disabled, and optional_addon unknown modules are omitted
        assert "jaeger-contracts" not in by_mod
        assert "jaeger-status" not in by_mod
        assert "jaeger-travel" not in by_mod
        assert "jaeger-worldview" not in by_mod

        # Severity ordering: high -> medium -> low
        severities = [g.severity for g in gaps]
        order = {"high": 0, "medium": 1, "low": 2}
        assert [order[s] for s in severities] == sorted(order[s] for s in severities)

        # Conversion helper produces FailureRecord.from_mapping-compatible dicts
        dicts = learning_gaps_to_failure_records(gaps)
        assert len(dicts) == len(gaps)
        for d, g in zip(dicts, gaps, strict=True):
            assert d["domain"] == g.module
            assert d["metadata"]["proposal_only"] is True
            assert d["metadata"]["gap_id"] == g.gap_id
            assert d["metadata"]["evidence_ids"] == list(g.evidence_ids)
            assert d["kind"] in ("unknown_tool_outcome", "unfulfilled_intent")


def test_repair_priorities_blast_radius_ranking_and_owner_approval() -> None:
    graph = _build_synthetic_graph()
    with EvidenceLedger(":memory:") as ledger:
        svc = ModuleStatusService(
            graph=graph,
            ledger=ledger,
            disabled_modules_provider=lambda: {"jaeger-travel"},
            not_installed_modules_provider=lambda: {"jaeger-worldview"},
        )
        # Failing with 2 transitive dependents (jaeger-loop, jaeger-gateway): score = 100 * (1 + 0.5*2) = 200.0
        svc.record_evidence(
            _make_evidence(
                "ev_auth_fail",
                "jaeger-authority",
                outcome=EvidenceOutcome.FAIL,
                package_hash="hash_authority",
            )
        )
        # Failing leaf (0 dependents): score = 100 * 1.0 = 100.0
        svc.record_evidence(
            _make_evidence(
                "ev_fin_fail",
                "jaeger-finance",
                outcome=EvidenceOutcome.FAIL,
                package_hash="hash_finance",
            )
        )
        # Degraded (jaeger-loop has 1 dependent: jaeger-gateway): score = 60 * 1.5 = 90.0
        svc.record_evidence(
            _make_evidence("ev_loop_ok", "jaeger-loop", package_hash="hash_loop")
        )
        # Degraded leaf (jaeger-gateway has 0 dependents): score = 60 * 1.0 = 60.0
        svc.record_evidence(
            _make_evidence("ev_gw_ok", "jaeger-gateway", package_hash="hash_gateway")
        )
        # Stale leaf (jaeger-status has 0 dependents): score = 30 * 1.0 = 30.0
        svc.record_evidence(
            _make_evidence("ev_status_stale", "jaeger-status", package_hash="old_hash")
        )
        # Healthy (jaeger-contracts): excluded
        svc.record_evidence(
            _make_evidence("ev_contracts_ok", "jaeger-contracts", package_hash="hash_contracts")
        )

        ledger_count_before = ledger.count()
        priorities = svc.repair_priorities()
        # Recommendation-only: ledger untouched
        assert ledger.count() == ledger_count_before

        mods = [p.module for p in priorities]
        assert mods == [
            "jaeger-authority",
            "jaeger-finance",
            "jaeger-loop",
            "jaeger-gateway",
            "jaeger-status",
        ]
        by_mod = {p.module: p for p in priorities}
        assert by_mod["jaeger-authority"].score == 200.0
        assert by_mod["jaeger-authority"].dependent_count == 2
        assert by_mod["jaeger-authority"].requires_owner_approval is True
        assert by_mod["jaeger-authority"].evidence_ids == ("ev_auth_fail",)

        assert by_mod["jaeger-finance"].score == 100.0
        assert by_mod["jaeger-finance"].requires_owner_approval is False

        assert by_mod["jaeger-loop"].score == 90.0
        assert by_mod["jaeger-loop"].requires_owner_approval is True

        assert by_mod["jaeger-status"].score == 30.0
        assert by_mod["jaeger-status"].requires_owner_approval is True
        assert "stale" in by_mod["jaeger-status"].recommended_action.lower()

        # Disabled, not_installed, healthy, and unknown are never prioritized
        for excluded in ("jaeger-contracts", "jaeger-travel", "jaeger-worldview", "jaeger-browser"):
            assert excluded not in by_mod


def test_tool_eligibility_all_health_states_and_mapping() -> None:
    graph = _build_synthetic_graph()
    with EvidenceLedger(":memory:") as ledger:
        svc = ModuleStatusService(
            graph=graph,
            ledger=ledger,
            disabled_modules_provider=lambda: {"jaeger-travel"},
            not_installed_modules_provider=lambda: {"jaeger-worldview"},
            tool_module_map={"custom_audit": "jaeger-status"},
        )
        # Healthy: jaeger-contracts, jaeger-status
        svc.record_evidence(
            _make_evidence("ev_status_ok", "jaeger-status", package_hash="hash_status")
        )
        # Failing: jaeger-finance
        svc.record_evidence(
            _make_evidence(
                "ev_fin_fail",
                "jaeger-finance",
                outcome=EvidenceOutcome.FAIL,
                package_hash="hash_finance",
            )
        )
        # Stale: jaeger-browser
        svc.record_evidence(
            _make_evidence("ev_browser_stale", "jaeger-browser", package_hash="stale_hash")
        )
        # Degraded: jaeger-loop (via failing jaeger-authority)
        svc.record_evidence(
            _make_evidence(
                "ev_auth_fail",
                "jaeger-authority",
                outcome=EvidenceOutcome.FAIL,
                package_hash="hash_authority",
            )
        )
        svc.record_evidence(
            _make_evidence("ev_loop_ok", "jaeger-loop", package_hash="hash_loop")
        )

        # Unmapped tool -> default allow
        unmapped = svc.tool_eligibility("completely_custom_tool")
        assert unmapped.eligible is True
        assert unmapped.module == ""
        assert unmapped.health == HealthState.UNKNOWN
        assert unmapped.reason == "unmapped tool; default allow"
        assert unmapped.evidence_ids == ()

        # Healthy via tool_module_map
        healthy = svc.tool_eligibility("custom_audit")
        assert healthy.eligible is True
        assert healthy.module == "jaeger-status"
        assert healthy.health == HealthState.HEALTHY
        assert healthy.evidence_ids == ("ev_status_ok",)

        # Healthy via prefix (module_status -> jaeger-status)
        prefixed_status = svc.tool_eligibility("module_status_report")
        assert prefixed_status.eligible is True
        assert prefixed_status.module == "jaeger-status"

        # Stale -> eligible
        stale = svc.tool_eligibility("browser_navigate")
        assert stale.eligible is True
        assert stale.module == "jaeger-browser"
        assert stale.health == HealthState.STALE
        assert stale.evidence_ids == ("ev_browser_stale",)

        # Degraded -> eligible
        degraded = svc.tool_eligibility("run_turn", module="jaeger-loop")
        assert degraded.eligible is True
        assert degraded.module == "jaeger-loop"
        assert degraded.health == HealthState.DEGRADED
        assert "ev_auth_fail" in degraded.evidence_ids

        # Unknown (no evidence) -> eligible
        unknown = svc.tool_eligibility("contracts_check", module="jaeger-contracts")
        assert unknown.eligible is True
        assert unknown.module == "jaeger-contracts"
        assert unknown.health == HealthState.UNKNOWN

        # Failing -> ineligible with reason & evidence_ids
        failing = svc.tool_eligibility("finance_get_balance")
        assert failing.eligible is False
        assert failing.module == "jaeger-finance"
        assert failing.health == HealthState.FAILING
        assert "jaeger-finance" in failing.reason
        assert "failing" in failing.reason
        assert failing.evidence_ids == ("ev_fin_fail",)

        # Disabled -> ineligible
        disabled = svc.tool_eligibility("travel_search_flights")
        assert disabled.eligible is False
        assert disabled.module == "jaeger-travel"
        assert disabled.health == HealthState.DISABLED
        assert "disabled" in disabled.reason

        # Not installed -> ineligible
        not_installed = svc.tool_eligibility("worldview_query")
        assert not_installed.eligible is False
        assert not_installed.module == "jaeger-worldview"
        assert not_installed.health == HealthState.NOT_INSTALLED
        assert "not_installed" in not_installed.reason


def test_constants_and_strict_package_layering() -> None:
    assert OWNER_APPROVAL_MODULES == frozenset(
        {"jaeger-loop", "jaeger-authority", "jaeger-status"}
    )
    prefix_map = dict(DEFAULT_TOOL_MODULE_PREFIXES)
    assert prefix_map["finance_"] == "jaeger-finance"
    assert prefix_map["mail_steward_"] == "jaeger-macos"
    assert prefix_map["apple_"] == "jaeger-macos"
    assert prefix_map["module_status"] == "jaeger-status"
    assert prefix_map["minecraft_"] == "jaeger-embodiment-minecraft"

    # Verify service.py strictly imports only stdlib + jaeger_contracts + local package
    service_path = (
        Path(__file__).resolve().parent.parent / "src" / "jaeger_status" / "service.py"
    )
    tree = ast.parse(service_path.read_text(encoding="utf-8"))
    forbidden = {"jaeger_cognition", "jaeger_gateway", "jaeger_events", "jaeger_ai", "jaeger_agent", "jaeger_os"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                assert top not in forbidden, f"Forbidden import {alias.name}"
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            assert top not in forbidden, f"Forbidden import from {node.module}"
