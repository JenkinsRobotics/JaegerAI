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


def test_work_safe_labels_publish_step_title_tool_and_file_without_private_text(tmp_path: Path) -> None:
    from jaeger_orchestration import TaskBoard, create_project_plan
    from jaeger_gateway.runtime_modules.live_work_wiring import snapshot_for_runtime

    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    bus = GlobalEventBus()
    board = TaskBoard(tmp_path / "board")
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *a, **k: {"content": "ok"})
    rt = SimpleNamespace(
        store=store, hub=hub, global_bus=bus, coordinator=coordinator,
        state_dir=tmp_path, module_status=None, task_board=board, subagents=None,
    )
    try:
        install_live_work(rt)
        plan = create_project_plan(
            board,
            project_id="proj_safe",
            title="Safe Labels Plan",
            owner="jaeger",
            steps=[{
                "key": "step1",
                "title": "Audit gateway modules",
                "brief": "Inspect files",
                "owner": "jaeger",
                "deliverables": ["report.md"],
            }],
            auto_run=True,
        )
        step_id = plan["item_ids"][0]
        board.move(step_id, "take", bot_id="jaeger")

        sid = store.create_session(title="Safe")["session_id"]
        gen = hub.open_generation(sid, request_id="req_safe")
        with coordinator._doorbell:
            coordinator._active_sessions.add(sid)
            coordinator._active_requests[sid] = "req_safe"
            coordinator._active_generations[sid] = gen

        secret_prompt = "secret-user-prompt-4411"
        secret_output = "secret-tool-output-8899"
        hub.publish(sid, "run.started", {"request_id": "req_safe", "prompt": secret_prompt}, generation=gen)
        hub.publish(
            sid,
            "tool.started",
            {"request_id": "req_safe", "call_id": "tc_safe", "tool": "read_file", "arguments": {"path": "src/app.py"}},
            generation=gen,
        )
        snap = snapshot_for_runtime(rt)
        assert snap["runs"], snap
        run0 = snap["runs"][0]
        assert run0["task"] == "Audit gateway modules"
        assert run0["agent"] == "jaeger"
        assert run0["status"] == "running"
        assert run0["step_id"] == step_id
        assert run0["current_tool"]["tool"] == "read_file"
        assert run0["current_tool"]["file"] == "src/app.py"
        assert run0["current_tool"]["summary"] == "read_file: src/app.py"

        hub.publish(
            sid,
            "tool.completed",
            {"request_id": "req_safe", "call_id": "tc_safe", "tool": "read_file", "ok": True, "output": secret_output},
            generation=gen,
        )
        events = [item for item in bus.recent(after_seq=0, limit=40) if str(item["event"]).startswith("work.")]
        blob = json.dumps(events, default=str) + json.dumps(snap, default=str)
        assert secret_prompt not in blob
        assert secret_output not in blob
        started = next(item for item in events if item["event"] == "work.run.started")
        assert started["payload"]["run"]["task"] == "Audit gateway modules"
        finished = next(item for item in events if item["event"] == "work.tool.finished")
        assert finished["payload"]["file"] == "src/app.py"
        assert finished["payload"]["output_preview"] == ""
    finally:
        coordinator.close()
