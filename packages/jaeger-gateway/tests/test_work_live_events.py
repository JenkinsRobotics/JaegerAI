"""Session hub events are republished as work.* on the global bus."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.runtime_modules.live_work_wiring import install_live_work


def test_hub_run_and_tool_events_republish_work_deltas(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    bus = GlobalEventBus()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *a, **k: {"content": "ok"})
    rt = SimpleNamespace(
        store=store, hub=hub, global_bus=bus, coordinator=coordinator,
        state_dir=tmp_path, module_status=None, task_board=None, subagents=None,
    )
    try:
        install_live_work(rt)
        sid = store.create_session(title="Live")["session_id"]
        gen = hub.open_generation(sid, request_id="req_live")
        hub.publish(sid, "run.started", {"request_id": "req_live", "prompt": "do work"}, generation=gen)
        hub.publish(sid, "tool.started", {"request_id": "req_live", "call_id": "tc1", "tool": "read_file", "arguments": {"path": "README.md"}}, generation=gen)
        hub.publish(sid, "tool.progress", {"request_id": "req_live", "call_id": "tc1", "message": "half", "fraction": 0.5}, generation=gen)
        hub.publish(sid, "tool.completed", {"request_id": "req_live", "call_id": "tc1", "tool": "read_file", "ok": True, "output": "done"}, generation=gen)
        hub.publish(sid, "run.completed", {"request_id": "req_live", "verdict": "complete"}, generation=gen)
        names = [item["event"] for item in bus.recent(after_seq=0, limit=40)]
        assert "work.run.started" in names
        assert "work.tool.started" in names
        assert "work.tool.progress" in names
        assert "work.tool.finished" in names
        assert "work.run.finished" in names
        seqs = [item["seq"] for item in bus.recent(after_seq=0, limit=40) if str(item["event"]).startswith("work.")]
        assert seqs == sorted(seqs)
        started = next(item for item in bus.recent(after_seq=0, limit=40) if item["event"] == "work.tool.started")
        assert started["payload"]["schema"] == "jaeger.work.live.v1"
        assert started["payload"]["tool"]["file"] == "README.md"
    finally:
        coordinator.close()


def test_self_repair_apply_publishes_receipt_recorded(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    bus = GlobalEventBus()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *a, **k: {"content": "ok"})
    rt = SimpleNamespace(
        store=store, hub=hub, global_bus=bus, coordinator=coordinator,
        state_dir=tmp_path, module_status=None, task_board=None, subagents=None,
    )
    try:
        install_live_work(rt)
        bus.publish("self_repair.completed", {"repair_id": "rep1", "status": "applied"})
        names = [item["event"] for item in bus.recent(after_seq=0, limit=40)]
        assert "work.receipt.recorded" in names
    finally:
        coordinator.close()
