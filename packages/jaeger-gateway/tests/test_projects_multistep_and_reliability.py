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

        # 4. Claim s1 first (D3), then bare-intent verify attempt fails (F-011)
        board = TaskBoard(state_dir)
        board.move(s1_id, "take", bot_id="robotics_architect")
        (ws / "docs").mkdir()
        (ws / "docs/design.md").write_text("# Design\nReady.\n", encoding="utf-8")
        os.utime(ws / "docs/design.md", (time.time() + 2.0, time.time() + 2.0))
        r_bare = await client.post(
            f"/v1/projects/{pid}/steps/{s1_id}/verify",
            headers=hdrs,
            json={"summary": "I'll start by reading the repo and writing the design.", "mutating_tool_calls": 0},
        )
        assert r_bare.status == 400
        assert (await r_bare.json())["code"] == "board_bare_intent"

        # 5. Legitimate verified completion unlocks s2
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


@pytest.mark.asyncio
async def test_d2_d3_d8_d9_d11_auth_guards_scoping_and_bridges(tmp_path: Path) -> None:
    state_dir = tmp_path / "state"
    ws_a = tmp_path / "ws_a"
    ws_b = tmp_path / "ws_b"
    ws_a.mkdir()
    ws_b.mkdir()
    store = GatewayStore(state_dir / "gateway.db")
    auth = GatewayAuthPolicy(tokens={
        "local-owner": "owner:loopback",
        "remote-owner": "owner:tailscale:matt",
    })
    local_hdrs = {"Authorization": "Bearer local-owner"}
    remote_hdrs = {"Authorization": "Bearer remote-owner"}
    app = create_gateway_app(store=store, coordinator=Mock(), hub=Mock(), auth=auth)

    async with TestClient(TestServer(app)) as client:
        pa = (await (await client.post("/v1/projects", headers=local_hdrs, json={"name": "ProjA", "root_path": str(ws_a)})).json())["project"]["project_id"]
        pb = (await (await client.post("/v1/projects", headers=local_hdrs, json={"name": "ProjB", "root_path": str(ws_b)})).json())["project"]["project_id"]

        # D2: default auto_run is False (suggested)
        r_sug = await client.post(
            f"/v1/projects/{pa}/plans",
            headers=local_hdrs,
            json={"title": "Plan A", "owner": "systems_principal", "steps": [{"key": "a", "title": "A", "brief": "Write a.md", "deliverables": ["a.md"]}]},
        )
        assert r_sug.status == 201
        plan_a = (await r_sug.json())["plan"]
        assert plan_a["state"] == "suggested"

        # D2: non-local owner (tailscale) cannot auto_run=True or run/pause via action route (403)
        r_rem_auto = await client.post(
            f"/v1/projects/{pa}/plans",
            headers=remote_hdrs,
            json={"title": "Remote Auto", "owner": "systems_principal", "auto_run": True, "steps": [{"key": "x", "title": "X", "brief": "Write x.md", "deliverables": ["x.md"]}]},
        )
        assert r_rem_auto.status == 403
        r_rem_act = await client.post(
            f"/v1/projects/{pa}/plans/{plan_a['id']}/action",
            headers=remote_hdrs,
            json={"action": "run"},
        )
        assert r_rem_act.status == 403

        # Local owner activates plan A and plan B
        r_run_a = await client.post(f"/v1/projects/{pa}/plans/{plan_a['id']}/action", headers=local_hdrs, json={"action": "run"})
        assert r_run_a.status == 200
        a_item_id = (await r_run_a.json())["plan"]["item_ids"][0]

        r_run_b = await client.post(
            f"/v1/projects/{pb}/plans",
            headers=local_hdrs,
            json={"title": "Plan B", "owner": "systems_principal", "auto_run": True, "steps": [{"key": "b", "title": "B", "brief": "Write b.md", "deliverables": ["b.md"]}]},
        )
        assert r_run_b.status == 201
        b_item_id = (await r_run_b.json())["plan"]["item_ids"][0]

        # D11: GET /v1/projects/A/plans returns continuation scoped ONLY to project A
        r_get_a = await client.get(f"/v1/projects/{pa}/plans", headers=local_hdrs)
        assert r_get_a.status == 200
        cont_a = (await r_get_a.json())["continuation"]
        assert cont_a["open_goal_count"] == 1
        assert [g["goal_id"] for g in cont_a["goals"]] == [plan_a["id"]]

        # D8: POST /v1/projects/A/resume with reclaim_stale only reclaims A, not B
        board = TaskBoard(state_dir)
        old_now = time.time() - 1800
        board.move(a_item_id, "take", bot_id="systems_principal", now=old_now)
        board.move(b_item_id, "take", bot_id="systems_principal", now=old_now)
        r_res_a = await client.post(f"/v1/projects/{pa}/resume", headers=local_hdrs, json={"reopen_on_failure": False, "reclaim_stale": True, "stale_after_s": 60})
        assert r_res_a.status == 200
        assert board.get(b_item_id).state == "working"  # Project B untouched!

        # D9 + D3: non-numeric started_at does NOT return 500 (ignored in favor of server-derived started_at)
        r_bad_ts = await client.post(
            f"/v1/projects/{pb}/steps/{b_item_id}/verify",
            headers=local_hdrs,
            json={"summary": "Done", "started_at": "yesterday"},
        )
        assert r_bad_ts.status == 409  # missing deliverable, NOT 500

        # Wire check: objective bridge via POST /v1/projects/{pa}/plans with objective
        r_obj = await client.post(
            f"/v1/projects/{pa}/plans",
            headers=local_hdrs,
            json={"title": "Obj Plan", "objective": "Build telemetry collector and write unit tests", "owner": "systems_principal"},
        )
        assert r_obj.status == 201
        assert (await r_obj.json())["plan"]["state"] == "suggested"


