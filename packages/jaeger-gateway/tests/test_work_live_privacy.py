"""Live Work deltas on the global bus must not carry prompts or tool output."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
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
    from jaeger_gateway.runtime_modules.live_work_wiring import snapshot_for_runtime
    from jaeger_orchestration import TaskBoard, create_project_plan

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


@pytest.mark.asyncio
async def test_tool_progress_omits_free_text_from_live_work_and_recent_events(tmp_path: Path) -> None:
    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway import create_gateway_app
    from jaeger_gateway.auth import GatewayAuthPolicy
    from jaeger_gateway.runtime_modules.live_work_sources import open_tools_map

    store = GatewayStore(tmp_path / "gw.sqlite3")
    hub = SessionEventHub()
    bus = GlobalEventBus()
    coordinator = RunCoordinator(store=store, hub=hub, executor=lambda *a, **k: {"content": "ok"})
    rt = SimpleNamespace(
        store=store, hub=hub, global_bus=bus, coordinator=coordinator,
        state_dir=tmp_path, module_status=None, task_board=None, subagents=None,
    )
    message_canary = "CANARY_TOOL_PROGRESS_MESSAGE_4d91"
    progress_canary = "CANARY_TOOL_PROGRESS_FIELD_8b27"

    def assert_private(value: Any) -> None:
        blob = json.dumps(value, default=str)
        assert message_canary not in blob
        assert progress_canary not in blob

    try:
        install_live_work(rt)
        app = create_gateway_app(
            store=store, coordinator=coordinator, hub=hub, global_bus=bus,
            auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
        )
        sid = store.create_session(title="Progress privacy")["session_id"]
        gen = hub.open_generation(sid, request_id="req_progress")
        with coordinator._doorbell:
            coordinator._active_sessions.add(sid)
            coordinator._active_requests[sid] = "req_progress"
            coordinator._active_generations[sid] = gen

        async with TestClient(TestServer(app)) as client:
            async def fetch_both() -> tuple[Any, Any]:
                live = await client.get("/v1/work/live")
                recent = await client.get("/v1/events/recent")
                assert live.status == 200
                assert recent.status == 200
                live_body = await live.json()
                recent_body = await recent.json()
                assert_private(live_body)
                assert_private(recent_body)
                return live_body["snapshot"], recent_body

            hub.publish(sid, "run.started", {"request_id": "req_progress"}, generation=gen)
            hub.publish(
                sid, "tool.started",
                {"request_id": "req_progress", "call_id": "tc_progress", "tool": "shell"},
                generation=gen,
            )
            cases = [
                ({"message": message_canary, "fraction": 0.5}, ""),
                ({"progress": progress_canary, "fraction": 0.6}, ""),
                ({"message": message_canary, "progress": progress_canary, "fraction": 0.7}, ""),
                ({"message": message_canary, "fraction": progress_canary}, ""),
                ({"message": "working", "fraction": 0.8}, "working"),
                ({"progress": "finishing", "fraction": 0.9}, "finishing"),
            ]
            for update, expected in cases:
                hub.publish(
                    sid, "tool.progress",
                    {"request_id": "req_progress", "call_id": "tc_progress", **update},
                    generation=gen,
                )
                slot = open_tools_map(rt)[sid]["tc_progress"]
                assert_private(slot)
                assert slot["progress"] == expected
                snapshot, recent = await fetch_both()
                assert snapshot["runs"], snapshot
                current = snapshot["runs"][0]["current_tool"]
                assert current["tool"] == "shell"
                assert current["progress"] == expected
                expected_fraction = update["fraction"] if isinstance(update["fraction"], float) else None
                assert current["fraction"] == expected_fraction
                deltas = [
                    item for item in bus.recent(after_seq=0, limit=100)
                    if item["event"] == "work.tool.progress"
                ]
                assert_private(deltas)
                assert deltas[-1]["payload"]["progress"] == expected
                assert deltas[-1]["payload"]["fraction"] == expected_fraction
                assert "work.tool.progress" in json.dumps(recent)

            hub.publish(
                sid, "tool.completed",
                {"request_id": "req_progress", "call_id": "tc_progress", "tool": "shell", "ok": True},
                generation=gen,
            )
            await fetch_both()
    finally:
        coordinator.close()
