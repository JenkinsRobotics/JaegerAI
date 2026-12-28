"""Live Work deltas on the global bus must not carry prompts or tool output."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub
from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.runtime_modules.live_work_wiring import install_live_work


def test_work_deltas_omit_turn_prompt_and_tool_output(tmp_path: Path) -> None:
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
        gen = hub.open_generation(sid, request_id="req_priv")
        prompt = "private-prompt-marker-7f3a"
        contents = "private-file-contents-91bc"
        hub.publish(sid, "run.started", {"request_id": "req_priv", "prompt": prompt}, generation=gen)
        hub.publish(sid, "tool.started", {"request_id": "req_priv", "call_id": "tc1", "tool": "read_file", "arguments": {"path": "input.txt"}}, generation=gen)
        hub.publish(sid, "approval.requested", {"request_id": "req_priv", "prompt": prompt}, generation=gen)
        hub.publish(sid, "tool.completed", {"request_id": "req_priv", "call_id": "tc1", "tool": "read_file", "ok": True, "output": contents}, generation=gen)
        hub.publish(sid, "run.completed", {"request_id": "req_priv", "verdict": "complete"}, generation=gen)
        events = [item for item in bus.recent(after_seq=0, limit=40) if str(item["event"]).startswith("work.")]
        names = [item["event"] for item in events]
        assert "work.run.started" in names
        assert "work.tool.finished" in names
        blob = json.dumps(events, default=str)
        assert prompt not in blob
        assert contents not in blob
        started = next(item for item in events if item["event"] == "work.run.started")
        assert started["payload"]["run"]["task"] == ""
        assert started["payload"]["run"]["run_id"] == "req_priv"
        finished = next(item for item in events if item["event"] == "work.tool.finished")
        assert finished["payload"]["output_preview"] == ""
    finally:
        coordinator.close()


def test_subagent_task_label_is_preserved_on_work_deltas(tmp_path: Path) -> None:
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
        bus.publish("subagent.spawned", {"agent_id": "agent_1", "role": "reviewer", "task": "review the plan"})
        started = [item for item in bus.recent(after_seq=0, limit=40) if item["event"] == "work.run.started"]
        assert started and started[-1]["payload"]["run"]["kind"] == "subagent"
        assert started[-1]["payload"]["run"]["task"] == "review the plan"
    finally:
        coordinator.close()
