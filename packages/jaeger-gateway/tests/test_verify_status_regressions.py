"""Regression tests for verify-status.md R1-R4."""

from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

from jaeger_contracts import EvidenceOutcome
from jaeger_events import EventBus
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.modules import ModuleToggleRegistry
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.module_status_adapter import (
    MODULE_STATUS_FLAG,
    GatewayModuleStatusAdapter,
)
from jaeger_loop.toolsets import get_default_status_filter, set_default_status_filter
from jaeger_status.catalog import compute_package_content_hash
from jaeger_status import find_repo_root


def test_r1_same_size_same_mtime_edit_is_detected(tmp_path: Path) -> None:
    pkg_dir = tmp_path / "jaeger-sample"
    src_dir = pkg_dir / "src" / "jaeger_sample"
    src_dir.mkdir(parents=True)
    target = src_dir / "__init__.py"
    target.write_text("VALUE = 1\n", encoding="utf-8")
    before = target.stat()

    h1 = compute_package_content_hash(pkg_dir)
    assert compute_package_content_hash(pkg_dir) == h1

    target.write_text("VALUE = 2\n", encoding="utf-8")
    os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = target.stat()
    assert after.st_size == before.st_size
    assert after.st_mtime_ns == before.st_mtime_ns

    h2 = compute_package_content_hash(pkg_dir)
    assert h2 != h1


def _rt(tmp_path: Path, *, assignments=None, task_board=None) -> SimpleNamespace:
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    return SimpleNamespace(
        state_dir=state_dir,
        _runtime_source_root=find_repo_root(),
        _boot_git_commit="boot-sha-r",
        events=EventBus(name="r-events"),
        global_bus=GlobalEventBus(),
        modules=ModuleToggleRegistry(state_dir),
        assignments=assignments,
        task_board=task_board,
        tools=None,
        module_status=None,
    )


def test_r2_board_settled_reads_completion_artifacts_for_done_and_failed(tmp_path: Path) -> None:
    class FakeBoard:
        def get_item(self, item_id: str):
            if item_id in {"item-done", "item-failed"}:
                return SimpleNamespace(
                    item_id=item_id,
                    completion={"artifacts": ["packages/jaeger-memory/src/jaeger_memory/store.py"]},
                )
            return None

    rt = _rt(tmp_path, task_board=FakeBoard())
    adapter = GatewayModuleStatusAdapter(rt)
    adapter.attach_event_buses(rt)
    try:
        rt.global_bus.publish(
            "board.settled",
            {
                "item_id": "item-done",
                "assignment_id": "",
                "bot_id": "swe",
                "title": "Memory fix",
                "state": "done",
                "ok_tool_calls": 2,
                "steps": 3,
                "verification": {"status": "verified", "summary": "pytest green"},
                "summary": "done",
            },
        )
        done_rows = adapter.ledger.list_for_module("jaeger-memory")
        assert len(done_rows) == 1
        assert done_rows[0].outcome == EvidenceOutcome.PASS

        rt.global_bus.publish(
            "board.settled",
            {
                "item_id": "item-failed",
                "assignment_id": "",
                "bot_id": "swe",
                "title": "Memory fix",
                "state": "failed",
                "ok_tool_calls": 1,
                "steps": 2,
                "verification": {"status": "failed", "summary": "pytest red"},
                "summary": "failed",
            },
        )
        rows = adapter.ledger.list_for_module("jaeger-memory")
        assert len(rows) == 2
        assert {row.outcome for row in rows} == {EvidenceOutcome.PASS, EvidenceOutcome.FAIL}
    finally:
        adapter.close()


def test_r3_bridged_subagent_event_is_recorded_once(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv(MODULE_STATUS_FLAG, "1")

    class FakeAssignments:
        def get(self, aid: str):
            return None

        def list_assignments(self):
            return [
                SimpleNamespace(
                    assignment_id="assign-1",
                    agent_id="worker-fin-1",
                    evidence=SimpleNamespace(
                        verification={
                            "status": "verified",
                            "artifacts": ["packages/jaeger-finance/src/jaeger_finance/core.py"],
                        },
                        artifacts=["packages/jaeger-finance/src/jaeger_finance/core.py"],
                    ),
                )
            ]

    rt = _rt(tmp_path, assignments=FakeAssignments())

    def _bridge(ev) -> None:
        if str(getattr(ev, "event_type", "")) in {"subagent.completed", "subagent.failed"}:
            rt.global_bus.publish(ev.event_type, dict(ev.payload or {}))

    rt.events.subscribe("*", _bridge)
    adapter = GatewayModuleStatusAdapter(rt)
    adapter.attach_event_buses(rt)
    try:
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
        rows = adapter.ledger.list_for_module("jaeger-finance")
        assert len(rows) == 1
        assert rows[0].outcome == EvidenceOutcome.PASS
    finally:
        adapter.close()


def test_r4_flag_off_runtime_boot_clears_leftover_status_filter(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("JAEGER_MODULE_STATUS_ENABLED", "0")
    sentinel = object()
    previous = get_default_status_filter()
    set_default_status_filter(sentinel)
    rt = None
    try:
        rt = ModularGatewayRuntime(
            state_dir=tmp_path / "state",
            workspace=tmp_path / "ws",
            portable_core=True,
        )
        assert rt.module_status is None
        assert get_default_status_filter() is None
    finally:
        set_default_status_filter(previous)
        if rt is not None:
            rt.close()