def test_d1_agent_tools_create_inspect_run_verify_resume_with_owner_turn_gate(tmp_path: Path) -> None:
    """D1: Agent tools propose_work_plan, task_board_list, task_board_update drive multi-step projects with owner-turn guard."""
    ws = tmp_path / "ws"
    ws.mkdir()
    rt = ModularGatewayRuntime(workspace=ws, state_dir=tmp_path / "state")
    try:
        from jaeger_gateway.projects_repo import ProjectsRepository
        from jaeger_gateway.runtime_modules.predictive_synthesis import (
            ACTIVE_RUN_CONTEXT,
            _TRUSTED_SUPERVISED_SESSION,
            resolve_dispatch_session_id,
        )
        from jaeger_gateway.runtime_modules.project_plan_tools import propose_project_work_plan

        proj = ProjectsRepository(rt.store).create_project(name="ToolProj", root_path=str(ws))
        pid = proj["project_id"]

        blocked_args = {
            "kind": "requested",
            "project_id": pid,
            "title": "Blocked",
            "reason": "no turn",
            "owner": "systems_principal",
            "items": [{"key": "s1", "title": "S1", "brief": "Write s1.md", "completion": {"artifacts": ["s1.md"]}}],
        }
        with pytest.raises(PermissionError):
            propose_project_work_plan(rt, blocked_args)
        assert rt.tools.execute("propose_work_plan", blocked_args).ok is False

        dispatch_sid = resolve_dispatch_session_id(rt)
        tok1 = ACTIVE_RUN_CONTEXT.set({
            "session_id": dispatch_sid,
            "owner_local": True,
            "owner_prompt": "Create a multi-step project plan to write s1.md",
            "message_id": "m1",
            "request_id": "r1",
        })
        tok2 = _TRUSTED_SUPERVISED_SESSION.set(dispatch_sid)
        try:
            res_tr = rt.tools.execute("propose_work_plan", {
                "kind": "requested",
                "review_only": True,
                "project_id": pid,
                "title": "Agent Plan",
                "reason": "Owner requested",
                "owner": "systems_principal",
                "items": [{"key": "s1", "title": "Write s1", "brief": "Write s1.md", "completion": {"artifacts": ["s1.md"]}}],
            })
            assert res_tr.ok is True
            res = json.loads(res_tr.output) if isinstance(res_tr.output, str) else res_tr.output
            assert res["ok"] is True
            assert res["plan"]["state"] == "suggested"
            plan_id = res["plan"]["id"]

            listed_tr = rt.tools.execute("task_board_list", {"project_id": pid})
            assert listed_tr.ok is True
            listed = json.loads(listed_tr.output) if isinstance(listed_tr.output, str) else listed_tr.output
            assert listed["ok"] is True
            assert listed["summary"]["plan_count"] == 1

            ran_tr = rt.tools.execute("task_board_update", {"move": "plan_run", "project_id": pid, "plan_id": plan_id})
            assert ran_tr.ok is True
            ran = json.loads(ran_tr.output) if isinstance(ran_tr.output, str) else ran_tr.output
            assert ran["ok"] is True
            assert ran["plan"]["state"] == "active"
            item_id = ran["plan"]["item_ids"][0]

            rt.task_board.move(item_id, "take", bot_id="systems_principal")
            f1 = ws / "s1.md"
            f1.write_text("agent built" + chr(10), encoding="utf-8")
            os.utime(f1, (time.time() + 2.0, time.time() + 2.0))
            ver_tr = rt.tools.execute("task_board_update", {
                "move": "verify_step",
                "project_id": pid,
                "item_id": item_id,
                "text": "Verified s1.md",
            })
            assert ver_tr.ok is True
            ver = json.loads(ver_tr.output) if isinstance(ver_tr.output, str) else ver_tr.output
            assert ver["ok"] is True
            assert rt.task_board.get(item_id).state == "done"
        finally:
            ACTIVE_RUN_CONTEXT.reset(tok1)
            _TRUSTED_SUPERVISED_SESSION.reset(tok2)
    finally:
        rt.close()


