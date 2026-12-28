"""Unit and integration tests for optional status filtering in DomainToolsetRouter."""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from jaeger_contracts import HealthState, ToolEligibility
from jaeger_loop.toolsets import (
    DEFAULT_DOMAIN_TOOLSETS,
    DomainToolsetRouter,
    get_default_status_filter,
    set_default_status_filter,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(autouse=True)
def _reset_default_status_filter() -> Any:
    previous = get_default_status_filter()
    set_default_status_filter(None)
    try:
        yield
    finally:
        set_default_status_filter(previous)


def _sample_catalog() -> list[str]:
    return [
        "tool_search",
        "tool_describe",
        "tool_call",
        "self_health",
        "ask_user",
        "read_file",
        "write_file",
        "edit_file",
        "shell",
        "web_search",
        "web_fetch",
        "worldview_list_events",
        "worldview_focus_event",
        "worldview_set_layer_visibility",
        "droid_look",
        "droid_act",
        "youtube_watch_video",
        "module_status",
        "jaeger_settings_inspect",
        "mcp_manage",
    ]


def test_no_filter_matches_default_selection_and_empty_excluded() -> None:
    router = DomainToolsetRouter()
    catalog = _sample_catalog()

    plan = router.select("Focus worldview seismic earthquake events", available_tools=catalog)
    assert plan.excluded_tools == ()
    assert "worldview" in plan.domains
    assert "worldview_list_events" in plan.active_tools
    assert "worldview_focus_event" in plan.active_tools
    assert set(plan.active_tools) | set(plan.deferred_tools) == set(catalog)
    assert not (set(plan.active_tools) & set(plan.deferred_tools))


def test_module_status_in_settings_runtime_toolset() -> None:
    settings_ts = next(ts for ts in DEFAULT_DOMAIN_TOOLSETS if ts.name == "settings_runtime")
    assert "module_status" in settings_ts.exact_tools

    router = DomainToolsetRouter()
    plan = router.select(
        "Show me your current settings and active integrations",
        available_tools=_sample_catalog(),
    )
    assert "settings_runtime" in plan.domains
    assert "module_status" in plan.active_tools


def test_unknown_missing_or_broken_status_keeps_todays_selection() -> None:
    router = DomainToolsetRouter()
    catalog = _sample_catalog()
    baseline = router.select("Focus worldview seismic events", available_tools=catalog)

    # 1. Callable returning None (missing status)
    plan_none = router.select(
        "Focus worldview seismic events",
        available_tools=catalog,
        status_filter=lambda _name: None,
    )
    assert plan_none == baseline

    # 2. Duck-typed port returning UNKNOWN / eligible=True
    class _UnknownPort:
        def tool_eligibility(self, tool_name: str) -> ToolEligibility:
            return ToolEligibility(
                tool_name=tool_name,
                module="",
                eligible=True,
                health=HealthState.UNKNOWN,
                reason="unmapped tool; default allow",
            )

    plan_unknown = router.select(
        "Focus worldview seismic events",
        available_tools=catalog,
        status_filter=_UnknownPort(),
    )
    assert plan_unknown == baseline

    # 3. Broken filter raising an exception must fail open
    class _BrokenPort:
        def tool_eligibility(self, _tool_name: str) -> Any:
            raise RuntimeError("ledger unavailable")

    plan_broken = router.select(
        "Focus worldview seismic events",
        available_tools=catalog,
        status_filter=_BrokenPort(),
    )
    assert plan_broken == baseline


def test_failing_disabled_and_not_installed_tools_excluded_with_reasons() -> None:
    decisions: dict[str, ToolEligibility] = {
        "worldview_list_events": ToolEligibility(
            tool_name="worldview_list_events",
            module="jaeger-worldview",
            eligible=False,
            health=HealthState.FAILING,
            reason="module jaeger-worldview is failing (pytest failed)",
        ),
        "droid_look": ToolEligibility(
            tool_name="droid_look",
            module="jaeger-droid",
            eligible=False,
            health=HealthState.DISABLED,
            reason="",  # Verify fallback reason formatting when reason is blank
        ),
        "youtube_watch_video": ToolEligibility(
            tool_name="youtube_watch_video",
            module="jaeger-youtube",
            eligible=False,
            health=HealthState.NOT_INSTALLED,
            reason="module jaeger-youtube is not_installed",
        ),
    }

    class _FakePort:
        def tool_eligibility(self, tool_name: str) -> ToolEligibility | None:
            return decisions.get(tool_name)

    router = DomainToolsetRouter(status_filter=_FakePort())
    catalog = _sample_catalog()
    plan = router.select("Focus worldview seismic events", available_tools=catalog)

    excluded_map = dict(plan.excluded_tools)
    assert set(excluded_map) == {"worldview_list_events", "droid_look", "youtube_watch_video"}
    assert "failing" in excluded_map["worldview_list_events"]
    assert "jaeger-droid" in excluded_map["droid_look"]
    assert "disabled" in excluded_map["droid_look"]
    assert "not_installed" in excluded_map["youtube_watch_video"]

    for excluded_name in excluded_map:
        assert excluded_name not in plan.active_tools
        assert excluded_name not in plan.deferred_tools

    # Non-excluded worldview tools remain active
    assert "worldview_focus_event" in plan.active_tools


def test_callable_tuple_filter_excludes_ineligible_tools() -> None:
    def _filter(tool_name: str) -> tuple[bool, str] | None:
        if tool_name == "droid_act":
            return (False, "module jaeger-droid is failing")
        if tool_name == "worldview_focus_event":
            return (True, "")
        return None

    router = DomainToolsetRouter()
    plan = router.select(
        "Look through the camera and move the gimbal",
        available_tools=_sample_catalog(),
        status_filter=_filter,
    )
    assert ("droid_act", "module jaeger-droid is failing") in plan.excluded_tools
    assert "droid_act" not in plan.active_tools
    assert "droid_act" not in plan.deferred_tools
    assert "droid_look" in plan.active_tools


def test_pinned_core_tools_are_never_excluded() -> None:
    pinned = {"tool_search", "tool_describe", "tool_call", "self_health", "ask_user"}

    def _reject_all(_tool_name: str) -> tuple[bool, str]:
        return (False, "everything failing")

    router = DomainToolsetRouter()
    catalog = _sample_catalog()
    plan = router.select("Check self health", available_tools=catalog, status_filter=_reject_all)

    assert set(plan.active_tools) == pinned
    assert plan.deferred_tools == ()
    excluded_names = {name for name, _ in plan.excluded_tools}
    assert excluded_names.isdisjoint(pinned)
    assert excluded_names == set(catalog) - pinned


def test_24_schema_cap_strictly_enforced_with_status_filter() -> None:
    catalog = [
        "tool_search",
        "tool_describe",
        "tool_call",
        "self_health",
        "ask_user",
        *[f"worldview_extra_{i}" for i in range(45)],
    ]

    def _exclude_even(tool_name: str) -> tuple[bool, str] | None:
        if tool_name.startswith("worldview_extra_") and int(tool_name.rsplit("_", 1)[1]) % 2 == 0:
            return (False, "disabled")
        return (True, "")

    router = DomainToolsetRouter()
    plan = router.select(
        "Focus worldview globe events",
        available_tools=catalog,
        max_active=50,
        status_filter=_exclude_even,
    )
    assert len(plan.active_tools) <= 24
    assert len(plan.active_tools) == 24
    excluded_names = {name for name, _ in plan.excluded_tools}
    assert excluded_names.isdisjoint(plan.active_tools)
    assert excluded_names.isdisjoint(plan.deferred_tools)


def test_default_status_filter_hook_applies_to_plain_router_and_clears_cleanly() -> None:
    catalog = _sample_catalog()
    router = DomainToolsetRouter()

    def _block_worldview(tool_name: str) -> Any:
        if tool_name.startswith("worldview_"):
            return SimpleNamespace(
                eligible=False,
                module="jaeger-worldview",
                health="disabled",
                reason="module jaeger-worldview is disabled",
            )
        return None

    set_default_status_filter(_block_worldview)
    assert get_default_status_filter() is _block_worldview

    filtered_plan = router.select("Focus worldview seismic events", available_tools=catalog)
    excluded_names = {name for name, _ in filtered_plan.excluded_tools}
    assert {"worldview_list_events", "worldview_focus_event", "worldview_set_layer_visibility"} <= excluded_names
    assert not any(t.startswith("worldview_") for t in filtered_plan.active_tools)
    assert not any(t.startswith("worldview_") for t in filtered_plan.deferred_tools)

    # Clearing restores default behavior
    set_default_status_filter(None)
    assert get_default_status_filter() is None

    restored_plan = router.select("Focus worldview seismic events", available_tools=catalog)
    assert restored_plan.excluded_tools == ()
    assert "worldview_list_events" in restored_plan.active_tools


def test_integration_with_real_module_status_service(tmp_path: Path) -> None:
    jaeger_status = pytest.importorskip("jaeger_status")
    from jaeger_contracts import Evidence, EvidenceKind, EvidenceOutcome

    graph = jaeger_status.ModuleGraph.from_repo(REPO_ROOT)
    ledger = jaeger_status.EvidenceLedger(tmp_path / "status.sqlite3")
    service = jaeger_status.ModuleStatusService(
        graph=graph,
        ledger=ledger,
        disabled_modules_provider=lambda: frozenset({"jaeger-worldview"}),
        not_installed_modules_provider=lambda: frozenset({"jaeger-youtube"}),
    )

    try:
        # Record failing evidence for jaeger-droid and healthy evidence for jaeger-browser
        droid_node = graph.get_node("jaeger-droid")
        browser_node = graph.get_node("jaeger-browser")
        assert droid_node is not None
        assert browser_node is not None

        now = time.time()
        service.record_evidence(
            Evidence(
                evidence_id="ev-droid-fail-1",
                module="jaeger-droid",
                kind=EvidenceKind.PACKAGE_TEST_RESULT,
                source="pytest",
                outcome=EvidenceOutcome.FAIL,
                commit_sha="test-sha",
                package_hash=droid_node.content_hash,
                timestamp=now,
                producer="test",
                receipt_ref="receipt-droid-fail",
                details={"passed": 0, "failed": 1, "exit_code": 1},
            )
        )
        service.record_evidence(
            Evidence(
                evidence_id="ev-browser-pass-1",
                module="jaeger-browser",
                kind=EvidenceKind.PACKAGE_TEST_RESULT,
                source="pytest",
                outcome=EvidenceOutcome.PASS,
                commit_sha="test-sha",
                package_hash=browser_node.content_hash,
                timestamp=now,
                producer="test",
                receipt_ref="receipt-browser-pass",
                details={"passed": 5, "failed": 0, "exit_code": 0},
            )
        )

        catalog = [
            "tool_search",
            "tool_describe",
            "tool_call",
            "self_health",
            "ask_user",
            "droid_look",
            "worldview_list_events",
            "youtube_watch_video",
            "browser_verify_local",
            "read_file",  # unmapped/unknown module -> kept
        ]

        set_default_status_filter(service)
        router = DomainToolsetRouter()
        plan = router.select(
            "Verify the browser page, check worldview, droid camera, and youtube",
            available_tools=catalog,
        )

        excluded_map = dict(plan.excluded_tools)
        assert "droid_look" in excluded_map and "failing" in excluded_map["droid_look"]
        assert "worldview_list_events" in excluded_map and "disabled" in excluded_map["worldview_list_events"]
        assert "youtube_watch_video" in excluded_map and "not_installed" in excluded_map["youtube_watch_video"]

        for name in ("droid_look", "worldview_list_events", "youtube_watch_video"):
            assert name not in plan.active_tools
            assert name not in plan.deferred_tools

        # Healthy and unmapped/unknown tools remain available
        available_in_plan = set(plan.active_tools) | set(plan.deferred_tools)
        assert "browser_verify_local" in available_in_plan
        assert "read_file" in available_in_plan
    finally:
        set_default_status_filter(None)
        ledger.close()
