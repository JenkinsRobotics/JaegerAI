"""Regression tests for audit-wiring.md defects D1-D9 and D11-D14."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from jaeger_contracts import Evidence, EvidenceKind, EvidenceOutcome, HealthState
from jaeger_events import EventBus
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.modules import MODULE_SPECS, ModuleToggleRegistry
from jaeger_gateway.runtime_modules.module_status_adapter import (
    MODULE_STATUS_FLAG,
    TOGGLE_TO_PACKAGES,
    GatewayModuleStatusAdapter,
    init_module_status_adapter,
)
from jaeger_gateway.runtime_modules.task_continuity import ScopedToolsetRouter
from jaeger_loop.toolsets import (
    DomainToolsetRouter,
    get_default_status_filter,
    set_default_status_filter,
)
from jaeger_status import EvidenceLedger, ModuleGraph, ModuleStatusService, StatusEventIngestor, find_repo_root


def _make_rt(tmp_path: Path, *, commit_sha: str = "boot-sha-1234", assignments=None, task_board=None, tools=None) -> SimpleNamespace:
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(
        state_dir=state_dir,
        _runtime_source_root=find_repo_root(),
        _boot_git_commit=commit_sha,
        events=EventBus(name="test-events"),
        global_bus=GlobalEventBus(),
        modules=ModuleToggleRegistry(state_dir),
        assignments=assignments,
        task_board=task_board,
        tools=tools,
        module_status=None,
    )


def test_d1_real_runtime_event_payloads_produce_evidence(tmp_path: Path) -> None:
    class FakeAssignments:
        def __init__(self) -> None:
            self._items = {
                "assign-1": SimpleNamespace(
                    assignment_id="assign-1",
                    agent_id="worker-fin-1",
                    evidence=SimpleNamespace(
                        verification={
                            "status": "verified",
                            "artifacts": ["packages/jaeger-finance/src/jaeger_finance/core.py"],
                        },
                        artifacts=["packages/jaeger-finance/src/jaeger_finance/core.py"],
                    ),
                ),
                "assign-no-rcpt": SimpleNamespace(
                    assignment_id="assign-no-rcpt",
                    agent_id="worker-unverified",
                    evidence=SimpleNamespace(verification={}, artifacts=[]),
                ),
            }
        def get(self, aid: str):
            return self._items.get(aid)
        def list_assignments(self):
            return list(self._items.values())

    class FakeBoard:
        def get_item(self, item_id: str):
            if item_id == "item-42":
                return SimpleNamespace(
                    item_id="item-42",
                    deliverables=["packages/jaeger-travel/src/jaeger_travel/service.py"],
                )
            return None

    rt = _make_rt(tmp_path, assignments=FakeAssignments(), task_board=FakeBoard())
    repair_dir = rt.state_dir / "self_repair"
    repair_dir.mkdir(parents=True, exist_ok=True)
    (repair_dir / "rep-77.plan.json").write_text(
        json.dumps({"changed_files": ["packages/jaeger-shopping/src/jaeger_shopping/core.py"]}),
        encoding="utf-8",
    )

    adapter = GatewayModuleStatusAdapter(rt)
    adapter.attach_event_buses(rt)
    try:
        # Real orchestrator.py subagent.completed payload (no receipt/module in event itself)
        rt.events.publish(
            "subagent.completed",
            {
                "agent_id": "worker-fin-1",
                "role": "coder",
                "goal_id": "g1",
                "verdict": "completed",
                "steps": 4,
                "title": "Fix finance",
                "summary": "Done",
                "ts": time.time(),
            },
            session_id="parent-1",
        )
        fin_ev = adapter.ledger.list_for_module("jaeger-finance")
        assert len(fin_ev) == 1
        assert fin_ev[0].outcome == EvidenceOutcome.PASS

        # Real subagent.completed with NO receipt on assignment -> dropped
        count_before = adapter.ledger.count()
        rt.events.publish(
            "subagent.completed",
            {"agent_id": "worker-unverified", "verdict": "completed", "ts": time.time()},
            session_id="parent-1",
        )
        assert adapter.ledger.count() == count_before

        # Real board_worker_coordinator.py board.settled payload
        rt.global_bus.publish(
            "board.settled",
            {
                "item_id": "item-42",
                "assignment_id": "assign-42",
                "bot_id": "swe",
                "title": "Travel fix",
                "state": "done",
                "ok_tool_calls": 3,
                "steps": 5,
                "verification": {"status": "verified", "summary": "pytest green"},
                "summary": "All checks passed",
            },
        )
        travel_ev = adapter.ledger.list_for_module("jaeger-travel")
        assert len(travel_ev) == 1
        assert travel_ev[0].outcome == EvidenceOutcome.PASS

        # Real self_repair_watchdog.py self_repair.rolled_back payload
        rt.global_bus.publish(
            "self_repair.rolled_back",
            {"repair_id": "rep-77", "status": "rolled_back"},
        )
        shop_ev = adapter.ledger.list_for_module("jaeger-shopping")
        assert len(shop_ev) == 1
        assert shop_ev[0].outcome == EvidenceOutcome.FAIL
    finally:
        adapter.close()


def test_d2_and_d3_startup_ingests_on_disk_receipts_as_stale_not_current(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv(MODULE_STATUS_FLAG, "1")
    rt = _make_rt(tmp_path, commit_sha="current-boot-commit-not-8ac9755c")
    adapter = init_module_status_adapter(rt)
    assert adapter is not None
    try:
        assert adapter.ledger.count() > 0
        gw_records = adapter.ledger.list_for_module("jaeger-gateway")
        assert len(gw_records) >= 1
        # D3 + VH-2: each historical receipt must carry the jaeger-gateway package hash
        # as of that receipt's own commit. An empty hash is allowed only when that
        # commit is genuinely unavailable. A missing hash must not pass by inequality.
        root = find_repo_root()
        node = adapter.graph.get_node("jaeger-gateway")
        assert node is not None
        current_gw_hash = adapter.graph.compute_package_hash("jaeger-gateway")
        checked = 0
        for ev in gw_records:
            commit = str(ev.commit_sha or "").strip()
            assert commit, f"receipt {ev.receipt_ref} has no commit"
            expected = adapter.graph.compute_package_hash_at_commit("jaeger-gateway", commit)
            present = subprocess.run(
                ["git", "-C", str(root), "cat-file", "-e", commit + "^{commit}"],
                capture_output=True,
                check=False,
            ).returncode == 0
            if present:
                assert expected, f"commit {commit} is present but its package hash could not be computed"
                assert ev.package_hash == expected, (
                    f"receipt {ev.receipt_ref} hash {ev.package_hash!r} != package hash at {commit} {expected!r}"
                )
                assert ev.package_hash != current_gw_hash
            else:
                assert expected == ""
                assert ev.package_hash == ""
            checked += 1
        assert checked == len(gw_records)
        gw_status = adapter.service.status_answer("jaeger-gateway")[0]
        assert gw_status.health == HealthState.STALE
    finally:
        adapter.close()


def test_d4_restart_seq_reset_does_not_drop_new_events(tmp_path: Path) -> None:
    db_path = tmp_path / "module_status.sqlite3"
    graph = ModuleGraph.from_repo(find_repo_root())
    # Boot 1: seq=1 PASS
    with EvidenceLedger(db_path) as ledger1:
        bus1 = EventBus(name="boot1")
        ing1 = StatusEventIngestor(graph=graph, ledger=ledger1, commit_sha="sha-1")
        unsub1 = ing1.attach(bus1, bus_id="loop")
        bus1.publish(
            "subagent.completed",
            {"module": "jaeger-finance", "receipt_id": "r-old", "outcome": "pass"},
            session_id="default",
        )
        unsub1()
        assert ledger1.count() == 1

    # Boot 2: fresh EventBus starts at seq=1 again, publishes FAIL
    with EvidenceLedger(db_path) as ledger2:
        bus2 = EventBus(name="boot2")
        ing2 = StatusEventIngestor(graph=graph, ledger=ledger2, commit_sha="sha-1")
        unsub2 = ing2.attach(bus2, bus_id="loop")
        bus2.publish(
            "subagent.failed",
            {"module": "jaeger-finance", "receipt_id": "r-new", "outcome": "fail"},
            session_id="default",
        )
        unsub2()
        assert ledger2.count() == 2
        svc = ModuleStatusService(graph=graph, ledger=ledger2)
        assert svc.status_answer("jaeger-finance")[0].health == HealthState.FAILING


def test_d5_replays_non_default_sessions_and_global_bus_history(tmp_path: Path) -> None:
    rt = _make_rt(tmp_path)
    # Publish BEFORE attaching adapter on both a non-default session and global_bus
    rt.events.publish(
        "package.test_result",
        {
            "module": "jaeger-finance",
            "command": "pytest packages/jaeger-finance",
            "passed": 3,
            "failed": 0,
            "exit_code": 0,
            "receipt_ref": "rcpt-parent",
        },
        session_id="parent-session-42",
    )
    rt.global_bus.publish(
        "package.test_result",
        {
            "module": "jaeger-travel",
            "command": "pytest packages/jaeger-travel",
            "passed": 2,
            "failed": 0,
            "exit_code": 0,
            "receipt_ref": "rcpt-global",
        },
    )

    adapter = GatewayModuleStatusAdapter(rt)
    adapter.attach_event_buses(rt)
    try:
        assert len(adapter.ledger.list_for_module("jaeger-finance")) == 1
        assert len(adapter.ledger.list_for_module("jaeger-travel")) == 1
    finally:
        adapter.close()


def test_d6_receipt_enforcement_and_no_default_pass(tmp_path: Path) -> None:
    graph = ModuleGraph.from_repo(find_repo_root())
    with EvidenceLedger(":memory:") as ledger:
        ing = StatusEventIngestor(graph=graph, ledger=ledger, commit_sha="sha-1", verify_receipt_refs=True)
        # Empty check dict [{}] rejected
        assert ing.ingest_event(
            "board.settled",
            {"module": "jaeger-memory", "state": "done", "verification": {"checks": [{}]}},
        ) == ()
        # Unresolved bare receipt_id with missing outcome rejected
        assert ing.ingest_event(
            "assignment.result",
            {"module": "jaeger-memory", "receipt_id": "whatever"},
        ) == ()
        # state=failed records FAIL, not PASS
        ev = ing.ingest_event(
            "board.settled",
            {
                "module": "jaeger-memory",
                "state": "failed",
                "verification": {"status": "failed", "checks": [{"name": "pytest", "ok": False}]},
            },
        )
        assert len(ev) == 1
        assert ev[0].outcome == EvidenceOutcome.FAIL
        # Receipt file with unknown outcome is rejected
        bad_rcpt = tmp_path / "bad.json"
        bad_rcpt.write_text(json.dumps({"receipt_id": "r-bad", "outcome": "mystery"}), encoding="utf-8")
        assert ing.ingest_receipt_file(bad_rcpt, modules=("jaeger-memory",)) == ()


def test_d7_scoped_router_and_promote_respect_status_exclusions(tmp_path: Path) -> None:
    graph = ModuleGraph.from_repo(find_repo_root())
    fin_hash = graph.compute_package_hash("jaeger-finance")
    with EvidenceLedger(":memory:") as ledger:
        svc = ModuleStatusService(graph=graph, ledger=ledger)
        svc.record_evidence(
            Evidence(
                evidence_id="",
                module="jaeger-finance",
                kind=EvidenceKind.PACKAGE_TEST_RESULT,
                source="pytest",
                outcome=EvidenceOutcome.FAIL,
                commit_sha="sha-1",
                package_hash=fin_hash,
                timestamp=time.time(),
                producer="test",
            )
        )
        prev = get_default_status_filter()
        set_default_status_filter(svc)
        try:
            base = DomainToolsetRouter()
            catalog = ["tool_search", "tool_describe", "tool_call", "self_health", "ask_user", "read_file", "finance_overview", "finance_propose_mutation"]
            scoped = ScopedToolsetRouter(base, promoted=("read_file", "finance_overview"))
            plan = scoped.select("check finance", available_tools=catalog)
            assert "finance_overview" not in plan.active_tools
            assert "finance_overview" not in plan.deferred_tools
            assert "finance_propose_mutation" not in plan.deferred_tools
            assert "finance_overview" in dict(plan.excluded_tools)
        finally:
            set_default_status_filter(prev)


def test_d8_and_d9_tool_source_mapping_and_real_toggle_ids(tmp_path: Path) -> None:
    # D9: every key in TOGGLE_TO_PACKAGES exists in MODULE_SPECS
    for toggle_id in TOGGLE_TO_PACKAGES:
        assert toggle_id in MODULE_SPECS, f"Unknown toggle id in TOGGLE_TO_PACKAGES: {toggle_id}"

    class FakeTools:
        _specs = {
            "live_vision_start": SimpleNamespace(source="jaeger-vision"),
            "inspect_image": SimpleNamespace(source="jaeger-vision"),
            "audio_output": SimpleNamespace(source="jaeger-droid"),
            "remember_person": SimpleNamespace(source="jaeger-droid"),
            "nexus_control": SimpleNamespace(source="jaeger-hardware"),
            "media_archive": SimpleNamespace(source="jaeger-youtube"),
            "browser_verify_local": SimpleNamespace(source="jaeger-tools"),
        }

    rt = _make_rt(tmp_path, tools=FakeTools())
    rt.modules.set_module("live_vision", False)
    rt.modules.set_module("people_recognition", False)
    rt.modules.set_module("camera_gimbal", False)
    rt.modules.set_module("youtube_studio", False)
    rt.modules.set_module("voice_duplex", False)

    adapter = GatewayModuleStatusAdapter(rt)
    try:
        for tool_name in ("live_vision_start", "inspect_image", "audio_output", "remember_person", "nexus_control", "media_archive"):
            elig = adapter.service.tool_eligibility(tool_name)
            assert elig.eligible is False, f"{tool_name} should be ineligible when its module is disabled"
            assert elig.health == HealthState.DISABLED
        assert adapter.service.tool_eligibility("browser_verify_local").module == "jaeger-tools"
        assert adapter.service.status_answer("jaeger-realtime")[0].health == HealthState.DISABLED
        assert adapter.service.status_answer("jaeger-wake")[0].health == HealthState.DISABLED
    finally:
        adapter.close()


def test_d11_and_d13_proposal_timestamp_and_flag_off_clears_filter(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv(MODULE_STATUS_FLAG, "1")
    rt = _make_rt(tmp_path)
    adapter = init_module_status_adapter(rt)
    assert adapter is not None
    try:
        proposals = adapter.learning_gap_proposals()
        assert len(proposals) > 0
        assert proposals[0]["evidence"]["first_seen_at"] > 0
        assert get_default_status_filter() is adapter.service

        # D13: flag-off init clears process-wide status filter
        monkeypatch.setenv(MODULE_STATUS_FLAG, "0")
        assert init_module_status_adapter(rt) is None
        assert get_default_status_filter() is None
    finally:
        adapter.close()


def test_d14_flag_off_import_does_not_load_jaeger_status() -> None:
    repo = find_repo_root()
    pkg_srcs = ":".join(sorted(str(p) for p in (repo / "packages").glob("*/src")) + [str(repo)])
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            "import sys; import jaeger_gateway.runtime_modules.runtime_bootstrap; assert 'jaeger_status' not in sys.modules",
        ],
        env={"PATH": "/usr/bin:/bin", "PYTHONPATH": pkg_srcs, "JAEGER_MODULE_STATUS_ENABLED": "0"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
