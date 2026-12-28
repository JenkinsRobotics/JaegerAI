"""End-to-end tests for /v1/projects multi-step plans, F-011 bare-intent guard, F-012 restart re-check, and F-021 continuation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import time

from unittest.mock import Mock

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayAuthPolicy, GatewayStore, create_gateway_app
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.board_worker_coordinator import (
    launch_board_assignment,
    reconcile_board_results,
)
from jaeger_orchestration import (
    TaskBoard,
    audit_goal_continuation,
    create_project_plan,
)


@pytest.mark.asyncio
async def test_projects_http_multistep_plan_verify_and_cold_restart_resume(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    ws = tmp_path / "ws"
    ws.mkdir()
    store = GatewayStore(state_dir / "gateway.db")
    auth = GatewayAuthPolicy(tokens={"owner-tok": "owner:loopback"})
    hdrs = {"Authorization": "Bearer owner-tok"}
    app = create_gateway_app(store=store, coordinator=Mock(), hub=Mock(), auth=auth)

    async with TestClient(TestServer(app)) as client:
        # 1. Create project pointing at workspace
        r_proj = await client.post("/v1/projects", headers=hdrs, json={"name": "Apollo", "root_path": str(ws)})
        assert r_proj.status == 201
        pid = (await r_proj.json())["project"]["project_id"]

        # 2. Create multi-step plan with owners, deliverables, dependencies
        r_plan = await client.post(
            f"/v1/projects/{pid}/plans",
            headers=hdrs,
            json={
                "title": "Apollo Build",
                "owner": "systems_principal",
                "auto_run": True,
                "steps": [
                    {
                        "key": "s1",
                        "title": "Write design",
                        "brief": "Produce docs/design.md",
                        "owner": "robotics_architect",
                        "deliverables": ["docs/design.md"],
                    },
                    {
                        "key": "s2",
                        "title": "Emit status",
                        "brief": "Produce out/status.json",
                        "depends_on": ["s1"],
                        "deliverables": ["out/status.json"],
                        "checks": [{"path": "out/status.json", "pointer": "/ready", "equals": True}],
                    },
                ],
            },
        )
        assert r_plan.status == 201
        plan_payload = await r_plan.json()
        plan_id = plan_payload["plan"]["id"]
        s1_id, s2_id = plan_payload["plan"]["item_ids"]

        # 3. Verify GET /v1/projects/{pid}/plans returns summary + continuation audit
        r_get = await client.get(f"/v1/projects/{pid}/plans", headers=hdrs)
        assert r_get.status == 200
        get_data = await r_get.json()
        assert get_data["summary"]["counts"]["ready"] == 1
        assert get_data["summary"]["counts"]["waiting"] == 1
        assert get_data["continuation"]["ok"] is True

        # 4. Bare-intent verify attempt fails (F-011)
        (ws / "docs").mkdir()
        (ws / "docs/design.md").write_text("# Design\nReady.\n", encoding="utf-8")
        r_bare = await client.post(
            f"/v1/projects/{pid}/steps/{s1_id}/verify",
            headers=hdrs,
            json={"summary": "I'll start by reading the repo and writing the design.", "mutating_tool_calls": 0},
        )
        assert r_bare.status == 400
        assert (await r_bare.json())["code"] == "board_bare_intent"

        # 5. Legitimate verified completion unlocks s2
        board = TaskBoard(state_dir)
        board.move(s1_id, "take", bot_id="robotics_architect")
        r_ok = await client.post(
            f"/v1/projects/{pid}/steps/{s1_id}/verify",
            headers=hdrs,
            json={"summary": "Wrote docs/design.md", "mutating_tool_calls": 1},
        )
        assert r_ok.status == 200
        ok_data = await r_ok.json()
        assert s2_id in ok_data["unlocked_item_ids"]

        # 6. Simulate s2 claimed and interrupted with a STALE deliverable (predating job start)
        (ws / "out").mkdir()
        stale_json = ws / "out/status.json"
        stale_json.write_text(json.dumps({"ready": True}), encoding="utf-8")
        old_ts = time.time() - 3600
        os.utime(stale_json, (old_ts, old_ts))
        board.move(s2_id, "take", bot_id="systems_principal")

    # 7. Cold restart: fresh GatewayStore & fresh create_gateway_app on the same state_dir
    store2 = GatewayStore(state_dir / "gateway.db")
    app2 = create_gateway_app(store=store2, coordinator=Mock(), hub=Mock(), auth=auth)
    async with TestClient(TestServer(app2)) as client2:
        r_res1 = await client2.post(f"/v1/projects/{pid}/resume", headers=hdrs, json={"reopen_on_failure": True})
        assert r_res1.status == 200
        res1 = await r_res1.json()
        # Stale deliverable MUST NOT be marked done — must be reopened!
        assert res1["verified_done"] == []
        assert [x["item_id"] for x in res1["reopened"]] == [s2_id]

        # Now s2 is re-claimed and writes a FRESH deliverable postdating job start
        board2 = TaskBoard(state_dir)
        board2.move(s2_id, "take", bot_id="systems_principal")
        stale_json.write_text(json.dumps({"ready": True}), encoding="utf-8")
        fresh_ts = time.time() + 2.0
        os.utime(stale_json, (fresh_ts, fresh_ts))

        r_res2 = await client2.post(f"/v1/projects/{pid}/resume", headers=hdrs, json={"reopen_on_failure": True})
        assert r_res2.status == 200
        res2 = await r_res2.json()
        assert [x["item_id"] for x in res2["verified_done"]] == [s2_id]
        assert res2["summary"]["counts"]["done"] == 2
        assert res2["summary"]["plans"][0]["state"] == "done"

        # Verify plan action endpoint enforces ownership & state
        r_act = await client2.post(f"/v1/projects/{pid}/plans/{plan_id}/action", headers=hdrs, json={"action": "pause"})
        assert r_act.status == 409  # completed plan cannot be paused


def test_f011_board_worker_rejects_bare_intent_and_never_marks_done(tmp_path: Path) -> None:
    """F-011 live-style proof: board worker returning bare-intent promise is rejected and marked failed."""
    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    try:
        item = rt.task_board.add_item(
            title="Implement feature",
            brief="Write code",
            for_bot="systems_principal",
        )
        rt.task_board.move(item.item_id, "take", bot_id="systems_principal")
        asg = rt.assignments.enqueue(requester="task_board", 
            title=item.title,
            brief=item.brief,
            assignee="systems_principal",
            board_item_id=item.item_id,
        )
        callbacks: list = []

        def _fake_spawn(task, **kwargs):
            callbacks.append(kwargs["on_complete"])
            return "sub_bare_1"

        rt.subagents.spawn = _fake_spawn  # type: ignore[method-assign]
        launched = launch_board_assignment(rt, rt.task_board.get(item.item_id), "systems_principal", asg["assignment"]["assignment_id"])
        assert launched is True
        assert len(callbacks) == 1

        callbacks[0](
            {
                "agent_id": "sub_bare_1",
                "verdict": "complete",
                "content": "I'll start by inspecting the repository and writing the implementation.",
                "steps": 1,
                "tool_calls": [],
            }
        )
        settled = rt.task_board.get(item.item_id)
        assert settled is not None
        assert settled.state == "failed"
        assert "Bare intent promise rejected" in settled.result
    finally:
        rt.close()


def test_f012_reconcile_board_results_rejects_stale_deliverable_on_restart(tmp_path: Path) -> None:
    """F-012 live-style proof: reconcile_board_results rejects deliverables predating job start."""
    ws = tmp_path / "ws"
    ws.mkdir()
    state = tmp_path / "state"
    rt = ModularGatewayRuntime(workspace=ws, state_dir=state)
    try:
        stale_file = ws / "report.md"
        stale_file.write_text("stale report\n", encoding="utf-8")
        old_ts = time.time() - 3600
        os.utime(stale_file, (old_ts, old_ts))

        plan = create_project_plan(
            rt.task_board,
            project_id="proj_f012",
            title="F012 Check",
            owner="systems_principal",
            steps=[{"key": "r1", "title": "Write report", "brief": "Write report.md", "deliverables": ["report.md"]}],
            auto_run=True,
        )
        item_id = plan["item_ids"][0]
        rt.task_board.move(item_id, "take", bot_id="systems_principal")
        asg = rt.assignments.enqueue(requester="task_board", 
            title="Write report",
            brief="Write report.md",
            assignee="systems_principal",
            board_item_id=item_id,
        )
        rt.assignments.start_execution(asg["assignment"]["assignment_id"], agent_id="sub_old")
        from jaeger_orchestration.assignment_runtime import TurnEvidence

        rt.assignments.record_execution_end(
            asg["assignment"]["assignment_id"],
            verdict="complete",
            content="Wrote report.md",
            evidence=TurnEvidence(
                steps=2,
                ok_tool_calls=1,
                verification={"status": "verified", "artifacts": [{"path": "report.md"}]},
            ),
        )

        # Restart reconciliation must reject the stale file even though the receipt claimed verified!
        reconcile_board_results(rt)
        settled = rt.task_board.get(item_id)
        assert settled is not None
        assert settled.state == "failed"
        assert "predates job start" in settled.result
    finally:
        rt.close()
