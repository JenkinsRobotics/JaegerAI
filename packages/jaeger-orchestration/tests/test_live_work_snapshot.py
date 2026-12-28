"""Live Work snapshot aggregation from injected sources."""

from __future__ import annotations

from jaeger_orchestration.live_work import LiveWorkSources, build_live_work_snapshot


def _sources(**overrides):
    base = dict(
        module_statuses=lambda: None,
        active_runs=lambda: [],
        subagents=lambda: [],
        open_tools=lambda _sid: [],
        plans=lambda _pid: [],
        receipts=lambda _limit: [],
        latest_seq=lambda: 7,
    )
    base.update(overrides)
    return LiveWorkSources(**base)


def test_disabled_health_still_returns_runs_plans_receipts() -> None:
    snap = build_live_work_snapshot(
        _sources(
            active_runs=lambda: [{"session_id": "s1", "request_id": "req1", "generation": 2, "agent": "jaeger"}],
            plans=lambda _pid: [{
                "id": "plan_1",
                "title": "Ship",
                "state": "active",
                "source": {"project_id": "proj"},
                "steps": [{
                    "item_id": "item_1",
                    "title": "Write",
                    "state": "working",
                    "for_bot": "coder",
                    "labels": {"step_owner": "coder", "step_key": "write"},
                    "verification": {},
                    "result": "",
                }],
            }],
            receipts=lambda _limit: [{
                "receipt_id": "r:step",
                "kind": "step_verify",
                "subject": "item_1",
                "outcome": "pass",
                "recorded_at": 3.0,
            }],
        )
    )
    assert snap.cursor == 7
    assert snap.health.enabled is False
    assert snap.health.modules == ()
    assert snap.runs[0].run_id == "req1"
    assert snap.plans[0].steps[0].active is True
    assert snap.plans[0].steps[0].owner == "coder"
    assert snap.receipts[0].outcome == "pass"


def test_health_mapping_and_cursor_is_read_before_sources() -> None:
    order: list[str] = []

    def latest() -> int:
        order.append("cursor")
        return 11

    def statuses():
        order.append("health")
        return [
            {"module": "a", "health": "healthy", "maturity": "stable", "reasons": ["ok"], "degraded_by": []},
            {"module": "b", "health": "failing", "maturity": "draft", "reasons": [], "degraded_by": ["dep"]},
            {"module": "c", "health": "not_installed", "maturity": "missing", "reasons": [], "degraded_by": []},
        ]

    snap = build_live_work_snapshot(_sources(latest_seq=latest, module_statuses=statuses))
    assert order[0] == "cursor"
    assert snap.cursor == 11
    assert snap.health.enabled is True
    assert snap.health.up == 1
    assert snap.health.down == 1
    assert snap.health.off == 1
    assert snap.health.open_defect_count == 2
