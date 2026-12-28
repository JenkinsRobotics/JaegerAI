"""End-to-end tests for ClosedLearningLoop (CB-018, D-03, D-04) and D10/D11 status-gap bridge."""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from jaeger_cognition import (
    AutoDreamEngine,
    CapabilityGapDetector,
    ClosedLearningLoop,
    VerificationResult,
)
from jaeger_orchestration.deep_research import DeepResearchEngine
from jaeger_skills.skill_sandbox_probe import sandbox_probe_skill


def test_detect_from_status_gaps_defaults_timestamp_to_now_d11() -> None:
    detector = CapabilityGapDetector(min_occurrences=3)
    proposals = detector.detect_from_status_gaps(
        [
            {
                "gap_id": "gap_1",
                "module": "jaeger-finance",
                "kind": "failing_module",
                "summary": "jaeger-finance unit tests failing",
                "severity": "high",
                "evidence_ids": ["ev_1"],
            }
        ]
    )
    assert len(proposals) == 1
    assert proposals[0].evidence.first_seen_at > 1_700_000_000.0
    assert proposals[0].evidence.last_seen_at > 1_700_000_000.0


def test_closed_learning_loop_end_to_end_requires_owner_approval(tmp_path: Path) -> None:
    saved_skills: list[tuple[str, str]] = []
    ad = AutoDreamEngine(
        tmp_path / "state",
        skill_saver=lambda name, md: saved_skills.append((name, md)) or name,
        skill_probe_fn=sandbox_probe_skill,
    )

    detector = CapabilityGapDetector(min_occurrences=2, min_distinct_sessions=2)
    gaps = detector.detect(
        [
            {"kind": "missing_tool", "tool_name": "jira_search", "intent": "Search Jira issues", "session_id": "s1", "timestamp": 100.0},
            {"kind": "missing_tool", "tool_name": "jira_search", "intent": "Search Jira issues", "session_id": "s2", "timestamp": 200.0},
        ]
    )
    assert len(gaps) == 1

    research_engine = DeepResearchEngine(
        search_fn=lambda q, lim: {
            "provider": "ddgs",
            "results": [
                {
                    "title": "Jira REST API v3 Search",
                    "url": "https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-search/",
                    "snippet": "Use JQL with /rest/api/3/search/jql endpoint.",
                }
            ],
        },
        fetch_fn=lambda url: "Official Jira REST API v3 documentation for JQL issue search.",
    )

    loop = ClosedLearningLoop(
        ad,
        research_fn=lambda topic: research_engine.run(topic, max_queries=1, max_sources=2, fetch_pages=True, save=False),
        require_research=True,
    )
    outcome = loop.run_for_proposal(gaps[0])

    assert outcome.verified is True
    assert outcome.proposal_only is True
    assert outcome.stage == "ready_for_promotion"
    assert outcome.status == "pending"
    assert outcome.promotion_status == "ready_for_promotion"
    assert outcome.sandbox_verdict in ("PASS", "WARN")
    assert outcome.research_sources == 1
    # Strictly proposal-only: nothing installed on disk before owner approves
    assert saved_skills == []

    # Second run deduplicates instead of creating duplicate proposals
    dup = loop.run_for_proposal(gaps[0])
    assert dup.stage == "deduplicated"
    assert dup.status == "skipped"

    # Explicit owner approval promotes the verified proposal
    approved = ad.approve_proposal(outcome.proposal_id)
    assert approved["ok"] is True
    assert len(saved_skills) == 1
    assert "[1]" in saved_skills[0][1]


