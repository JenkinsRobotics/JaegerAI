"""Unit tests for CapabilityGapDetector and CapabilityProposal synthesis."""

from __future__ import annotations

from jaeger_cognition import (
    PROPOSAL_TYPES,
    CapabilityGapDetector,
    CapabilityProposal,
    FailureRecord,
)


def test_missing_tool_clusters_into_mcp_preset_proposal_with_reproducible_evidence() -> None:
    detector = CapabilityGapDetector(min_occurrences=3, min_distinct_sessions=2)
    records = [
        FailureRecord(
            kind="missing_tool",
            tool_name="linear_create_issue",
            intent="Create a Linear issue for the gateway timeout bug",
            error="Tool 'linear_create_issue' not found",
            session_id="sess_1",
            turn_id="t1",
            timestamp=1_700_000_100.0,
        ),
        FailureRecord(
            kind="tool_not_found",
            tool_name="linear_list_issues",
            intent="List my assigned Linear tickets",
            error="Tool 'linear_list_issues' not found",
            session_id="sess_2",
            turn_id="t2",
            timestamp=1_700_000_200.0,
        ),
        {
            "kind": "missing_tool",
            "tool_name": "linear_update_status",
            "intent": "Move Linear issue ENG-42 to In Progress",
            "error": "No tool registered for linear_update_status",
            "session_id": "sess_3",
            "turn_id": "t3",
            "timestamp": 1_700_000_300.0,
        },
    ]

    first = detector.detect(records)
    second = detector.detect(records)

    assert len(first) == 1
    prop = first[0]
    assert isinstance(prop, CapabilityProposal)
    assert prop.type == "mcp_preset"
    assert prop.type in PROPOSAL_TYPES
    assert prop.proposal_id == second[0].proposal_id
    assert prop.suggested_artifact["preset_id"] == "linear"
    assert prop.suggested_artifact["requires_owner_approval"] is True
    assert prop.evidence.occurrence_count == 3
    assert prop.evidence.session_ids == ["sess_1", "sess_2", "sess_3"]
    assert prop.evidence.turn_ids == ["t1", "t2", "t3"]
    assert len(prop.evidence.record_ids) == 3
    assert prop.evidence.first_seen_at == 1_700_000_100.0
    assert prop.evidence.last_seen_at == 1_700_000_300.0
    assert prop.to_dict()["type"] == "mcp_preset"


def test_unknown_tool_outcome_normalizes_transient_ids_into_skill_draft() -> None:
    detector = CapabilityGapDetector(min_occurrences=3)
    detector.record_many([
        {
            "kind": "unknown_tool_outcome",
            "tool_name": "audio_transcribe",
            "error": "Unknown exit code 137 on /tmp/clip_001.wav (job 9912)",
            "session_id": "s1",
            "turn_id": "t1",
            "timestamp": 1000.0,
        },
        {
            "kind": "unknown_tool_outcome",
            "tool_name": "audio_transcribe",
            "error": "Unknown exit code 137 on /tmp/clip_002.wav (job 9944)",
            "session_id": "s2",
            "turn_id": "t2",
            "timestamp": 2000.0,
        },
        {
            "kind": "unknown_tool_outcome",
            "tool_name": "audio_transcribe",
            "error": "Unknown exit code 137 on /tmp/clip_003.wav (job 9981)",
            "session_id": "s2",
            "turn_id": "t3",
            "timestamp": 3000.0,
        },
    ])

    proposals = detector.detect()
    assert len(proposals) == 1
    prop = proposals[0]
    assert prop.type == "skill_draft"
    assert prop.suggested_artifact["skill_slug"] == "audio-transcribe"
    assert prop.evidence.occurrence_count == 3
    assert prop.evidence.tool_names == ["audio_transcribe"]


def test_repeated_unfulfilled_intents_cluster_into_objective_plan() -> None:
    detector = CapabilityGapDetector(min_occurrences=3)
    records = [
        FailureRecord(
            kind="unfulfilled_intent",
            intent="Build an automated weekly YouTube retention analytics dashboard",
            session_id="s1",
            turn_id="t1",
            timestamp=10.0,
        ),
        FailureRecord(
            kind="unfulfilled_intent",
            intent="Build automated weekly YouTube retention dashboard with charts",
            session_id="s2",
            turn_id="t2",
            timestamp=20.0,
        ),
        FailureRecord(
            kind="unfulfilled_intent",
            intent="Need automated weekly YouTube retention analytics dashboard",
            session_id="s3",
            turn_id="t3",
            timestamp=30.0,
        ),
    ]

    proposals = detector.detect(records)
    assert len(proposals) == 1
    prop = proposals[0]
    assert prop.type == "objective_plan"
    assert prop.evidence.occurrence_count == 3
    assert len(prop.suggested_artifact["milestones"]) >= 2


