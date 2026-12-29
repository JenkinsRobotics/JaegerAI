"""Peer-verify regressions: current tool, health deltas, receipts, waiting approval."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from jaeger_events import EventBus
from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.modules import ModuleToggleRegistry
from jaeger_gateway.runtime_modules.live_work_wiring import install_live_work, snapshot_for_runtime
from jaeger_gateway.runtime_modules.module_status_adapter import init_module_status_adapter
from jaeger_gateway.runtime_modules.self_repair_service import self_repair_prepare, self_repair_tool
from jaeger_orchestration import TaskBoard, complete_project_step, create_project_plan
from jaeger_tools import ToolRegistry
from jaeger_tools.worktree_pool import WorktreePool

REPO_ROOT = Path(__file__).resolve().parents[3]


def _runtime(tmp_path: Path, **extra: Any) -> Any:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    bus = GlobalEventBus()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *a, **k: {"content": "ok", "verdict": "complete"})
    rt = SimpleNamespace(
        store=store,
        hub=hub,
        global_bus=bus,
        coordinator=coordinator,
        state_dir=tmp_path,
        module_status=None,
        task_board=None,
        subagents=None,
        **extra,
    )
    return rt


def _work_events(bus: GlobalEventBus, name: str) -> list[dict[str, Any]]:
    return [item for item in bus.recent(after_seq=0, limit=40) if item["event"] == name]


def test_snapshot_current_tool_tracks_open_hub_tool(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    try:
        install_live_work(rt)
        sid = rt.store.create_session(title="Tool")["session_id"]
        gen = rt.hub.open_generation(sid, request_id="req_tool")
        with rt.coordinator._doorbell:
            rt.coordinator._active_sessions.add(sid)
            rt.coordinator._active_requests[sid] = "req_tool"
            rt.coordinator._active_generations[sid] = gen
        rt.hub.publish(sid, "run.started", {"request_id": "req_tool", "prompt": "read"}, generation=gen)
        rt.hub.publish(
            sid,
            "tool.started",
            {"request_id": "req_tool", "call_id": "c1", "tool": "read_file", "arguments": {"path": "x.py"}},
            generation=gen,
        )
        snap = snapshot_for_runtime(rt)
        assert snap["runs"], snap
        assert snap["runs"][0]["current_tool"] is not None
        assert snap["runs"][0]["current_tool"]["file"] == "x.py"
        assert snap["runs"][0]["current_tool"]["tool"] == "read_file"
        rt.hub.publish(
            sid,
            "tool.completed",
            {"request_id": "req_tool", "call_id": "c1", "tool": "read_file", "ok": True, "output": "done"},
            generation=gen,
        )
        cleared = snapshot_for_runtime(rt)
        assert cleared["runs"][0]["current_tool"] is None
        rt.hub.publish(
            sid,
            "tool.started",
            {"request_id": "req_tool", "call_id": "c2", "tool": "write_file", "arguments": {"path": "y.py"}},
            generation=gen,
        )
        again = snapshot_for_runtime(rt)
        assert again["runs"][0]["current_tool"]["file"] == "y.py"
        rt.hub.publish(
            sid,
            "tool.failed",
            {"request_id": "req_tool", "call_id": "c2", "tool": "write_file", "ok": False, "output": "no"},
            generation=gen,
        )
        assert snapshot_for_runtime(rt)["runs"][0]["current_tool"] is None
    finally:
        rt.coordinator.close()


def test_waiting_approval_survives_snapshot(tmp_path: Path) -> None:
    rt = _runtime(tmp_path)
    try:
        install_live_work(rt)
        sid = rt.store.create_session(title="Wait")["session_id"]
        gen = rt.hub.open_generation(sid, request_id="req_wait")
        with rt.coordinator._doorbell:
            rt.coordinator._active_sessions.add(sid)
            rt.coordinator._active_requests[sid] = "req_wait"
            rt.coordinator._active_generations[sid] = gen
        rt.hub.publish(sid, "approval.requested", {"request_id": "req_wait"}, generation=gen)
        snap = snapshot_for_runtime(rt)
        assert snap["runs"][0]["status"] == "waiting_approval"
        rt.hub.publish(sid, "approval.resolved", {"request_id": "req_wait"}, generation=gen)
        assert snapshot_for_runtime(rt)["runs"][0]["status"] == "running"
    finally:
        rt.coordinator.close()


def test_ledger_ingestion_publishes_health_changed(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("JAEGER_MODULE_STATUS_ENABLED", "1")
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    rt = _runtime(
        tmp_path,
        workspace=workspace,
        portable_core=False,
        _runtime_source_root=REPO_ROOT,
        _boot_git_commit="test-commit-sha",
        events=EventBus(),
        modules=ModuleToggleRegistry(state_dir),
        tools=ToolRegistry(workspace=workspace),
    )
    rt.state_dir = state_dir
    try:
        adapter = init_module_status_adapter(rt)
        assert adapter is not None
        install_live_work(rt)
        before = snapshot_for_runtime(rt)["health"]
        for i in range(3):
            rt.global_bus.publish(
                "self_repair.rolled_back",
                {"repair_id": f"rep-health-{i}", "module": "jaeger-gateway", "status": "rolled_back"},
            )
        changed = _work_events(rt.global_bus, "work.health.changed")
        after = snapshot_for_runtime(rt)["health"]
        assert changed, {"before": before, "after": after, "events": [e["event"] for e in rt.global_bus.recent(after_seq=0, limit=40)]}
        payload = changed[-1]["payload"]
        assert payload["schema"] == "jaeger.work.live.v1"
        assert "module" in payload and "counts" in payload
    finally:
        rt.coordinator.close()
        if getattr(rt, "module_status", None) is not None:
            rt.module_status.close()


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        cwd=str(repo),
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )


def test_verify_and_peer_verify_publish_receipts(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-b", "master")
    (repo / "app_mod.py").write_text("VALUE = 'v1'\n", encoding="utf-8")
    (repo / "test_app_mod.py").write_text(
        "import app_mod\ndef test_value():\n    assert isinstance(app_mod.VALUE, str)\n",
        encoding="utf-8",
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", "initial")
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    rt = _runtime(tmp_path)
    rt.state_dir = state_dir
    rt.workspace = repo
    rt._runtime_source_root = repo
    rt.worktree_pool = WorktreePool(base_dir=state_dir / "wt_cache", db_path=state_dir / "worktree_pool.sqlite3")
    rt.governor = SimpleNamespace(snapshot=lambda: {"estop_active": False})
    try:
        install_live_work(rt)
        prep = self_repair_prepare(rt, slug="receipt", skip_editable_check=True)
        assert prep["ok"] is True
        assert _work_events(rt.global_bus, "work.receipt.recorded") == []
        wt = Path(prep["worktree_path"])
        (wt / "app_mod.py").write_text("VALUE = 'v2'\n", encoding="utf-8")
        verified = self_repair_tool(rt, {
            "action": "verify",
            "repair_id": prep["repair_id"],
            "test_paths": ["test_app_mod.py"],
            "verify_level": "minimal",
        })
        assert verified["ok"] is True, verified
        receipts = _work_events(rt.global_bus, "work.receipt.recorded")
        kinds = [item["payload"]["receipt"]["kind"] for item in receipts]
        assert "self_repair_verify" in kinds, receipts
        peer = self_repair_tool(rt, {
            "action": "peer_verify",
            "repair_id": prep["repair_id"],
            "verifier": "reviewer",
            "verdict": "approved",
        })
        assert peer["ok"] is True, peer
        kinds = [item["payload"]["receipt"]["kind"] for item in _work_events(rt.global_bus, "work.receipt.recorded")]
        assert "self_repair_peer" in kinds, kinds
    finally:
        rt.coordinator.close()


def test_step_verify_publishes_receipt_and_pending_is_not_fail(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path / "board")
    ws = tmp_path / "ws"
    ws.mkdir()
    rt = _runtime(tmp_path)
    rt.task_board = board
    try:
        install_live_work(rt)
        plan = create_project_plan(
            board,
            project_id="proj_live",
            title="Live",
            owner="coder",
            steps=[{
                "key": "design",
                "title": "Write spec",
                "brief": "Produce docs/spec.md",
                "owner": "coder",
                "deliverables": ["docs/spec.md"],
            }],
            auto_run=True,
        )
        item_id = plan["item_ids"][0]
        board.move(item_id, "take", bot_id="coder")
        item = board.get(item_id)
        assert item is not None
        item.verification = {"status": "pending"}
        pending_rows = snapshot_for_runtime(rt)["receipts"]
        assert all(row["subject"] != item_id for row in pending_rows)
        (ws / "docs").mkdir()
        (ws / "docs/spec.md").write_text("# Spec\n", encoding="utf-8")
        result = complete_project_step(board, item_id, workspace=ws, summary="Done")
        assert result["ok"] is True, result
        kinds = [item["payload"]["receipt"]["kind"] for item in _work_events(rt.global_bus, "work.receipt.recorded")]
        assert "step_verify" in kinds, kinds
        step_receipts = [row for row in snapshot_for_runtime(rt)["receipts"] if row["kind"] == "step_verify"]
        assert step_receipts and step_receipts[0]["outcome"] == "pass"
    finally:
        rt.coordinator.close()


def test_health_refresh_skips_full_snapshot_and_handles_concurrent_writes(
    tmp_path: Path, monkeypatch
) -> None:
    import threading
    from jaeger_gateway.runtime_modules import live_work_wiring as wiring

    monkeypatch.setenv("JAEGER_MODULE_STATUS_ENABLED", "1")
    rt = _runtime(tmp_path)
    state = {"health": "unknown"}

    class _StubService:
        def status_answer(self):
            return [{"module": "jaeger-status", "health": state["health"], "maturity": "unit_tested", "reasons": ()}]

    rt.module_status = SimpleNamespace(service=_StubService(), ledger=None)
    try:
        install_live_work(rt)
        monkeypatch.setattr(
            wiring,
            "build_live_work_snapshot",
            lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("full snapshot should not run on health refresh")),
        )
        entered = threading.Event()
        release = threading.Event()
        orig_refresh = wiring._refresh_health_deltas
        calls = 0

        def _gated_refresh(target):
            nonlocal calls
            calls += 1
            if calls == 1:
                entered.set()
                release.wait(timeout=5)
            return orig_refresh(target)

        monkeypatch.setattr(wiring, "_refresh_health_deltas", _gated_refresh)
        state["health"] = "healthy"
        t1 = threading.Thread(target=wiring._after_evidence_write, args=(rt,))
        t1.start()
        assert entered.wait(timeout=5)
        state["health"] = "failing"
        wiring._after_evidence_write(rt)
        release.set()
        t1.join(timeout=5)
        assert calls == 2
        events = _work_events(rt.global_bus, "work.health.changed")
        assert events and events[-1]["payload"]["module"]["status_health"] == "failing"
    finally:
        rt.coordinator.close()


def test_receipt_refresh_lock_prevents_duplicates_and_routes_per_runtime(
    tmp_path: Path, monkeypatch
) -> None:
    import threading
    from jaeger_gateway.runtime_modules import live_work_wiring as wiring

    rt1 = _runtime(tmp_path / "rt1")
    rt2 = _runtime(tmp_path / "rt2")
    try:
        install_live_work(rt1)
        install_live_work(rt2)
        assert wiring._resolve_repair_target((rt1,), {}, rt2) is rt1
        assert wiring._resolve_repair_target((), {"rt": rt1}, rt2) is rt1

        rows = [{
            "receipt_id": "rcpt-1",
            "kind": "self_repair_verify",
            "subject": "rep-1",
            "outcome": "pass",
            "verifier": "tester",
            "checks": ["pytest"],
            "recorded_at": 100.0,
        }]
        monkeypatch.setattr(wiring, "_receipts", lambda _rt, _limit: list(rows))
        barrier = threading.Barrier(4)

        def _worker():
            barrier.wait(timeout=5)
            wiring.refresh_receipt_deltas(rt1)

        threads = [threading.Thread(target=_worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)
        recorded = _work_events(rt1.global_bus, "work.receipt.recorded")
        assert len(recorded) == 1

        # Evict rcpt-1 from top window then re-introduce it with same marker -> no duplicate emit
        rows[:] = []
        wiring.refresh_receipt_deltas(rt1)
        rows[:] = [{
            "receipt_id": "rcpt-1",
            "kind": "self_repair_verify",
            "subject": "rep-1",
            "outcome": "pass",
            "verifier": "tester",
            "checks": ["pytest"],
            "recorded_at": 100.0,
        }]
        wiring.refresh_receipt_deltas(rt1)
        assert len(_work_events(rt1.global_bus, "work.receipt.recorded")) == 1
    finally:
        rt1.coordinator.close()
        rt2.coordinator.close()
