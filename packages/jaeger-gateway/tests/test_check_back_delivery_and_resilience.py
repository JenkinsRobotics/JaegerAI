"""Non-mocked regression tests for check-back live delivery, worker resilience, and loop continuity."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace as NS

from jaeger_gateway.runtime_modules.assignment_coordinator import (
    _deliver_check_back_result,
    _resolve_live_dispatch_session,
    check_back_and_assignments_tick,
)
from jaeger_gateway.runtime_modules.subagent_loop_builder import (
    _OUTWARD_SHELL_RE,
    _GovernorGuardedModel,
    guard_local_model_port,
)
from jaeger_gateway.store import GatewayStore
from jaeger_loop.convergence import TaskConvergenceController
from jaeger_orchestration import AssignmentRuntime, CheckBackStore, SpecialistBot
from jaeger_tools.registry import ToolRegistry, ToolResult, ToolSpec, bind_tool_session


def _promote_dispatch(store: GatewayStore, session_id: str) -> None:
    with store._connect() as conn:  # noqa: SLF001
        conn.execute("INSERT OR REPLACE INTO dispatch_home(singleton, session_id) VALUES (1, ?)", (session_id,))
        conn.commit()


def test_check_back_tool_targets_live_dispatch_and_pins_assignee(tmp_path: Path) -> None:
    from jaeger_gateway.runtime import ModularGatewayRuntime

    ws = tmp_path / "ws"
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        promoted = rt.store.create_session(title="Who are you")["session_id"]
        _promote_dispatch(rt.store, promoted)
        rt.store.update_session_preferences("sess_jaeger_chat", model=None, workspace=None, archived=True)

        with bind_tool_session("sess_jaeger_chat"):
            res = rt.tools.execute(
                "check_back",
                {
                    "when": "in 10 minutes",
                    "note": "Verify Jaeger self-qualification in JaegerAI-personal-droid",
                    "assignee": "systems_principal",
                },
            )
        assert res.ok, res.error
        pending = rt.check_backs.list_items(status="pending")
        assert len(pending) == 1
        assert pending[0].session_id == promoted
        assert pending[0].assignee == "systems_principal"
    finally:
        rt.close()


def test_deliver_check_back_result_routes_from_archived_sess_to_live_dispatch(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite")
    promoted = store.create_session(title="Live Dispatch")["session_id"]
    _promote_dispatch(store, promoted)
    store.update_session_preferences("sess_jaeger_chat", model=None, workspace=None, archived=True)

    published: list[tuple[str, str, dict]] = []
    wakes: list[dict] = []
    rt = NS(
        store=store,
        hub=NS(publish=lambda sid, ev, payload: published.append((sid, ev, payload))),
        reactive_wake=NS(on_assignment_wake=lambda **kw: wakes.append(kw)),
    )

    assert _resolve_live_dispatch_session(rt, "sess_jaeger_chat") == promoted

    rec = NS(
        assignment_id="as_cb_demo1234",
        requester="sess_jaeger_chat",
        assignee="systems_principal",
        title="Check-back: verify qualification",
        goal_id="jaeger-self-qualification",
    )
    _deliver_check_back_result(rt, rec, {"status": "completed"}, "All 12 checks passed.", "", 5)

    msgs = store.list_messages(promoted, limit=10)
    assert any("All 12 checks passed." in str(m.get("content") or "") for m in msgs)
    assert any(sid == promoted and ev == "message.appended" for sid, ev, _ in published)
    assert len(wakes) == 1 and wakes[0]["session_id"] == promoted


def test_check_back_tick_honors_pinned_assignee_over_keyword_match(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gw.sqlite")
    promoted = store.create_session(title="Live Dispatch")["session_id"]
    _promote_dispatch(store, promoted)
    cb_store = CheckBackStore(tmp_path)
    asg_rt = AssignmentRuntime(tmp_path)

    # Note contains 'droid' which would normally keyword-route to robotics_architect
    cb_store.schedule(
        when="2020-01-01T00:00:00Z",
        note="Inspect JaegerAI-personal-droid repo",
        session_id="sess_jaeger_chat",
        assignee="systems_principal",
        now=1_000_000.0,
    )
    sys_bot = SpecialistBot(bot_id="systems_principal", name="Rivet", specialty="systems", instructions="i", enabled=True)
    rob_bot = SpecialistBot(bot_id="robotics_architect", name="Caliper", specialty="robotics", instructions="i", enabled=True)
    roster = NS(list_bots=lambda: [rob_bot, sys_bot], pick_best_bot=lambda _txt: rob_bot)

    rt = NS(
        store=store,
        check_backs=cb_store,
        assignments=asg_rt,
        bot_roster=roster,
        governor=NS(snapshot=lambda: {"estop_active": False, "active_owner_runs": 0}),
        subagents=NS(list_agents=lambda **kw: []),
        initiative=NS(get_config=lambda: {"enabled": True}),
        learning=NS(list_goals=lambda **kw: []),
        task_board=NS(paused_plan_ids=lambda: set()),
        board_dispatcher=NS(poke=lambda: None),
    )

    # Patch run_assignment_worker indirectly by making assignee busy? Instead just check enqueued record!
    # We keep subagents empty so enqueue runs; prevent actual spawn by temporarily disabling spawn or checking DB after enqueue.
    rt.subagents.list_agents = lambda **kw: [{"status": "running", "role": "systems_principal", "is_autonomous": False}]
    out = check_back_and_assignments_tick(rt, {})
    assert out["acted"] is True
    queued = asg_rt.list_assignments(status=("queued",), limit=10)
    assert len(queued) == 1
    assert queued[0].assignee == "systems_principal"
    assert queued[0].requester == promoted


def test_load_workspace_skill_alias_normalization_prevents_missing_arg_loop(tmp_path: Path) -> None:
    seen: list[dict] = []
    reg = ToolRegistry(workspace=tmp_path)
    reg.register(
        ToolSpec(
            name="load_workspace_skill",
            description="Load skill",
            schema={"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
            handler=lambda args: (seen.append(dict(args)), ToolResult("load_workspace_skill", True, output=args["name"]))[1],
            read_only=True,
        )
    )

    for alias_key in ("skill", "skill_name", "id"):
        res = reg.execute("load_workspace_skill", {alias_key: "jaeger-bug-defense"})
        assert res.ok and res.output == "jaeger-bug-defense"

    missing = reg.execute("load_workspace_skill", {})
    assert not missing.ok
    assert 'Example: {"name":' in (missing.error or "")


def test_convergence_allow_continue_after_verify_does_not_halt_early(tmp_path: Path) -> None:
    ctrl = TaskConvergenceController("fix the bug and deploy", workspace=tmp_path)
    ctrl.record_tool_result("edit_file", {"path": "a.py"}, ok=True, read_only=False)
    ctrl.record_tool_result("shell", {"command": "pytest tests/test_a.py"}, ok=True, returncode=0, read_only=False)
    assert ctrl.force_synthesis_reason(tmp_path, allow_continue_after_verify=False) is not None
    assert ctrl.force_synthesis_reason(tmp_path, allow_continue_after_verify=True) is None


def test_outward_shell_classifier_allows_local_checks_and_flags_push() -> None:
    assert not _OUTWARD_SHELL_RE.search("pytest -q packages/jaeger-gateway/tests")
    assert not _OUTWARD_SHELL_RE.search("git status -sb && git diff --stat")
    assert _OUTWARD_SHELL_RE.search("git push origin master")
    assert _OUTWARD_SHELL_RE.search("curl -X POST https://api.example.com/deploy -d '{}'")


def test_governor_guarded_local_model_falls_back_on_eviction_failure() -> None:
    local = NS(model_id="omlx:Ministral-3-3B-Instruct-2512-4bit", name="omlx:Ministral-3-3B-Instruct-2512-4bit", complete=lambda *_a, **_kw: "local")
    cloud = NS(model_id="codex:gpt-6.3-astra", name="codex:gpt-6.3-astra", complete=lambda *_a, **_kw: {"content": "cloud_ok"})
    gov = NS(
        acquire_heavy_model=lambda *_a, **_kw: (False, "eviction_failed:omlx:pinned"),
        release_heavy_model=lambda *_a: None,
    )
    guarded = guard_local_model_port(
        local,
        governor=gov,
        owner_tag="sub_test",
        is_autonomous=True,
        fallback_factory=lambda: cloud,
    )
    assert isinstance(guarded, _GovernorGuardedModel)
    assert guarded.complete([{"role": "user", "content": "hi"}]) == {"content": "cloud_ok"}


def test_subagent_sub_prefix_check_back_routes_to_live_dispatch(tmp_path: Path) -> None:
    from jaeger_gateway.runtime import ModularGatewayRuntime

    ws = tmp_path / "ws"
    ws.mkdir()
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=ws, portable_core=True)
    try:
        promoted = rt.store.create_session(title="Live Dispatch")["session_id"]
        _promote_dispatch(rt.store, promoted)
        with bind_tool_session("sub_reliability_auditor_7b69ca76"):
            res = rt.tools.execute("check_back", {"when": "in 10 minutes", "note": "Review J016", "assignee": "reliability_auditor"})
        assert res.ok, res.error
        assert rt.check_backs.list_items(status="pending")[0].session_id == promoted
        assert _resolve_live_dispatch_session(rt, "sub_reliability_auditor_7b69ca76") == promoted
    finally:
        rt.close()


def test_empty_step_one_retries_with_tools_before_recover_empty(tmp_path: Path) -> None:
    from jaeger_loop.loop import AgentLoop
    from jaeger_models.router import ReplayModel

    reg = ToolRegistry(workspace=tmp_path)
    reg.register(ToolSpec(
        name="read_file", description="Read", schema={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
        handler=lambda _a: ToolResult("read_file", True, output="file_contents_ok"), read_only=True,
    ))
    model = ReplayModel([
        {"content": "", "tool_calls": []},
        {"content": "", "tool_calls": [{"id": "c1", "name": "read_file", "arguments": {"path": "a.txt"}}]},
        {"content": "Verified file_contents_ok", "tool_calls": []},
    ])
    loop = AgentLoop(model=model, tools=reg, workspace=tmp_path)
    res = loop.run_turn("Inspect a.txt", max_steps=6)
    assert res["verdict"] == "complete"
    assert "file_contents_ok" in res["content"]
    assert len(res["tool_calls"]) == 1


def test_grok_stream_deduplicates_whole_messages_and_appends_result_suffix() -> None:
    import json
    from jaeger_models.cli_subscription import CliSubscriptionModel

    m = CliSubscriptionModel("grok:grok-4.7")
    chunks: list[str] = []
    usage: dict[str, int] = {}
    events = [
        {"type": "assistant", "timestamp_ms": 1, "message": {"content": [{"type": "text", "text": "I'll inspect the assigned log."}]}},
        {"type": "assistant", "timestamp_ms": 2, "message": {"content": [{"type": "text", "text": "I'll inspect the assigned log."}]}},
        {"type": "assistant", "timestamp_ms": 3, "message": {"content": [{"type": "text", "text": "I'll inspect the assigned log. Found timeout."}]}},
        {"type": "result", "result": "I'll inspect the assigned log. Found timeout. Fix verified."},
    ]
    for ev in events:
        m._consume_stream_line(json.dumps(ev), chunks, usage)  # noqa: SLF001
    assert "".join(chunks) == "I'll inspect the assigned log. Found timeout. Fix verified."


def test_progress_aware_check_back_resets_stall_cap(tmp_path: Path) -> None:
    import pytest
    from jaeger_orchestration.task_board import CheckBackStore

    store = CheckBackStore(tmp_path)
    t = 1_700_000_000.0
    for i in range(6):
        cb = store.schedule(
            when="in 1 minute",
            note="Overnight CI loop",
            goal_id="goal_overnight",
            dedupe_key="overnight_ci",
            made_progress=True,
            max_attempts=3,
            now=t + i * 120.0,
        )
        assert cb.attempt == 1
        assert len(store.claim_due(now=t + i * 120.0 + 70.0)) == 1
    # Now 3 consecutive no-progress cycles hit the cap of 3
    for j in range(3):
        cb = store.schedule(
            when="in 1 minute",
            note="Overnight CI loop",
            goal_id="goal_overnight",
            dedupe_key="overnight_ci",
            made_progress=False,
            max_attempts=3,
            now=t + 1000.0 + j * 400.0,
        )
        assert cb.attempt == j + 1
        assert len(store.claim_due(now=cb.due_at + 1.0)) == 1
    with pytest.raises(ValueError, match="Check-back chain cap reached"):
        store.schedule(
            when="in 1 minute",
            note="Overnight CI loop",
            goal_id="goal_overnight",
            dedupe_key="overnight_ci",
            made_progress=False,
            max_attempts=3,
            now=t + 2500.0,
        )


def test_bare_intent_step_one_nudges_tool_execution(tmp_path: Path) -> None:
    from jaeger_loop.loop import AgentLoop
    from jaeger_models.router import ReplayModel

    reg = ToolRegistry(workspace=tmp_path)
    reg.register(ToolSpec(
        name="read_file", description="Read", schema={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
        handler=lambda _a: ToolResult("read_file", True, output="verified_evidence_123"), read_only=True,
    ))
    model = ReplayModel([
        {"content": "I'll inspect a.txt and trace the failure.", "tool_calls": []},
        {"content": "", "tool_calls": [{"id": "c1", "name": "read_file", "arguments": {"path": "a.txt"}}]},
        {"content": "Confirmed verified_evidence_123.", "tool_calls": []},
    ])
    loop = AgentLoop(model=model, tools=reg, workspace=tmp_path)
    res = loop.run_turn("Inspect a.txt", max_steps=6)
    assert res["verdict"] == "complete"
    assert "verified_evidence_123" in res["content"]
    assert len(res["tool_calls"]) == 1


def test_read_only_git_inspect_and_self_health_diagnose_registered(tmp_path: Path) -> None:
    from jaeger_gateway.runtime import ModularGatewayRuntime

    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state", portable_core=False)
    try:
        git_spec = rt.tools._tools.get("git_inspect")  # noqa: SLF001
        health_spec = rt.tools._tools.get("self_health_diagnose")  # noqa: SLF001
        assert git_spec is not None and git_spec.read_only is True
        assert health_spec is not None and health_spec.read_only is True
    finally:
        rt.close()


def test_goal_watchdog_nudges_stalled_active_goal_once(tmp_path: Path) -> None:
    import time
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_gateway.runtime_modules.assignment_reporting import _reconcile_stalled_active_goals

    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state", portable_core=True)
    try:
        t_now = time.time()
        rt.learning.upsert_goal(
            goal_id="goal_stalled_1",
            domain="engineering",
            title="Finish 0.1.0 CI",
            status="active",
            priority=1,
            checkpoint={"last_auto_at": t_now - 3600.0},
            notes="Still 2 tasks left",
        )
        t0 = t_now + 3600.0
        assert _reconcile_stalled_active_goals(rt, now=t0, cooldown_s=1800.0) is True
        pending = rt.check_backs.list_items(status="pending")
        assert len(pending) == 1 and pending[0].goal_id == "goal_stalled_1"
        # Cooldown + pending check-back prevents duplicate nudge
        assert _reconcile_stalled_active_goals(rt, now=t0 + 60.0, cooldown_s=1800.0) is False
    finally:
        rt.close()