def test_threshold_session_diversity_and_time_window_filtering() -> None:
    detector = CapabilityGapDetector(min_occurrences=3, min_distinct_sessions=2, window_seconds=500.0)
    records = [
        # Below threshold (only 2 occurrences)
        {"kind": "missing_tool", "tool_name": "stripe_charge", "session_id": "s1", "timestamp": 1000.0},
        {"kind": "missing_tool", "tool_name": "stripe_charge", "session_id": "s2", "timestamp": 1100.0},
        # 3 occurrences but only 1 distinct session -> suppressed by min_distinct_sessions=2
        {"kind": "missing_tool", "tool_name": "notion_query", "session_id": "solo", "timestamp": 1000.0},
        {"kind": "missing_tool", "tool_name": "notion_query", "session_id": "solo", "timestamp": 1010.0},
        {"kind": "missing_tool", "tool_name": "notion_query", "session_id": "solo", "timestamp": 1020.0},
        # 3 occurrences across 2 sessions, but 1 is outside the 500s window -> only 2 in window
        {"kind": "missing_tool", "tool_name": "slack_post", "session_id": "a", "timestamp": 100.0},
        {"kind": "missing_tool", "tool_name": "slack_post", "session_id": "b", "timestamp": 1050.0},
        {"kind": "missing_tool", "tool_name": "slack_post", "session_id": "c", "timestamp": 1100.0},
    ]

    assert detector.detect(records, now=1100.0) == []

    # Without window restriction, slack_post qualifies across 3 sessions.
    wide = CapabilityGapDetector(min_occurrences=3, min_distinct_sessions=2)
    props = wide.detect(records)
    assert len(props) == 1
    assert props[0].suggested_artifact["preset_id"] == "slack"


def test_detect_from_status_gaps_emits_proposal_only_with_evidence_ids() -> None:
    from jaeger_contracts import (
        Evidence,
        EvidenceKind,
        EvidenceOutcome,
        ModuleNode,
    )
    from jaeger_status import EvidenceLedger, ModuleGraph, ModuleStatusService

    graph = ModuleGraph(
        (
            ModuleNode(
                name="jaeger-finance",
                folder="packages/jaeger-finance",
                category="integration",
                python_package="jaeger_finance",
                content_hash="hash_fin",
            ),
            ModuleNode(
                name="jaeger-browser",
                folder="packages/jaeger-browser",
                category="integration",
                python_package="jaeger_browser",
                content_hash="hash_browser_v2",
            ),
        )
    )

    with EvidenceLedger(":memory:") as ledger:
        svc = ModuleStatusService(graph=graph, ledger=ledger)
        svc.record_evidence(
            Evidence(
                evidence_id="ev_fin_fail_1",
                module="jaeger-finance",
                kind=EvidenceKind.PACKAGE_TEST_RESULT,
                source="pytest",
                outcome=EvidenceOutcome.FAIL,
                commit_sha="deadbeef",
                package_hash="hash_fin",
                timestamp=1_700_000_000.0,
                producer="test_capability_gap",
            )
        )
        svc.record_evidence(
            Evidence(
                evidence_id="ev_browser_old_1",
                module="jaeger-browser",
                kind=EvidenceKind.PACKAGE_TEST_RESULT,
                source="pytest",
                outcome=EvidenceOutcome.PASS,
                commit_sha="deadbeef",
                package_hash="hash_browser_v1",
                timestamp=1_700_000_010.0,
                producer="test_capability_gap",
            )
        )

        gaps = svc.learning_gaps()
        assert len(gaps) == 2

        detector = CapabilityGapDetector(min_occurrences=3)
        proposals = detector.detect_from_status_gaps(gaps, now=1_700_000_100.0)

        assert len(proposals) == 2
        # Detector internal buffer is untouched (proposal-only, side-effect free)
        assert detector.detect() == []

        all_evidence_ids: set[str] = set()
        for prop in proposals:
            assert isinstance(prop, CapabilityProposal)
            assert prop.type in PROPOSAL_TYPES
            assert prop.suggested_artifact["proposal_only"] is True
            assert prop.suggested_artifact["requires_owner_approval"] is True
            assert prop.suggested_artifact["source"] == "jaeger-status"
            all_evidence_ids.update(prop.suggested_artifact["evidence_ids"])

        assert {"ev_fin_fail_1", "ev_browser_old_1"} <= all_evidence_ids

