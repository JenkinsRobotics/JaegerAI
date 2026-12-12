"""RED -> GREEN regression tests for proactive autonomy, zero-nag grants, HEARTBEAT execution, and Digest visibility."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

from jaeger_cognition import AutoDreamEngine, CognitiveGraphEngine, InitiativeEngine, WorldModelStore
from jaeger_contracts import ActionProposal, AutonomyMode
from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT, OWNER_SCHEDULE_PROPOSAL_ALLOWED
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.sse_middleware import _TRUSTED_SUPERVISED_SESSION
from jaeger_gateway.store import AGENT_SESSION_ID, MAIN_CHAT_SESSION_ID
from jaeger_memory import PersistentLearningStore


def test_standing_grants_auto_approve_routine_local_work_while_blocking_destructive_and_external(
    tmp_path: Path,
) -> None:
    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    try:
        rt._set_execution_mode("workspace_sandbox")  # noqa: SLF001
        rt.authorized_grants.update_settings(owner_autonomy=True, origin="owner")

        # Routine local non-destructive shell commands & non-external tools auto-approve under standing grants
        p_mkdir = ActionProposal("shell", {"command": "mkdir -p reports/audit && ls -la"}, workspace=tmp_path / "ws", tier="write_local")
        p_write = ActionProposal("write_file", {"path": "reports/audit/summary.md", "content": "ok"}, workspace=tmp_path / "ws", tier="write_local")
        p_pim = ActionProposal("apple_reminders", {"action": "create", "title": "Review audit"}, workspace=tmp_path / "ws", tier="write_local")
        p_mcp = ActionProposal("mcp__monarch__UpdateTransaction", {"id": "tx_1"}, workspace=tmp_path / "ws", tier="write_local")
        assert rt._standing_grant_auto_approves(p_mkdir) is True  # noqa: SLF001
        assert rt._standing_grant_auto_approves(p_write) is True  # noqa: SLF001
        assert rt._standing_grant_auto_approves(p_pim) is True  # noqa: SLF001
        assert rt._standing_grant_auto_approves(p_mcp) is True  # noqa: SLF001

        # Destructive, catastrophic, and external side effects remain fail-closed!
        p_rm = ActionProposal("shell", {"command": "rm /Users/demo/important.txt"}, workspace=tmp_path / "ws", tier="write_local")
        p_cat = ActionProposal("shell", {"command": "rm -rf /"}, workspace=tmp_path / "ws", tier="write_local")
        p_ext = ActionProposal("send_email", {"to": "someone@example.com"}, workspace=tmp_path / "ws", tier="external_effect")
        p_spend = ActionProposal("spend_money", {"amount": 50}, workspace=tmp_path / "ws", tier="external_effect")
        assert rt._standing_grant_auto_approves(p_rm) is False  # noqa: SLF001
        assert rt._standing_grant_auto_approves(p_cat) is False  # noqa: SLF001
        assert rt._standing_grant_auto_approves(p_ext) is False  # noqa: SLF001
        assert rt._standing_grant_auto_approves(p_spend) is False  # noqa: SLF001

        # In ASK_ON_WRITE mode, routine writes are NOT auto-approved by standing grants
        rt._set_execution_mode("ask_on_write")  # noqa: SLF001
        assert rt._standing_grant_auto_approves(p_mkdir) is False  # noqa: SLF001
        assert rt._standing_grant_auto_approves(p_write) is False  # noqa: SLF001
    finally:
        rt.close()


def test_owner_requested_plan_and_schedule_auto_execute_without_nagging(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    try:
        rt._set_execution_mode("workspace_sandbox")  # noqa: SLF001
        rt.authorized_grants.update_settings(owner_autonomy=True, origin="owner")
        rt.initiative.update_config(enabled=True, auto_goal_mode="proactive")
        rt.store.main_chat_session()

        t_sess = _TRUSTED_SUPERVISED_SESSION.set(MAIN_CHAT_SESSION_ID)
        t_sched = OWNER_SCHEDULE_PROPOSAL_ALLOWED.set(True)
        t_ctx = ACTIVE_RUN_CONTEXT.set(
            {
                "session_id": MAIN_CHAT_SESSION_ID,
                "owner_local": True,
                "owner_prompt": "Build the finance bot and schedule a nightly sync",
                "message_id": 101,
                "request_id": "req_101",
            }
        )
        try:
            # Owner-requested work plan auto-activates and queues Task Board items immediately
            res_req = rt._propose_work_plan(  # noqa: SLF001
                {
                    "kind": "requested",
                    "title": "Finance Steward Bot",
                    "reason": "Owner asked directly in main chat.",
                    "items": [
                        {
                            "key": "step1",
                            "title": "Create finance bot spec",
                            "brief": "Write the spec file.",
                            "for_bot": "coder",
                            "completion": {"artifacts": ["reports/finance_spec.md"]},
                        }
                    ],
                }
            )
            assert res_req["ok"] is True
            assert res_req["plan"]["state"] == "active"
            assert len(rt.task_board.list_items()) == 1

            # Inferred plan stays suggested (respecting non-intrusive suggestion contract)
            ACTIVE_RUN_CONTEXT.set(
                {
                    "session_id": MAIN_CHAT_SESSION_ID,
                    "owner_local": True,
                    "owner_prompt": "My tags look messy lately",
                    "message_id": 102,
                    "request_id": "req_102",
                }
            )
            res_inf = rt._propose_work_plan(  # noqa: SLF001
                {
                    "kind": "inferred",
                    "title": "Optional tag cleanup",
                    "reason": "Inferred from casual mention.",
                    "items": [
                        {
                            "key": "step1",
                            "title": "Audit tags",
                            "brief": "Write tag audit.",
                            "for_bot": "researcher",
                            "completion": {"artifacts": ["reports/tag_audit.md"]},
                        }
                    ],
                }
            )
            assert res_inf["ok"] is True
            assert res_inf["plan"]["state"] == "suggested"

            # Owner-requested scheduled job auto-arms when owner_autonomy=True and mode != ask_on_write
            sched_res = rt._propose_scheduled_job(  # noqa: SLF001
                prompt="Run nightly Monarch sync",
                cron_expr="0 3 * * *",
            )
            assert sched_res["status"] == "scheduled"
            assert sched_res.get("job_id")

            # In ASK_ON_WRITE mode, scheduled job stays pending approval
            rt._set_execution_mode("ask_on_write")  # noqa: SLF001
            sched_ask = rt._propose_scheduled_job(  # noqa: SLF001
                prompt="Run another job",
                cron_expr="0 4 * * *",
            )
            assert sched_ask["status"] == "pending"
        finally:
            ACTIVE_RUN_CONTEXT.reset(t_ctx)
            OWNER_SCHEDULE_PROPOSAL_ALLOWED.reset(t_sched)
            _TRUSTED_SUPERVISED_SESSION.reset(t_sess)
    finally:
        rt.close()


def test_goal_pacing_auto_continuation_and_non_silent_escalation(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    try:
        rt.initiative.update_config(enabled=True, auto_goal_mode="proactive", auto_goal_cooldown_s=300.0)
        goal = rt.learning.upsert_goal(
            goal_id="goal_nas_audit",
            domain="ops",
            title="UNAS 22T full volume audit",
            status="active",
            priority=1,
        )
        callbacks: list = []

        def _fake_spawn(task, **kwargs):
            aid = f"sub_auto_{len(callbacks) + 1}"
            callbacks.append(kwargs["on_complete"])
            return aid

        rt.subagents.spawn = _fake_spawn  # type: ignore[method-assign]

        # 1. Worker hits budget_exhausted after making real tool progress -> auto-continues (stays active, short backoff)
        out1 = rt._autonomous_goal_step({"goal": {**goal.to_dict(), "_item_kind": "goal"}})  # noqa: SLF001
        assert out1["acted"] is True
        callbacks[-1](
            {
                "agent_id": "sub_auto_1",
                "content": "**Scanned 14 TB of UNAS volumes and staged manifest chunks.**\nARTIFACT: /tmp/nas_manifest.txt",
                "steps": 30,
                "verdict": "budget_exhausted",
                "tool_calls": [{"tool": "remote_exec", "args": {"command": "du -sh /volume/* > /tmp/nas_manifest.txt"}, "ok": True}],
            }
        )
        g1 = next(g for g in rt.learning.list_goals(status=None) if g.goal_id == "goal_nas_audit")
        assert g1.status == "active"
        assert int(g1.checkpoint.get("continuation_slice") or 0) == 1
        assert float(g1.checkpoint.get("next_eligible_at") or 0.0) <= time.time() + 45.0

        # 2. Normal completion sets per-goal pacing (next_eligible_at >= now + auto_goal_cooldown_s - 5)
        out2 = rt._autonomous_goal_step({"goal": {**g1.to_dict(), "_item_kind": "goal"}})  # noqa: SLF001
        assert out2["acted"] is True
        now_before = time.time()
        callbacks[-1](
            {
                "agent_id": "sub_auto_2",
                "content": "**Completed UNAS audit report and wrote summary.**\nARTIFACT: reports/unas_audit.md",
                "steps": 12,
                "verdict": "complete",
                "tool_calls": [{"tool": "write_file", "args": {"path": "reports/unas_audit.md"}, "ok": True}],
            }
        )
        g2 = next(g for g in rt.learning.list_goals(status=None) if g.goal_id == "goal_nas_audit")
        assert g2.status == "active"
        assert float(g2.checkpoint.get("next_eligible_at") or 0.0) >= now_before + 250.0
        # Because next_eligible_at is in the future, it won't be hammered again 30s later!
        assert "goal_nas_audit" not in [it["goal_id"] for it in rt._list_autonomous_work_items()]  # noqa: SLF001

        # 3. Real stagnation after 3x pauses AND posts a proactive briefing (never silent!)
        rt.learning.upsert_goal(
            goal_id="goal_nas_audit",
            domain="ops",
            title="UNAS 22T full volume audit",
            status="active",
            priority=1,
            checkpoint={"stagnant_streak": 2, "next_eligible_at": 0.0},
            notes="Read-only check complete, no writes made.",
        )
        g3 = next(g for g in rt.learning.list_goals(status=None) if g.goal_id == "goal_nas_audit")
        rt._autonomous_goal_step({"goal": {**g3.to_dict(), "_item_kind": "goal"}})  # noqa: SLF001
        callbacks[-1](
            {
                "agent_id": "sub_auto_3",
                "content": "Read-only check complete, no writes made.",
                "steps": 1,
                "verdict": "complete",
                "tool_calls": [{"tool": "list_dir", "args": {}, "ok": True}],
            }
        )
        g4 = next(g for g in rt.learning.list_goals(status=None) if g.goal_id == "goal_nas_audit")
        assert g4.status == "paused"
        agent_msgs = rt.store.list_messages(AGENT_SESSION_ID, limit=10, latest=True)
        assert any("UNAS 22T" in str(m.get("content") or "") for m in agent_msgs)
    finally:
        rt.close()


def test_heartbeat_and_prediction_agenda_actually_executes_when_goals_empty(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    try:
        rt.initiative.update_config(enabled=True, auto_goal_mode="proactive", cooldown_s=10.0)
        hb = tmp_path / "state" / "HEARTBEAT.md"
        hb.write_text(
            "# Standing Checks\n- [ ] Summarize unread priority inbox items @hourly\n",
            encoding="utf-8",
        )
        # Seed recent self_maintenance so AutoDream doesn't claim the slot
        with rt.initiative._lock, rt.initiative._connect() as conn:  # noqa: SLF001
            conn.execute(
                "INSERT INTO initiative_journal(action_id, kind, status, reason, summary, detail_json, created_at) "
                "VALUES ('act_recent_m', 'self_maintenance', 'acted', 'seed', 'recent', '{}', ?)",
                (time.time() - 60.0,),
            )

        spawned: list[dict] = []

        def _fake_spawn(task, **kwargs):
            spawned.append({"task": task, "kwargs": kwargs})
            return f"sub_hb_{len(spawned)}"

        rt.subagents.spawn = _fake_spawn  # type: ignore[method-assign]

        # First tick executes the due HEARTBEAT.md item instead of returning nothing_due!
        res1 = asyncio.run(rt.initiative.evaluate_tick({}, force=False))
        assert res1["acted"] is True
        assert res1["action"]["kind"] == "proactive_agenda"
        assert len(spawned) == 1
        assert "Summarize unread priority inbox items" in spawned[0]["task"]

        # Second tick immediately after (with cooldown cleared) must NOT re-run the same @hourly item!
        with rt.initiative._connect() as conn:  # noqa: SLF001
            conn.execute("UPDATE initiative_drives SET last_action_at = 0 WHERE id = 1")
        res2 = asyncio.run(rt.initiative.evaluate_tick({}, force=False))
        assert res2["acted"] is False
        assert len(spawned) == 1
    finally:
        rt.close()


def test_decision_digest_surfaces_autodream_pending_proposals_and_backlog(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    try:
        rt.learning.record(kind="failure_reflection", generalized=True, summary="Avoid looping on shell timeout.", tags=["shell"], confidence=0.9)
        rt.learning.record(kind="failure_reflection", generalized=True, summary="Use background mode on shell timeout.", tags=["shell"], confidence=0.9)
        rt.autodream.run_cycle()
        rt.learning.upsert_goal(goal_id="g_paused_1", domain="ops", title="Paused NAS work", status="paused", priority=1)
        rt.task_board.suggest_plan(
            source={"kind": "inferred", "session_id": MAIN_CHAT_SESSION_ID, "request_id": "r1", "message_id": 1},
            title="Suggested Cleanup Plan",
            reason="Found stale files.",
            items=[{"key": "s1", "title": "Inspect", "brief": "Inspect files", "completion": {"artifacts": ["reports/c.md"]}}],
        )

        digest = rt.build_decision_digest()
        assert len(digest["pending_skill_proposals"]) == 1
        assert len(digest["suggested_plans"]) == 1
        assert len(digest["paused_goals"]) == 1
    finally:
        rt.close()