def test_d5_d6_auto_boot_reconcile_interrupted_and_prompt_context_filled(tmp_path: Path) -> None:
    """D5: reconcile_board_results re-checks interrupted mid-run items; D6: task_continuity populates project_summary."""
    ws = tmp_path / "ws"
    ws.mkdir()
    state = tmp_path / "state"
    rt = ModularGatewayRuntime(workspace=ws, state_dir=state)
    try:
        from jaeger_gateway.projects_repo import ProjectsRepository
        from jaeger_gateway.runtime_modules.task_continuity import resolve_turn_toolset_and_context

        proj = ProjectsRepository(rt.store).create_project(name="CtxProj", root_path=str(ws))
        pid = proj["project_id"]

        # Create active plan with a working item interrupted mid-run (running assignment + stale deliverable)
        stale_file = ws / "mid.md"
        stale_file.write_text("stale\n", encoding="utf-8")
        os.utime(stale_file, (time.time() - 3600, time.time() - 3600))

        plan = create_project_plan(
            rt.task_board,
            project_id=pid,
            title="Mid-Run Crash",
            owner="systems_principal",
            steps=[{"key": "m1", "title": "Write mid", "brief": "Write mid.md", "deliverables": ["mid.md"]}],
            auto_run=True,
        )
        mid_id = plan["item_ids"][0]
        rt.task_board.move(mid_id, "take", bot_id="systems_principal")
        enq = rt.assignments.enqueue(requester="task_board", title="Write mid", brief="Write mid.md", assignee="systems_principal", board_item_id=mid_id)
        rt.assignments.start_execution(enq["assignment"]["assignment_id"], agent_id="sub_crash")

        # D5: automatic boot reconcile re-checks interrupted item -> stale file rejected, item reopened to ready!
        reconcile_board_results(rt)
        assert rt.task_board.get(mid_id).state == "ready"

        # D6: resolve_task_continuity populates compile_project_context_block with active project plan state!
        _plan, ctx_block, _active = resolve_turn_toolset_and_context(
            prompt="Inspect the repository code and continue building",
            session_id="sess_ctx_test",
            request_id="req_1",
            turn_workspace=ws,
            available_tools=("read_file", "write_file", "run_shell"),
            guest=False,
            needs_target=False,
            store=rt.store,
        )
        assert f"Active multi-step project ({pid})" in ctx_block
        assert "Mid-Run Crash" in ctx_block
        assert "mid.md" in ctx_block
    finally:
        rt.close()


