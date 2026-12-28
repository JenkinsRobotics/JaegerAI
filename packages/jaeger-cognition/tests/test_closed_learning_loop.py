"""End-to-end tests for ClosedLearningLoop (CB-018, D-03, D-04) and D10/D11 status-gap bridge."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from jaeger_cognition import (
    AutoDreamEngine,
    CapabilityGapDetector,
    ClosedLearningLoop,
    VerificationResult,
    default_independent_verifier,
    sanitize_research_query,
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


def test_sanitize_research_query_strips_private_paths_emails_and_tokens() -> None:
    q = sanitize_research_query(
        {
            "title": "Fix /Users/matthewjenkins/secret.py for alice@example.com with sk-1234567890abcdef sqlite WAL lock",
            "cluster_key": "sqlite_wal",
        }
    )
    assert "/Users/" not in q
    assert "alice@example.com" not in q
    assert "sk-1234567890abcdef" not in q
    assert "sqlite" in q.lower()


def test_non_skill_proposal_types_stay_proposals_and_research_off_does_not_fabricate(tmp_path: Path) -> None:
    ad = AutoDreamEngine(tmp_path / "state", skill_probe_fn=sandbox_probe_skill)
    loop_no_research = ClosedLearningLoop(ad, research_fn=None)

    # 1. mcp_preset / objective_plan must NOT be turned into skills
    mcp_out = loop_no_research.run_for_proposal(
        {
            "proposal_id": "cap_mcp_1",
            "type": "mcp_preset",
            "cluster_key": "missing_tool:slack_post",
            "title": "Install Slack MCP preset",
            "summary": "Repeated Slack tool requests.",
            "suggested_artifact": {"preset_id": "slack"},
        }
    )
    assert mcp_out.stage == "proposal_only"
    assert mcp_out.proposal_type == "mcp_preset"
    assert ad.list_proposals() == []

    # 2. skill_draft with research OFF must NOT fabricate a boilerplate skill
    no_res_out = loop_no_research.run_for_proposal(
        {
            "proposal_id": "cap_skill_1",
            "type": "skill_draft",
            "cluster_key": "missing_tool:sqlite_wal",
            "title": "SQLite WAL mode concurrency playbook",
            "summary": "Repeated SQLite lock errors.",
            "suggested_artifact": {"source": "capability-gap"},
        }
    )
    assert no_res_out.stage == "proposal_only_no_research"
    assert no_res_out.proposal_only is True
    assert ad.list_proposals() == []


def test_independent_verifier_rejects_boilerplate_and_ungrounded_drafts() -> None:
    sources = {
        "sources": [
            {
                "index": 1,
                "title": "SQLite WAL Mode",
                "url": "https://www.sqlite.org/wal.html",
                "excerpt": "Enable PRAGMA journal_mode=WAL and set busy_timeout to avoid lock contention.",
            }
        ]
    }
    boilerplate = (
        "---\nname: gap-wal\ndescription: test\n---\n# gap-wal\n"
        "## Workflow\n1. Apply the targeted remediation steps below [1].\n"
    )
    v_bp = default_independent_verifier(boilerplate, sources, {"safe": True, "verdict": "PASS"})
    assert v_bp.passed is False
    assert "rejected_boilerplate_draft" in v_bp.reasons

    ungrounded = (
        "---\nname: gap-wal\ndescription: test\n---\n# gap-wal\n"
        "## Grounded Procedure\n1. Bake sourdough bread at 450 degrees with yeast [1].\n"
    )
    v_ug = default_independent_verifier(ungrounded, sources, {"safe": True, "verdict": "PASS"})
    assert v_ug.passed is False
    assert "draft_ungrounded_in_research_excerpts" in v_ug.reasons


def test_closed_learning_loop_end_to_end_grounded_with_receipt_and_owner_approval(tmp_path: Path) -> None:
    saved_skills: list[tuple[str, str]] = []
    ad = AutoDreamEngine(
        tmp_path / "state",
        skill_saver=lambda name, md: saved_skills.append((name, md)) or name,
        skill_probe_fn=sandbox_probe_skill,
    )

    research_engine = DeepResearchEngine(
        search_fn=lambda q, lim: {
            "provider": "ddgs",
            "results": [
                {
                    "title": "Jira REST API v3 JQL Search",
                    "url": "https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-search/",
                    "snippet": "Query Jira issues via POST /rest/api/3/search/jql with paginated nextPageToken.",
                }
            ],
        },
        fetch_fn=lambda url: "Use POST /rest/api/3/search/jql with JQL filters and nextPageToken pagination.",
    )

    loop = ClosedLearningLoop(
        ad,
        research_fn=lambda topic: research_engine.run(topic, max_queries=1, max_sources=2, fetch_pages=True, save=False),
    )
    proposal = {
        "proposal_id": "cap_jira_1",
        "type": "skill_draft",
        "cluster_key": "missing_tool:jira_jql_search",
        "title": "Jira REST API v3 JQL Search Playbook",
        "summary": "Repeated Jira JQL query errors across sessions.",
        "suggested_artifact": {"source": "capability-gap", "evidence_ids": ["ev_jira_1"]},
        "evidence": {"occurrence_count": 3},
    }
    outcome = loop.run_for_proposal(proposal)

    assert outcome.verified is True
    assert outcome.stage == "ready_for_promotion"
    assert outcome.status == "pending"
    assert outcome.promotion_status == "ready_for_promotion"
    assert outcome.research_sources == 1
    assert saved_skills == []  # Strictly proposal-only until owner approves

    # Verify receipt persisted on the proposal in AutoDream
    rows = ad.list_proposals(status="pending")
    assert len(rows) == 1
    receipt = json.loads(rows[0]["sandbox_report_json"])
    assert receipt["independent_verification"]["passed"] is True
    assert receipt["research_sources"] == 1
    assert "nextPageToken" in rows[0]["content_md"]

    # Second run deduplicates
    dup = loop.run_for_proposal(proposal)
    assert dup.stage == "deduplicated"

    # Explicit owner approval promotes the verified proposal
    approved = ad.approve_proposal(outcome.proposal_id)
    assert approved["ok"] is True
    assert len(saved_skills) == 1


def test_closed_learning_loop_blocks_before_approvable_when_verifier_fails(tmp_path: Path) -> None:
    saved_skills: list[tuple[str, str]] = []
    ad = AutoDreamEngine(
        tmp_path / "state",
        skill_saver=lambda name, md: saved_skills.append((name, md)) or name,
        skill_probe_fn=sandbox_probe_skill,
    )

    loop = ClosedLearningLoop(
        ad,
        research_fn=lambda topic: {
            "sources": [{"index": 1, "title": "Linear API", "url": "https://linear.app/docs", "excerpt": "Use GraphQL issues query."}]
        },
        verifier_fn=lambda md, res, sb: VerificationResult(
            passed=False,
            checks={"independent_replay": False},
            reasons=("independent_replay_failed",),
        ),
    )
    outcome = loop.run_for_proposal(
        {
            "proposal_id": "cap_lin_1",
            "type": "skill_draft",
            "cluster_key": "missing_tool:linear_sync",
            "title": "Linear GraphQL issue sync",
            "summary": "Repeated Linear sync failures.",
            "suggested_artifact": {"source": "capability-gap"},
        }
    )

    assert outcome.verified is False
    assert outcome.status == "blocked"
    assert outcome.stage == "independent_verification"
    refused = ad.approve_proposal(outcome.proposal_id)
    assert refused["ok"] is False
    assert saved_skills == []


def test_d10_autodream_cycle_wires_status_and_runtime_gaps_safely(tmp_path: Path) -> None:
    from jaeger_contracts import Evidence, EvidenceKind, EvidenceOutcome, ModuleNode
    from jaeger_gateway.runtime_modules.autodream_coordinator import ingest_status_learning_gaps, run_autodream_cycle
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
            state_dir=tmp_path / "state",
            autodream=ad,
            module_status=_StatusAdapterStub(),
            store=SimpleNamespace(get_session_checkpoints=lambda _sid: {"checkpoints": []}),
            memory=SimpleNamespace(list_facts=lambda: []),
            world=SimpleNamespace(snapshot=lambda: {}),
            learning=SimpleNamespace(list_goals=lambda **_kw: [], generalized_entries=lambda **_kw: []),
        )

        # 1. Default AutoDream cycle (research OFF) records status gap as proposal-only without fabricating boilerplate
        res1 = run_autodream_cycle(rt)
        sg1 = res1["status_gap_proposals"]
        assert sg1["enabled"] is True
        assert sg1["proposals_only"] >= 1
        assert sg1["ingested"] == 0
        assert saved_skills == []

        # 2. When a grounded research_fn is supplied, skill_draft proposals are drafted, probed, and verified
        sg_res = ingest_status_learning_gaps(
            rt,
            research_fn=lambda topic: {
                "sources": [
                    {
                        "index": 1,
                        "title": "Pytest Debugging Guide",
                        "url": "https://docs.pytest.org/en/stable/how-to/failures.html",
                        "excerpt": "Run pytest -vv --tb=short on jaeger-finance to isolate failing fixtures.",
                    }
                ]
            },
        )
        assert sg_res["enabled"] is True
        assert sg_res["ingested"] == 1 or sg_res["proposals_only"] >= 1
        assert saved_skills == []

        # 3. A broken module_status adapter never breaks run_autodream_cycle
        rt.module_status = SimpleNamespace(
            learning_gap_proposals=lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        )
        res_err = run_autodream_cycle(rt)
        assert res_err["ok"] is True


def test_learning_loop_approval_bypass_is_blocked_without_independent_verification_receipt(tmp_path: Path) -> None:
    """Even if a learning-loop proposal row exists as pending/unverified, verify & approve MUST fail closed."""
    saved: list[tuple[str, str]] = []
    ad = AutoDreamEngine(
        tmp_path / "state",
        skill_saver=lambda n, m: saved.append((n, m)) or n,
        skill_probe_fn=sandbox_probe_skill,
    )
    sub = ad.submit_skill_proposal(
        slug="gap-bypass-test",
        title="Bypass attempt",
        content_md="---\nname: gap-bypass-test\ndescription: test\n---\n# gap-bypass-test\nBody\n",
        kind="status_learning_gap",
        verify=False,
    )
    pid = sub["proposal_id"]
    assert ad.verify_proposal_for_promotion(pid)["ok"] is False
    assert ad.approve_proposal(pid)["ok"] is False
    assert saved == []


def test_citation_renumbering_gap_evidence_and_capped_research_attempts(tmp_path: Path) -> None:
    from jaeger_cognition.learning_loop import draft_skill_from_gap

    # 1. Empty first source dropped -> second source renumbered to [1]
    _, _, md, _ = draft_skill_from_gap(
        {
            "proposal_id": "cap_ev_1",
            "cluster_key": "sqlite_wal",
            "title": "SQLite WAL concurrency",
            "summary": "Database locked under concurrent writes.",
            "evidence": {
                "occurrence_count": 3,
                "failure_patterns": ["OperationalError: database is locked"],
                "trigger_intents": ["Persist concurrent turn receipts"],
            },
        },
        research_payload={
            "sources": [
                {"title": "Empty Source", "url": "https://example.com/empty", "snippet": ""},
                {"title": "SQLite WAL", "url": "https://sqlite.org/wal.html", "excerpt": "Enable PRAGMA journal_mode=WAL."},
            ]
        },
    )
    assert "[1]" in md
    assert "[2]" not in md
    assert "OperationalError: database is locked" in md
    assert "Persist concurrent turn receipts" in md

    # 2. run_batch caps failed research attempts
    ad = AutoDreamEngine(tmp_path / "state", skill_probe_fn=sandbox_probe_skill)
    calls = {"n": 0}

    def failing_research(_topic: str) -> dict[str, Any]:
        calls["n"] += 1
        raise RuntimeError("offline")

    loop = ClosedLearningLoop(ad, research_fn=failing_research)
    proposals = [
        {"proposal_id": f"p{i}", "type": "skill_draft", "cluster_key": f"gap_{i}", "title": f"Gap {i}"}
        for i in range(5)
    ]
    outcomes = loop.run_batch(proposals, max_proposals=3, max_research_attempts=2)
    assert calls["n"] == 2
    assert len(outcomes) == 2


def test_d10_durable_board_card_created_and_deduplicated_when_research_off(tmp_path: Path) -> None:
    from jaeger_contracts import Evidence, EvidenceKind, EvidenceOutcome, ModuleNode
    from jaeger_gateway.runtime_modules.autodream_coordinator import run_autodream_cycle
    from jaeger_orchestration.board import KanbanBoard
    from jaeger_status import EvidenceLedger, ModuleGraph, ModuleStatusService

    ad = AutoDreamEngine(tmp_path / "state", skill_probe_fn=sandbox_probe_skill)
    board = KanbanBoard(tmp_path / "state" / "task_board.sqlite3")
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
                evidence_id="ev_fin_fail_board",
                module="jaeger-finance",
                kind=EvidenceKind.PACKAGE_TEST_RESULT,
                source="pytest",
                outcome=EvidenceOutcome.FAIL,
                commit_sha="deadbeef",
                package_hash="hash_fin",
                timestamp=1_700_000_000.0,
                producer="test_d10_board",
            )
        )

        class _Adapter:
            def learning_gap_proposals(self) -> list[dict[str, Any]]:
                return [p.to_dict() for p in CapabilityGapDetector().detect_from_status_gaps(svc.learning_gaps())]

        rt = SimpleNamespace(
            state_dir=tmp_path / "state",
            autodream=ad,
            board=board,
            module_status=_Adapter(),
            store=SimpleNamespace(get_session_checkpoints=lambda _sid: {"checkpoints": []}),
            memory=SimpleNamespace(list_facts=lambda: []),
            world=SimpleNamespace(snapshot=lambda: {}),
            learning=SimpleNamespace(list_goals=lambda **_kw: []),
        )

        r1 = run_autodream_cycle(rt)
        assert r1["status_gap_proposals"]["durable_cards_created"] == 1
        cards = board.list_cards(limit=50)
        assert len(cards) == 1
        assert "jaeger-status" in cards[0].tags
        assert "proposal-only" in cards[0].tags
        assert "ev_fin_fail_board" in cards[0].notes
        assert ad.list_proposals() == []  # No fake skill fabricated when research is OFF

        # Second cycle deduplicates board card
        r2 = run_autodream_cycle(rt)
        assert r2["status_gap_proposals"]["durable_cards_created"] == 0
        assert len(board.list_cards(limit=50)) == 1


def test_verify_proposal_for_promotion_preserves_independent_verification_receipt(tmp_path: Path) -> None:
    saved_skills: list[tuple[str, str]] = []
    ad = AutoDreamEngine(
        tmp_path / "state",
        skill_saver=lambda name, md: saved_skills.append((name, md)) or name,
        skill_probe_fn=sandbox_probe_skill,
    )
    loop = ClosedLearningLoop(
        ad,
        research_fn=lambda topic: {
            "sources": [
                {
                    "title": "SQLite WAL",
                    "url": "https://sqlite.org/wal.html",
                    "excerpt": "Enable PRAGMA journal_mode=WAL and use busy_timeout for concurrent writers.",
                }
            ]
        },
    )
    outcome = loop.run_for_proposal(
        {
            "proposal_id": "cap_wal_1",
            "type": "skill_draft",
            "cluster_key": "sqlite_wal",
            "title": "SQLite WAL concurrency",
            "summary": "Database locked under concurrent writes.",
            "suggested_artifact": {"source": "jaeger-status", "evidence_ids": ["ev_wal"]},
        }
    )
    assert outcome.verified is True
    pid = outcome.proposal_id

    verified = ad.verify_proposal_for_promotion(pid)
    assert verified["ok"] is True
    row = next(r for r in ad.list_proposals(status=None) if r["proposal_id"] == pid)
    assert json.loads(row["sandbox_report_json"])["independent_verification"]["passed"] is True

    approved = ad.approve_proposal(pid)
    assert approved["ok"] is True
    assert len(saved_skills) == 1


def test_d10_durable_cards_capped_tagged_needs_decision_and_deduped_across_cycles(tmp_path: Path) -> None:
    from jaeger_gateway.runtime_modules.autodream_coordinator import ingest_status_learning_gaps
    from jaeger_orchestration.board import KanbanBoard

    ad = AutoDreamEngine(tmp_path / "state", skill_probe_fn=sandbox_probe_skill)
    board = KanbanBoard(tmp_path / "state" / "task_board.sqlite3")
    gaps = [
        {
            "proposal_id": f"status_gap_{i}",
            "type": "skill_draft",
            "cluster_key": f"status:module-{i}",
            "title": f"Draft skill: module-{i}",
            "summary": f"module-{i} failing",
            "suggested_artifact": {"source": "jaeger-status", "skill_slug": f"module-{i}", "evidence_ids": [f"ev_{i}"]},
        }
        for i in range(4)
    ]
    rt = SimpleNamespace(
        state_dir=tmp_path / "state",
        autodream=ad,
        board=board,
        module_status=SimpleNamespace(learning_gap_proposals=lambda: list(gaps)),
    )

    r1 = ingest_status_learning_gaps(rt, max_proposals=3)
    assert r1["durable_cards_created"] == 3
    cards = board.list_cards(limit=500)
    assert len(cards) == 3
    for card in cards:
        assert "needs-decision" in card.tags
        assert "proposal-only" in card.tags

    # Next cycle skips the three existing cards and creates the remaining gap only.
    r2 = ingest_status_learning_gaps(rt, max_proposals=3)
    assert r2["durable_cards_created"] == 1
    assert len(board.list_cards(limit=500)) == 4
    r3 = ingest_status_learning_gaps(rt, max_proposals=3)
    assert r3["durable_cards_created"] == 0
    assert len(board.list_cards(limit=500)) == 4
    assert ad.list_proposals() == []
