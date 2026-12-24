"""End-to-end Core Agent Fundamentals acceptance tests for Phases 6–11."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp.test_utils import TestClient, TestServer
from jaeger_authority import PolicyEngine
from jaeger_contracts import ActionProposal, AutonomyMode, DecisionKind, PolicyVerdict
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.client_controls import requires_owner_context
from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT, RunCoordinator
from jaeger_gateway.routes_session_context import session_disabled_context_ids
from jaeger_gateway.sse_middleware import _TRUSTED_SUPERVISED_SESSION
from jaeger_gateway.runtime_modules.approval_coordinator import request_tool_approval
from jaeger_gateway.runtime_modules.execution_mode_service import get_effective_session_mode
from jaeger_gateway.runtime_modules.health_restart_service import self_health
from jaeger_gateway.runtime_modules.scheduler_service import run_script_scheduled_job
from jaeger_gateway.runtime_modules.settings_control_service import (
    apply_settings_change,
    inspect_settings,
    record_ui_settings_revision,
)
from jaeger_gateway.runtime_modules.subagent_delegator import delegate_task, message_subagent
from jaeger_gateway.server import create_gateway_app
from jaeger_gateway.store import MAIN_CHAT_SESSION_ID
from jaeger_gateway.work_completion import verify_workspace_completion
from jaeger_loop import AgentLoop, CancelScope, TurnMailbox
from jaeger_loop.verification_receipt import TurnVerificationReceipt
from jaeger_orchestration import SubagentOrchestrator

from .e2e_harness import build_full_isolated_runtime, register_test_tool, run_agent_turn


def test_e2e_phase6_mid_turn_steering_cancellation_and_false_completion_guardrail(tmp_path: Path) -> None:
    rt, registry = build_full_isolated_runtime(tmp_path)

    mailbox = TurnMailbox()
    register_test_tool(
        registry,
        name="slow_probe",
        description="Run probe and receive live user steering",
        handler=lambda _a: (mailbox.steer("Focus strictly on the SQLite WAL check instead."), "probe_done")[1],
        read_only=True,
    )
    steered_seen = False

    def _verify_steer(msgs: Sequence[Mapping[str, Any]], _tools: list[str]) -> str:
        nonlocal steered_seen
        steered_seen = any("Focus strictly on the SQLite WAL check" in str(m.get("content") or "") for m in msgs)
        return "Focused on SQLite WAL check as steered."

    res_steer, _ = run_agent_turn(
        rt, registry, "Run slow_probe",
        steps=[
            {"content": "", "tool_calls": [{"id": "s1", "name": "slow_probe", "arguments": {}}]},
            {"synthesize": _verify_steer},
        ],
        mailbox=mailbox,
        progressive_tools=False,
    )
    assert steered_seen is True
    assert "Focused on SQLite WAL check" in res_steer["content"]

    abort_mb = TurnMailbox()
    register_test_tool(
        registry,
        name="trigger_abort",
        description="Trigger user stop mid-turn",
        handler=lambda _a: (abort_mb.abort("owner clicked stop"), "stopping")[1],
        read_only=True,
    )
    res_abort, _ = run_agent_turn(
        rt, registry, "Run trigger_abort",
        steps=[
            {"content": "", "tool_calls": [{"id": "a1", "name": "trigger_abort", "arguments": {}}]},
            {"content": "This step must never execute"},
        ],
        mailbox=abort_mb,
        progressive_tools=False,
    )
    assert "This step must never execute" not in str(res_abort.get("content") or "")

    receipt = TurnVerificationReceipt(workspace=rt.workspace)
    receipt.record_tool("edit_file", {"path": "app.py"}, ok=True)
    assert receipt.unit_tests_passed is False
    assert receipt.unverified_edits == ["app.py"]

    missing_artifact_check = verify_workspace_completion(rt.workspace, {"artifacts": ["dist/bundle.js"]})
    assert missing_artifact_check["status"] == "failed"

    scope = CancelScope()
    scope.cancel("owner_stop")
    _res_cancel, cancel_model = run_agent_turn(
        rt, registry, "Stop immediately",
        steps=[{"content": "Must not run", "tool_calls": []}],
    )
    loop_cs = AgentLoop(model=cancel_model, tools=registry, workspace=rt.workspace)
    prior_calls = len(cancel_model.calls)
    cs_res = loop_cs.run_turn("Do work", cancel_scope=scope)
    assert cs_res["verdict"] in ("interrupted", "cancelled", "loop_halted")
    assert len(cancel_model.calls) == prior_calls


def test_e2e_phase7_phase8_phase9_subagent_resume_scheduler_nonzero_and_self_health(tmp_path: Path) -> None:
    rt, _ = build_full_isolated_runtime(tmp_path)

    # Initialize git repo in workspace so supervised worktree isolation + resume handoff can be proven end-to-end!
    subprocess.run(["git", "init"], cwd=rt.workspace, check=True, capture_output=True, timeout=10.0)
    subprocess.run(["git", "config", "user.email", "test@jaeger.local"], cwd=rt.workspace, check=True, capture_output=True, timeout=5.0)
    subprocess.run(["git", "config", "user.name", "Jaeger Test"], cwd=rt.workspace, check=True, capture_output=True, timeout=5.0)
    (rt.workspace / "schema.sql").write_text("CREATE TABLE items(id INT);\n", encoding="utf-8")
    subprocess.run(["git", "add", "schema.sql"], cwd=rt.workspace, check=True, capture_output=True, timeout=5.0)
    subprocess.run(["git", "commit", "-m", "init"], cwd=rt.workspace, check=True, capture_output=True, timeout=10.0)

    spawned_prompts: list[str] = []

    def _run_worker_turn(task_text: str, **_kw: Any) -> dict[str, Any]:
        spawned_prompts.append(task_text)
        return {
            "status": "completed",
            "verdict": "complete",
            "steps": 2,
            "content": f"Completed worker slice #{len(spawned_prompts)}: verified schema migration.",
            "messages": [
                {"role": "user", "content": task_text[:200]},
                {"role": "assistant", "content": "Inspected schema.sql and verified migration v4."},
            ],
        }

    orch = SubagentOrchestrator(
        loop_factory=lambda _aid, _role, _prof: SimpleNamespace(run_turn=_run_worker_turn),
        max_workers=2,
    )
    rt.subagents = orch
    sup_tok = _TRUSTED_SUPERVISED_SESSION.set(MAIN_CHAT_SESSION_ID)
    try:
        first = delegate_task(
            rt,
            task="Audit schema.sql migration v4 in workspace",
            isolate_worktree=True,
            wait=False,
            timeout_s=10.0,
        )
        aid = first["agent_id"]
        orch.await_result(aid, timeout=10.0)

        resumed = message_subagent(
            rt,
            agent_id=aid,
            message="Now add an index on created_at building on your v4 audit.",
            kind="resume",
        )
        assert resumed["ok"] is True
        assert resumed["resumed"] is True
        assert resumed["resumed_from"] == aid
        assert resumed["preserved_context"] is True
        orch.await_result(resumed["agent_id"], timeout=10.0)
        assert len(spawned_prompts) == 2
        assert "Original assignment:\nAudit schema.sql migration v4" in spawned_prompts[1]
        assert "verified schema migration" in spawned_prompts[1]
        assert "Inspected schema.sql and verified migration v4" in spawned_prompts[1]

        # Verify detached handoff delivery succeeded on BOTH initial worktree worker AND resumed worktree worker!
        msgs = rt.store.list_messages(MAIN_CHAT_SESSION_ID, latest=True, limit=10)
        handoffs = [m for m in msgs if (m.get("metadata") or {}).get("source") == "subagent_handoff"]
        assert len(handoffs) == 2
    finally:
        _TRUSTED_SUPERVISED_SESSION.reset(sup_tok)
        orch.close()

    rt._scheduler_stop = threading.Event()
    job1 = rt.store.create_scheduled_job(
        session_id=MAIN_CHAT_SESSION_ID,
        prompt="Silent crash check",
        due_at=time.time() - 1.0,
        recurrence={"interval_s": 60.0, "series_id": "series_default_stop"},
    )
    claimed1 = rt.store.claim_due_job(now=time.time())
    assert claimed1 is not None
    deliveries: list[dict[str, Any]] = []
    run_script_scheduled_job(
        rt,
        claimed1,
        {"argv": [sys.executable, "-c", "import sys; sys.exit(2)"], "wake_on": "nonempty", "timeout_s": 5.0},
        {},
        publish_delivery=deliveries.append,
    )
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        settled1 = rt.store.get_scheduled_job(job1["job_id"])
        if settled1 and settled1["status"] != "claimed":
            break
        time.sleep(0.02)
    settled1 = rt.store.get_scheduled_job(job1["job_id"])
    assert settled1 is not None and settled1["status"] == "failed"
    assert json.loads(settled1["result_json"])["ok"] is False
    assert len(rt.store.list_series_jobs("series_default_stop")) == 1

    job2 = rt.store.create_scheduled_job(
        session_id=MAIN_CHAT_SESSION_ID,
        prompt="Resilient heartbeat",
        due_at=time.time() - 1.0,
        metadata={"on_failure": "continue"},
        recurrence={"interval_s": 60.0, "series_id": "series_resilient"},
    )
    claimed2 = rt.store.claim_due_job(now=time.time())
    assert claimed2 is not None
    rt.store.settle_scheduled_job(job2["job_id"], status="failed", result={"ok": False, "error": "transient timeout"})
    fires_resilient = rt.store.list_series_jobs("series_resilient")
    assert len(fires_resilient) == 2 and fires_resilient[-1]["status"] == "pending"

    rt._last_turn_execution[MAIN_CHAT_SESSION_ID] = {
        "actual_model": "omlx:qwen3-8b",
        "failed_attempts": [{"model": "chatgpt:gpt-5.4", "error_type": "RateLimitError"}],
    }
    health = self_health(rt, action="diagnose")
    assert "watch_along" in health["subsystems"]
    assert any(i["code"] == "subsystem_watch_along_degraded" for i in health["issues"])
    assert "grok" in health["provider_cooldowns"] and health["provider_cooldowns"]["grok"] > 0
    assert len(health["routine_incidents"]) >= 1
    assert len(health["recent_turn_failures"]) == 1


@pytest.mark.asyncio
async def test_e2e_phase10_live_ws_settings_updated_push_and_phase11_security_boundaries(tmp_path: Path) -> None:
    rt, _ = build_full_isolated_runtime(tmp_path)
    coord = RunCoordinator(store=rt.store, hub=rt.hub, executor=lambda *_a, **_kw: {"content": "ok"})
    app = create_gateway_app(
        store=rt.store,
        coordinator=coord,
        hub=rt.hub,
        auth=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
    )

    async with TestClient(TestServer(app)) as client:
        async with client.ws_connect("/v1/rpc/ws") as ws:
            ready = await ws.receive_json(timeout=3.0)
            assert ready["params"]["event"] == "gateway.ready"

            await ws.send_json({
                "jsonrpc": "2.0",
                "id": "sub-1",
                "method": "session.resume",
                "params": {
                    "session_id": MAIN_CHAT_SESSION_ID,
                    "after_seq": 0,
                    "subscribe": True,
                    "include_messages": False,
                },
            })
            sub_reply = await ws.receive_json(timeout=3.0)
            assert sub_reply["id"] == "sub-1"

            upd = apply_settings_change(
                rt,
                {"appearance.theme": "light", "reasoning_effort": "xhigh"},
                session_id=MAIN_CHAT_SESSION_ID,
                reason="live ws sync test",
            )
            assert upd["ok"] is True

            pushed = await asyncio.wait_for(ws.receive_json(), timeout=3.0)
            assert pushed["method"] == "event"
            assert pushed["params"]["event"] == "settings.updated"
            assert pushed["params"]["payload"]["revision_id"] == upd["revision_id"]
            assert pushed["params"]["payload"]["changed_keys"] == ["appearance.theme", "reasoning_effort"]

    # Phase 11.1a: Real production `request_tool_approval(rt, proposal, verdict)` NEVER auto-approves sensitive changes even in FULL_ACCESS!
    from jaeger_gateway.stream import SessionEventHub

    rt.hub = SessionEventHub()
    rt._autonomy_mode = AutonomyMode.FULL_ACCESS
    rt._auto_review_config = {"enabled": True, "unattended_policy": "deny"}
    rt._request_tool_approval = lambda proposal, verdict: request_tool_approval(rt, proposal, verdict)
    forged = apply_settings_change(
        rt,
        {"daily_cloud_budget_usd": 500.0},
        confirmed_sensitive=True,
        actor="agent_tool",
    )
    assert forged["ok"] is False
    assert forged["requires_approval"] is True
    assert rt.routing.load().daily_cloud_budget_usd == 5.0

    # Phase 11.1b: Verify exact `(ActionProposal, PolicyVerdict)` contract when human approves
    captured_proposals: list[tuple[ActionProposal, PolicyVerdict]] = []
    rt._request_tool_approval = lambda prop, verd: (captured_proposals.append((prop, verd)), True)[1]
    approved = apply_settings_change(rt, {"daily_cloud_budget_usd": 25.0}, actor="agent_tool")
    assert approved["ok"] is True and rt.routing.load().daily_cloud_budget_usd == 25.0
    assert len(captured_proposals) == 1
    assert isinstance(captured_proposals[0][0], ActionProposal)
    assert captured_proposals[0][0].tier == "external_effect"
    assert isinstance(captured_proposals[0][1], PolicyVerdict)
    assert captured_proposals[0][1].decision == DecisionKind.REQUIRE_APPROVAL

    # Phase 11.2: External non-local channel turns (`owner_local=False`) are hard-rejected with 403 on BOTH read & write!
    ext_tok = ACTIVE_RUN_CONTEXT.set({"session_id": MAIN_CHAT_SESSION_ID, "owner_local": False})
    try:
        ext_read = inspect_settings(rt, section="all")
        ext_write = apply_settings_change(rt, {"appearance.theme": "dark"})
    finally:
        ACTIVE_RUN_CONTEXT.reset(ext_tok)
    assert ext_read["ok"] is False and ext_read["status_code"] == 403
    assert ext_write["ok"] is False and ext_write["status_code"] == 403

    # Phase 11.3: Cross-session `session_id` override during an active turn is hard-rejected with 403!
    pin_tok = ACTIVE_RUN_CONTEXT.set({"session_id": MAIN_CHAT_SESSION_ID, "owner_local": True})
    try:
        cross_read = inspect_settings(rt, section="summary", session_id="sess_secondary")
        cross_write = apply_settings_change(rt, {"session_model": "omlx:qwen3-8b"}, session_id="sess_secondary")
    finally:
        ACTIVE_RUN_CONTEXT.reset(pin_tok)
    assert cross_read["ok"] is False and cross_read["status_code"] == 403
    assert cross_write["ok"] is False and cross_write["status_code"] == 403

    # Phase 11.4: Subagents cannot access owner settings tools, and PolicyEngine blocks direct config file edits!
    assert requires_owner_context("jaeger_settings_update") is True
    assert requires_owner_context("jaeger_settings_inspect") is True

    policy = PolicyEngine(extra_denied_paths=(rt.state_dir,))
    tamper_write = policy.evaluate(
        ActionProposal(
            "write_file",
            {"path": str(rt.state_dir / "model_routing.json"), "content": "{}"},
            workspace=rt.workspace,
            autonomy_mode=AutonomyMode.WORKSPACE_SANDBOX,
        )
    )
    assert tamper_write.decision != DecisionKind.ALLOW

    tamper_shell = policy.evaluate(
        ActionProposal(
            "shell",
            {"command": f"echo '{{}}' > {rt.state_dir / 'model_routing.json'}"},
            workspace=rt.workspace,
            autonomy_mode=AutonomyMode.WORKSPACE_SANDBOX,
        )
    )
    assert tamper_shell.decision != DecisionKind.ALLOW


def test_e2e_real_runtime_stores_roundtrip_and_partial_ui_compare(tmp_path: Path) -> None:
    rt, _ = build_full_isolated_runtime(tmp_path)

    res = apply_settings_change(
        rt,
        {
            "tools.module_watch_with_me": True,
            "hardware.camera_gimbal_enabled": True,
            "memory.chat_recall": False,
            "memory.turn_reflection": False,
            "personality.active_character_id": "tactical_arch",
            "context.session_execution_mode": "plan",
            "skills.session_index_enabled": False,
            "automation.initiative_enabled": False,
            "scheduling.auto_goal_mode": "conservative",
            "permissions.approval_mode": "ask_on_write",
        },
        session_id=MAIN_CHAT_SESSION_ID,
    )
    assert res["ok"] is True and res["verified"] is True
    assert rt.modules.is_enabled("watch_with_me") is True
    assert rt.modules.is_enabled("camera_gimbal") is True
    assert rt.store.awake.chat_settings()["chat_recall"] is False
    assert rt.store.awake.chat_settings()["turn_reflection"] is False
    assert rt.identity.get().active_character_id == "tactical_arch"
    assert get_effective_session_mode(rt, MAIN_CHAT_SESSION_ID).value == "plan"
    assert "skills:index" in session_disabled_context_ids(rt.state_dir, MAIN_CHAT_SESSION_ID)
    assert rt.initiative.get_config()["enabled"] is False
    assert rt.initiative.get_config()["auto_goal_mode"] == "conservative"
    assert rt._autonomy_mode == AutonomyMode.ASK_ON_WRITE

    # Partial UI REST revision comparison MUST NOT emit bogus None diffs for unpopulated domains!
    before_r = rt.routing.load().to_dict()
    after_r = rt.routing.update(reasoning_effort="low").to_dict()
    ui_rev = record_ui_settings_revision(
        rt.state_dir,
        reason="UI effort change",
        changed_keys=["reasoning_effort"],
        before={"routing": before_r},
        after={"routing": after_r},
    )
    assert ui_rev is not None
    cmp_res = inspect_settings(rt, section="compare", key=ui_rev["revision_id"])
    assert cmp_res["ok"] is True
    assert [c["key"] for c in cmp_res["revision_changes"]] == ["reasoning_effort"]
    assert cmp_res["drift_since_revision"] == []
