"""Unit tests for RecurringWorkflowMiner and cron inference."""

from __future__ import annotations

from datetime import UTC, datetime

from jaeger_cognition import (
    RecurringWorkflowMiner,
    RoutineProposal,
    SessionToolTrace,
    ToolCallEvent,
    infer_cron_schedule,
)


def _ts(year: int, month: int, day: int, hour: int, minute: int = 0) -> float:
    return datetime(year, month, day, hour, minute, tzinfo=UTC).timestamp()


def test_mines_weekday_morning_workflow_and_prunes_dominated_subsequences() -> None:
    miner = RecurringWorkflowMiner(min_occurrences=3, min_steps=2, max_steps=5)
    # Mon, Tue, Wed, Thu at ~08:30 UTC: git_status -> run_tests -> summarize_diff
    days = [(2026, 12, 7, 8, 30), (2026, 12, 8, 8, 31), (2026, 12, 9, 8, 29), (2026, 12, 10, 8, 30)]
    events: list[ToolCallEvent] = []
    for idx, (y, m, d, hh, mm) in enumerate(days, 1):
        base = _ts(y, m, d, hh, mm)
        sid = f"sess_morning_{idx}"
        # Include consecutive duplicate read/status calls to verify collapsing.
        events.extend([
            ToolCallEvent("git_status", sid, base),
            ToolCallEvent("git_status", sid, base + 5.0),
            ToolCallEvent("run_tests", sid, base + 20.0),
            ToolCallEvent("summarize_diff", sid, base + 65.0),
        ])

    # Add noise session that shouldn't qualify.
    events.extend([
        ToolCallEvent("web_search", "sess_noise", _ts(2026, 12, 11, 14, 0)),
        ToolCallEvent("write_note", "sess_noise", _ts(2026, 12, 11, 14, 1)),
    ])

    proposals = miner.mine(events)
    assert len(proposals) == 1
    prop = proposals[0]
    assert isinstance(prop, RoutineProposal)
    assert prop.steps == ["git_status", "run_tests", "summarize_diff"]
    assert prop.suggested_cron == "30 8 * * 1-5"
    assert prop.occurrence_count == 4
    assert prop.evidence_session_ids == [
        "sess_morning_1",
        "sess_morning_2",
        "sess_morning_3",
        "sess_morning_4",
    ]
    assert prop.confidence >= 0.75
    assert prop.average_duration_s == 65.0
    assert prop.draft_routine["enabled"] is False
    assert prop.draft_routine["requires_owner_approval"] is True
    assert prop.to_dict()["suggested_cron"] == "30 8 * * 1-5"


def test_filters_failed_tool_calls_and_supports_session_trace_dicts() -> None:
    miner = RecurringWorkflowMiner(min_occurrences=3)
    raw_events = [
        {"tool_name": "fetch_inbox", "session_id": "s1", "timestamp": _ts(2026, 12, 1, 9, 0), "status": "ok"},
        {"tool_name": "broken_tool", "session_id": "s1", "timestamp": _ts(2026, 12, 1, 9, 1), "status": "error"},
        {"tool_name": "draft_digest", "session_id": "s1", "timestamp": _ts(2026, 12, 1, 9, 2), "status": "ok"},
        {"tool_name": "fetch_inbox", "session_id": "s2", "timestamp": _ts(2026, 12, 2, 9, 0), "status": "ok"},
        {"tool_name": "draft_digest", "session_id": "s2", "timestamp": _ts(2026, 12, 2, 9, 2), "status": "ok"},
        # Third occurrence supplied as a SessionToolTrace dict with ISO timestamp
        {
            "session_id": "s3",
            "started_at": "2026-12-03T09:00:00Z",
            "steps": ["fetch_inbox", "draft_digest"],
        },
        # Include a Saturday so cadence becomes daily rather than weekdays-only
        SessionToolTrace(
            session_id="s4",
            started_at=_ts(2026, 12, 5, 9, 0),
            steps=["fetch_inbox", "draft_digest"],
        ),
    ]

    proposals = miner.mine(raw_events)
    assert len(proposals) == 1
    assert proposals[0].steps == ["fetch_inbox", "draft_digest"]
    assert proposals[0].suggested_cron == "0 9 * * *"
    assert proposals[0].evidence_session_ids == ["s1", "s2", "s3", "s4"]


def test_infer_cron_schedule_weekly_and_hourly_patterns() -> None:
    # Weekly Mondays at 10:15 UTC (Dec 7, 14, 21, 2026 are Mondays)
    mondays = [_ts(2026, 12, 7, 10, 15), _ts(2026, 12, 14, 10, 15), _ts(2026, 12, 21, 10, 15)]
    cron_w, summary_w, consistency_w = infer_cron_schedule(mondays)
    assert cron_w == "15 10 * * 1"
    assert "Mon" in summary_w
    assert consistency_w >= 0.9

    # Hourly at :20
    hourly = [
        _ts(2026, 12, 7, 10, 20),
        _ts(2026, 12, 7, 11, 20),
        _ts(2026, 12, 7, 12, 21),
        _ts(2026, 12, 7, 13, 19),
    ]
    cron_h, summary_h, consistency_h = infer_cron_schedule(hourly)
    assert cron_h == "20 * * * *"
    assert "hourly" in summary_h
    assert consistency_h >= 0.9


def test_single_session_loop_does_not_trigger_multi_session_threshold() -> None:
    miner = RecurringWorkflowMiner(min_occurrences=3)
    base = _ts(2026, 12, 7, 12, 0)
    # Same sequence repeated 5 times inside ONE session should count as 1 session, not 5.
    events = []
    for idx in range(5):
        events.append(ToolCallEvent("check_queue", "only_one_session", base + idx * 10))
        events.append(ToolCallEvent("process_item", "only_one_session", base + idx * 10 + 5))
    assert miner.mine(events) == []