def test_closed_learning_loop_blocks_when_independent_verifier_fails(tmp_path: Path) -> None:
    saved_skills: list[tuple[str, str]] = []
    ad = AutoDreamEngine(
        tmp_path / "state",
        skill_saver=lambda name, md: saved_skills.append((name, md)) or name,
        skill_probe_fn=sandbox_probe_skill,
    )

    loop = ClosedLearningLoop(
        ad,
        verifier_fn=lambda md, res, sb: VerificationResult(
            passed=False,
            checks={"independent_replay": False},
            reasons=("independent_replay_failed",),
        ),
    )
    outcome = loop.run_for_proposal(
        {
            "proposal_id": "cap_test_1",
            "cluster_key": "missing_tool:linear_sync",
            "title": "Add Linear issue sync workflow",
            "summary": "Repeated missing Linear sync tool requests.",
            "suggested_artifact": {"source": "capability-gap", "proposal_only": True},
        }
    )

    assert outcome.verified is False
    assert outcome.status == "blocked"
    assert outcome.stage == "independent_verification"
    assert "independent_replay_failed" in outcome.verification_reasons

    # Fail-closed: owner approval must be refused for verification-blocked proposals
    refused = ad.approve_proposal(outcome.proposal_id)
    assert refused["ok"] is False
    assert saved_skills == []


def test_d10_autodream_cycle_wires_module_status_learning_gaps_proposals_only(tmp_path: Path) -> None:
    from jaeger_contracts import Evidence, EvidenceKind, EvidenceOutcome, ModuleNode
    from jaeger_gateway.runtime_modules.autodream_coordinator import run_autodream_cycle
    from jaeger_status import EvidenceLedger, ModuleGraph, ModuleStatusService

    saved_skills: list[tuple[str, str]] = []
    ad = AutoDreamEngine(
        tmp_path / "state",
        skill_saver=lambda name, md: saved_skills.append((name, md)) or name,
        skill_probe_fn=sandbox_probe_skill,
    )

    graph = ModuleGraph(
        (
            ModuleNode(
                name="jaeger-finance",
                folder="packages/jaeger-finance",
                category="integration",
                python_package="jaeger_finance",
                content_hash="hash_fin",
            ),
        )
    )
    with EvidenceLedger(":memory:") as ledger:
        svc = ModuleStatusService(graph=graph, ledger=ledger)
        svc.record_evidence(
            Evidence(
                evidence_id="ev_fin_fail_d10",
                module="jaeger-finance",
                kind=EvidenceKind.PACKAGE_TEST_RESULT,
                source="pytest",
                outcome=EvidenceOutcome.FAIL,
                commit_sha="deadbeef",
                package_hash="hash_fin",
                timestamp=1_700_000_000.0,
                producer="test_d10",
            )
        )

        class _StatusAdapterStub:
            def learning_gap_proposals(self) -> list[dict[str, Any]]:
                gaps = svc.learning_gaps()
                return [p.to_dict() for p in CapabilityGapDetector().detect_from_status_gaps(gaps)]

        rt = SimpleNamespace(
            autodream=ad,
            module_status=_StatusAdapterStub(),
            store=SimpleNamespace(get_session_checkpoints=lambda _sid: {"checkpoints": []}),
            memory=SimpleNamespace(list_facts=lambda: []),
            world=SimpleNamespace(snapshot=lambda: {}),
            learning=SimpleNamespace(list_goals=lambda **_kw: []),
        )

        # First AutoDream cycle ingests the status learning gap as a pending proposal
        res1 = run_autodream_cycle(rt)
        sg1 = res1["status_gap_proposals"]
        assert sg1["enabled"] is True
        assert sg1["ingested"] == 1
        assert len(sg1["proposal_ids"]) == 1
        assert saved_skills == []  # Never auto-approved

        props = ad.list_proposals(status="pending")
        assert len(props) == 1
        assert props[0]["kind"] == "status_learning_gap"
        assert props[0]["promotion_status"] == "ready_for_promotion"
        assert "ev_fin_fail_d10" in props[0]["content_md"]

        # Second AutoDream cycle deduplicates and does not spam duplicates
        res2 = run_autodream_cycle(rt)
        sg2 = res2["status_gap_proposals"]
        assert sg2["ingested"] == 0
        assert sg2["skipped"] == 1

        # When module_status is disabled/None, cycle degrades cleanly
        rt.module_status = None
        res3 = run_autodream_cycle(rt)
        assert res3["status_gap_proposals"]["enabled"] is False
        assert res3["status_gap_proposals"]["ingested"] == 0