def test_project_board_list_enforces_local_owner_turn_and_surfaces_orphan_blockers(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from jaeger_gateway.projects_repo import ProjectsRepository
    from jaeger_gateway.runtime_modules.predictive_synthesis import (
        ACTIVE_RUN_CONTEXT,
        _TRUSTED_SUPERVISED_SESSION,
        resolve_dispatch_session_id,
    )
    from jaeger_gateway.runtime_modules.project_plan_tools import project_board_list, project_board_update
    from jaeger_orchestration import TaskBoard, create_project_plan
    from jaeger_gateway.store import GatewayStore

    store = GatewayStore(tmp_path / "state" / "gateway.db")
    ws = tmp_path / "ws"
    ws.mkdir()
    proj = ProjectsRepository(store).create_project(name="GateProj", root_path=str(ws))
    board = TaskBoard(tmp_path / "state")
    create_project_plan(
        board,
        project_id=proj["project_id"],
        title="Gated Plan",
        owner="swe",
        steps=[{"key": "s1", "title": "Step 1", "brief": "Write a.txt", "deliverables": ["a.txt"]}],
        auto_run=False,
    )
    rt = SimpleNamespace(
        store=store,
        task_board=board,
        workspace=ws,
        _workspace_for_session=lambda sid: ws,
        _task_board_list=lambda state="": {"ok": True, "items": []},
        _task_board_update=lambda **kw: {"ok": True, **kw},
        _active_board_items={},
        board_dispatcher=SimpleNamespace(
            poke=lambda: None,
            last_continuation_audit={"orphaned_blockers": [{"goal_id": "g_orph", "route": "orphaned", "reason": "stuck"}]},
        ),
        global_bus=SimpleNamespace(publish=lambda *a, **k: None),
        authorized_grants=SimpleNamespace(get_settings=lambda: SimpleNamespace(owner_autonomy=False)),
    )
    # Without local owner turn: project_id path MUST raise PermissionError
    with pytest.raises(PermissionError):
        project_board_list(rt, project_id=proj["project_id"])

    # Ordinary task_board_list without project_id still works and surfaces orphaned_blockers
    plain = project_board_list(rt)
    assert plain["orphaned_blockers"][0]["goal_id"] == "g_orph"

    # Missing item_id on ordinary move returns clear error
    bad_move = project_board_update(rt, item_id="", move="done")
    assert bad_move["ok"] is False
    assert bad_move["code"] == "board_bad_input"
    assert "item_id" in bad_move["error"]

    # Inside interactive local owner Dispatch turn: project_board_list succeeds
    sid = resolve_dispatch_session_id(rt)
    tok1 = ACTIVE_RUN_CONTEXT.set({"owner_local": True, "session_id": sid, "owner_prompt": "check project"})
    tok2 = _TRUSTED_SUPERVISED_SESSION.set(sid)
    try:
        listed = project_board_list(rt, project_id=proj["project_id"])
        assert listed["project_id"] == proj["project_id"]
        assert listed["summary"]["plan_count"] == 1
    finally:
        ACTIVE_RUN_CONTEXT.reset(tok1)
        _TRUSTED_SUPERVISED_SESSION.reset(tok2)


def test_agent_tool_plan_run_resume_cancel_respect_owner_autonomy_and_negative_intent(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from jaeger_gateway.projects_repo import ProjectsRepository
    from jaeger_gateway.runtime_modules.predictive_synthesis import (
        ACTIVE_RUN_CONTEXT,
        _TRUSTED_SUPERVISED_SESSION,
        resolve_dispatch_session_id,
    )
    from jaeger_gateway.runtime_modules.project_plan_tools import project_board_update, propose_project_work_plan
    from jaeger_orchestration import TaskBoard, create_project_plan
    from jaeger_gateway.store import GatewayStore

    store = GatewayStore(tmp_path / "state" / "gateway.db")
    ws = tmp_path / "ws"
    ws.mkdir()
    proj = ProjectsRepository(store).create_project(name="ApprovalProj", root_path=str(ws))
    board = TaskBoard(tmp_path / "state")
    plan = create_project_plan(
        board,
        project_id=proj["project_id"],
        title="Needs Owner Approval",
        owner="swe",
        steps=[{"key": "s1", "title": "Write report", "brief": "Write report.md", "deliverables": ["report.md"]}],
        auto_run=False,
    )

    owner_autonomy_flag = {"on": False}
    rt = SimpleNamespace(
        store=store,
        task_board=board,
        workspace=ws,
        _workspace_for_session=lambda sid: ws,
        _active_board_items={},
        board_dispatcher=SimpleNamespace(poke=lambda: None, last_continuation_audit={}),
        global_bus=SimpleNamespace(publish=lambda *a, **k: None),
        authorized_grants=SimpleNamespace(get_settings=lambda: SimpleNamespace(owner_autonomy=owner_autonomy_flag["on"])),
    )

    sid = resolve_dispatch_session_id(rt)
    tok1 = ACTIVE_RUN_CONTEXT.set({"owner_local": True, "session_id": sid, "owner_prompt": "Please run the plan"})
    tok2 = _TRUSTED_SUPERVISED_SESSION.set(sid)
    try:
        # 1. With Owner Autonomy OFF, agent tool plan_run MUST be refused
        res_run = project_board_update(rt, move="plan_run", project_id=proj["project_id"], plan_id=plan["id"])
        assert res_run["ok"] is False
        assert res_run["code"] == "owner_approval_required"
        assert board.list_plans_for_project(proj["project_id"])[0]["state"] == "suggested"

        # 2. Owner approves via owner route, then pauses; with Owner Autonomy OFF, plan_resume is also refused
        board.move_plan(plan["id"], "run", is_owner=True)
        board.move_plan(plan["id"], "pause", is_owner=True)
        res_resume = project_board_update(rt, move="plan_resume", project_id=proj["project_id"], plan_id=plan["id"])
        assert res_resume["ok"] is False
        assert res_resume["code"] == "owner_approval_required"

        # 3. plan_cancel is not an agent-tool move; cancellation stays on the owner review route.
        res_cancel = project_board_update(rt, move="plan_cancel", project_id=proj["project_id"], plan_id=plan["id"])
        assert res_cancel["ok"] is False
        assert board.list_plans_for_project(proj["project_id"])[0]["state"] == "paused"

        # 4. With Owner Autonomy ON, auto-run deliverable conflict is caught gracefully like predictive_synthesis
        owner_autonomy_flag["on"] = True
        rt.authorized_grants = SimpleNamespace(get_settings=lambda: SimpleNamespace(owner_autonomy=True))
        conflict_res = propose_project_work_plan(
            rt,
            {
                "project_id": proj["project_id"],
                "kind": "requested",
                "title": "Conflicting Plan",
                "reason": "test conflict handling",
                "plan_key": "conflict_key",
                "owner": "swe",
                "items": [{"key": "c1", "title": "Write same report", "brief": "Write report.md", "deliverables": ["report.md"]}],
            },
        )
        assert conflict_res["ok"] is True
        assert conflict_res["auto_queued"] is False
        assert "could not auto-queue" in conflict_res["message"]
    finally:
        ACTIVE_RUN_CONTEXT.reset(tok1)
        _TRUSTED_SUPERVISED_SESSION.reset(tok2)

    # 5. Negative-intent owner prompt blocks work-starting project mutations
    tok3 = ACTIVE_RUN_CONTEXT.set({"owner_local": True, "session_id": sid, "owner_prompt": "don't start anything yet"})
    tok4 = _TRUSTED_SUPERVISED_SESSION.set(sid)
    try:
        with pytest.raises(ValueError):
            project_board_update(rt, move="plan_resume", project_id=proj["project_id"], plan_id=plan["id"])
    finally:
        ACTIVE_RUN_CONTEXT.reset(tok3)
        _TRUSTED_SUPERVISED_SESSION.reset(tok4)


@pytest.mark.asyncio
async def test_live_resume_skips_active_workers_on_both_http_and_tool_paths(tmp_path: Path) -> None:
    from types import SimpleNamespace
    from aiohttp.test_utils import TestClient, TestServer
    from jaeger_gateway.projects_repo import ProjectsRepository
    from jaeger_gateway.runtime_modules.predictive_synthesis import (
        ACTIVE_RUN_CONTEXT,
        _TRUSTED_SUPERVISED_SESSION,
        resolve_dispatch_session_id,
    )
    from jaeger_gateway.runtime_modules.project_plan_tools import project_board_update
    from jaeger_orchestration import TaskBoard, create_project_plan
    from jaeger_gateway.store import GatewayStore

    store = GatewayStore(tmp_path / "state" / "gateway.db")
    ws = tmp_path / "ws"
    ws.mkdir()
    proj = ProjectsRepository(store).create_project(name="LiveResumeProj", root_path=str(ws))
    board = TaskBoard(tmp_path / "state")
    plan = create_project_plan(
        board,
        project_id=proj["project_id"],
        title="Live Worker Plan",
        owner="swe",
        steps=[
            {"key": "live", "title": "Active worker step", "brief": "Write live.txt", "deliverables": ["live.txt"]},
            {"key": "dead", "title": "Interrupted step", "brief": "Write dead.txt", "deliverables": ["dead.txt"]},
        ],
        auto_run=True,
    )
    live_id, dead_id = plan["item_ids"]
    board.move(live_id, "take", actor_kind="dispatcher", bot_id="swe")
    board.move(dead_id, "take", actor_kind="dispatcher", bot_id="swe2")

    rt = SimpleNamespace(
        store=store,
        task_board=board,
        workspace=ws,
        _workspace_for_session=lambda sid: ws,
        _active_board_items={live_id: object()},
        board_dispatcher=SimpleNamespace(poke=lambda: None, last_continuation_audit={}),
        global_bus=SimpleNamespace(publish=lambda *a, **k: None),
        authorized_grants=SimpleNamespace(get_settings=lambda: SimpleNamespace(owner_autonomy=True)),
    )

    # 1. HTTP POST /v1/projects/{pid}/resume skips live_id and reopens dead_id
    from jaeger_gateway.compat.hermes.routes_hermes_parity import STABILITY_RUNTIME_KEY
    auth = GatewayAuthPolicy(tokens={"owner-tok": "owner:loopback"})
    hdrs = {"Authorization": "Bearer owner-tok"}
    app = create_gateway_app(store=store, coordinator=Mock(), hub=Mock(), auth=auth)
    app[STABILITY_RUNTIME_KEY] = rt
    async with TestClient(TestServer(app)) as client:
        resp = await client.post(
            f"/v1/projects/{proj['project_id']}/resume",
            headers=hdrs,
            json={"reopen_on_failure": True},
        )
        assert resp.status == 200
        data = await resp.json()
        assert any(s["item_id"] == live_id for s in data["skipped_active"])
        assert any(s["item_id"] == dead_id for s in data["reopened"])
        assert board.get(live_id).state == "working"
        assert board.get(dead_id).state == "ready"

    # 2. Agent tool resume_project ALSO skips live_id
    sid = resolve_dispatch_session_id(rt)
    tok1 = ACTIVE_RUN_CONTEXT.set({"owner_local": True, "session_id": sid, "owner_prompt": "resume project"})
    tok2 = _TRUSTED_SUPERVISED_SESSION.set(sid)
    try:
        tool_res = project_board_update(rt, move="resume_project", project_id=proj["project_id"])
        assert tool_res["ok"] is True
        assert any(s["item_id"] == live_id for s in tool_res["skipped_active"])
        assert board.get(live_id).state == "working"
    finally:
        ACTIVE_RUN_CONTEXT.reset(tok1)
        _TRUSTED_SUPERVISED_SESSION.reset(tok2)
