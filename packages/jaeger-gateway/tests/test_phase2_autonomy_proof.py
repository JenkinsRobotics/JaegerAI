"""Phase 2 autonomous orchestration proof: unattended completion, fail-closed verification, cancellation, and restart recovery."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from jaeger_gateway.global_events import GlobalEventBus
from jaeger_gateway.runtime_modules.board_worker_coordinator import (
    launch_board_assignment,
    reconcile_board_results,
    task_board_update,
)
from jaeger_gateway.store import GatewayStore
from jaeger_orchestration import AssignmentRuntime, SpecialistBot, TaskBoard


def _make_runtime(tmp_path: Path, *, worker_behavior: Any = None) -> Any:
    ws = tmp_path / "workspace"
    ws.mkdir(parents=True, exist_ok=True)
    state = tmp_path / "state"
    state.mkdir(parents=True, exist_ok=True)
    store = GatewayStore(state / "gateway.sqlite3")
    board = TaskBoard(state)
    assignments = AssignmentRuntime(state)
    bus = GlobalEventBus()
    bot = SpecialistBot(
        bot_id="codex",
        name="Codex Worker",
        specialty="Coding and tests",
        instructions="Execute assigned engineering tasks and verify results.",
        enabled=True,
    )
    cancelled: list[str] = []
    recorded_actions: list[dict[str, Any]] = []

    def _verify(completion: dict[str, Any]) -> dict[str, Any]:
        artifacts = list(completion.get("artifacts") or [])
        missing = [rel for rel in artifacts if not (ws / rel).is_file()]
        if missing:
            return {"status": "failed", "error": f"Missing required artifact(s): {', '.join(missing)}", "artifacts": []}
        return {"status": "verified", "artifacts": artifacts}

    class _FakeSubagents:
        def __init__(self) -> None:
            self._count = 0

        def spawn(
            self,
            prompt: str,
            *,
            on_start: Any = None,
            on_complete: Any = None,
            **_kw: Any,
        ) -> str:
            self._count += 1
            aid = f"sub_{self._count}"
            if callable(on_start):
                on_start(aid)
            if callable(worker_behavior) and callable(on_complete):
                res = worker_behavior(aid, ws, prompt)
                on_complete({**res, "agent_id": aid})
            return aid

        def cancel(self, agent_id: str, *, reason: str = "") -> bool:
            cancelled.append(f"{agent_id}:{reason}")
            return True

    rt = SimpleNamespace(
        workspace=ws,
        state_dir=state,
        store=store,
        task_board=board,
        assignments=assignments,
        global_bus=bus,
        subagents=_FakeSubagents(),
        bot_roster=SimpleNamespace(get=lambda bid: bot if bid == "codex" else None),
        model_ledger=SimpleNamespace(record_call=lambda **_kw: None),
        authorized_grants=SimpleNamespace(get_settings=lambda: SimpleNamespace(owner_autonomy=True)),
        initiative=SimpleNamespace(
            get_config=lambda: {"enabled": True, "auto_goal_mode": "proactive"},
            record_action=lambda **kw: recorded_actions.append(kw),
        ),
        remote_hosts=SimpleNamespace(list_public=list),
        dossiers=SimpleNamespace(
            render_prompt_block=lambda *_a, **_kw: "",
            record_run=lambda *_a, **_kw: None,
        ),
        learning=SimpleNamespace(list_goals=lambda status=None: []),
        board_dispatcher=SimpleNamespace(poke=lambda: None),
        _active_board_items={},
        _subagent_meta={},
        _verify_workspace_completion=_verify,
        _cancelled=cancelled,
        _recorded_actions=recorded_actions,
        model=SimpleNamespace(model_id="codex:gpt-6-sol", name="codex:gpt-6-sol"),
        routing=SimpleNamespace(load=lambda: SimpleNamespace(primary="codex:gpt-6-sol")),
    )
    return rt


def test_unattended_board_item_verifies_artifact_and_emits_board_settled(tmp_path: Path) -> None:
    """End-to-end unattended completion: claim -> write artifact -> verify -> done -> board.settled event."""
    def _worker(_aid: str, ws: Path, _prompt: str) -> dict[str, Any]:
        out = ws / "out" / "report.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("# Verified Report\nAll 4 fixtures passed.\n", encoding="utf-8")
        return {
            "verdict": "complete",
            "content": "Built out/report.md and verified all 4 fixtures.",
            "steps": 2,
            "tool_calls": [{"tool": "write_file", "ok": True, "arguments": {"path": "out/report.md"}}],
        }

    rt = _make_runtime(tmp_path, worker_behavior=_worker)
    item = rt.task_board.add_batch([{
        "title": "Verify Relay Fixtures",
        "brief": "Run calibration suite and save report.",
        "for_bot": "codex",
        "completion": {"artifacts": ["out/report.md"]},
    }])[0]
    claimed = rt.task_board.move(item.item_id, "take", actor_kind="dispatcher", bot_id="codex")
    assert claimed.state == "working" and claimed.item_id == item.item_id
    enq = rt.assignments.enqueue(
        assignee="codex", title=item.title, brief=item.brief,
        requester="task_board", origin="board", reply="none", board_item_id=item.item_id,
    )
    aid = str(enq["assignment"]["assignment_id"])
    assert launch_board_assignment(rt, claimed, "codex", aid) is True

    final = rt.task_board.get(item.item_id)
    assert final is not None and final.state == "done"
    assert final.verification.get("status") == "verified"
    recent = rt.global_bus.recent()
    assert any(ev.get("event") == "board.settled" and ev["payload"]["state"] == "done" for ev in recent)


def test_unattended_board_item_fails_closed_when_artifact_missing(tmp_path: Path) -> None:
    """Worker claiming complete without producing required artifact MUST settle failed, never done."""
    def _lying_worker(_aid: str, _ws: Path, _prompt: str) -> dict[str, Any]:
        return {
            "verdict": "complete",
            "content": "Done! (did not actually write the file)",
            "steps": 1,
            "tool_calls": [{"tool": "read_file", "ok": True, "arguments": {"path": "README.md"}}],
        }

    rt = _make_runtime(tmp_path, worker_behavior=_lying_worker)
    item = rt.task_board.add_batch([{
        "title": "Write Artifact",
        "brief": "Create required deliverable.",
        "for_bot": "codex",
        "completion": {"artifacts": ["out/missing.md"]},
    }])[0]
    claimed = rt.task_board.move(item.item_id, "take", actor_kind="dispatcher", bot_id="codex")
    assert claimed.state == "working"
    enq = rt.assignments.enqueue(
        assignee="codex", title=item.title, brief=item.brief,
        requester="task_board", origin="board", reply="none", board_item_id=item.item_id,
    )
    launch_board_assignment(rt, claimed, "codex", str(enq["assignment"]["assignment_id"]))

    final = rt.task_board.get(item.item_id)
    assert final is not None and final.state == "failed"
    assert "Missing required artifact" in final.result
    recent = rt.global_bus.recent()
    assert any(ev.get("event") == "board.settled" and ev["payload"]["state"] == "failed" for ev in recent)


def test_board_item_cancellation_and_daemon_restart_reconciliation(tmp_path: Path) -> None:
    """Cancellation stops running worker cleanly; restart reconciles durable receipts without re-running."""
    rt = _make_runtime(tmp_path, worker_behavior=None)
    # 1. Cancellation path.
    item_cancel = rt.task_board.add_batch([{"title": "Cancelable Task", "brief": "Long build", "for_bot": "codex"}])[0]
    claimed = rt.task_board.move(item_cancel.item_id, "take", actor_kind="dispatcher", bot_id="codex")
    assert claimed.state == "working"
    enq = rt.assignments.enqueue(
        assignee="codex", title=item_cancel.title, brief=item_cancel.brief,
        requester="task_board", origin="board", reply="none", board_item_id=item_cancel.item_id,
    )
    launch_board_assignment(rt, claimed, "codex", str(enq["assignment"]["assignment_id"]))
    res = task_board_update(rt, item_id=item_cancel.item_id, move="cancel", text="Owner stopped", actor_kind="owner")
    assert res["ok"] is True
    assert rt.task_board.get(item_cancel.item_id).state == "cancelled"
    assert any(entry.startswith("sub_1:") for entry in rt._cancelled)

    # 2. Restart reconciliation path: worker settled in SQLite AssignmentRuntime right before crash.
    item_rec = rt.task_board.add_batch([{
        "title": "Restart Survivable Task",
        "brief": "Produce deliverable",
        "for_bot": "codex",
        "completion": {"artifacts": ["out/survived.md"]},
    }])[0]
    (rt.workspace / "out").mkdir(parents=True, exist_ok=True)
    (rt.workspace / "out" / "survived.md").write_text("ok\n", encoding="utf-8")
    claimed2 = rt.task_board.move(item_rec.item_id, "take", actor_kind="dispatcher", bot_id="codex")
    assert claimed2.state == "working"
    enq2 = rt.assignments.enqueue(
        assignee="codex", title=item_rec.title, brief=item_rec.brief,
        requester="task_board", origin="board", reply="none", board_item_id=item_rec.item_id,
    )
    asg2 = str(enq2["assignment"]["assignment_id"])
    rt.assignments.start_execution(asg2, agent_id="sub_before_crash")
    from jaeger_orchestration.assignment_runtime import TurnEvidence

    rt.assignments.record_execution_end(
        asg2,
        verdict="complete",
        content="Completed before daemon restart.",
        evidence=TurnEvidence(ok_tool_calls=2, verification={"status": "verified", "artifacts": ["out/survived.md"]}),
    )
    # Simulate fresh daemon boot reopening SQLite while item is still 'working'.
    rt_restarted = SimpleNamespace(
        task_board=TaskBoard(rt.state_dir),
        assignments=AssignmentRuntime(rt.state_dir),
    )
    assert rt_restarted.task_board.get(item_rec.item_id).state == "working"
    reconcile_board_results(rt_restarted)
    recovered = rt_restarted.task_board.get(item_rec.item_id)
    assert recovered is not None and recovered.state == "done"
    assert "Completed before daemon restart" in recovered.result


def test_autonomous_background_model_prefers_cloud_coding_model_over_local_4b(monkeypatch: Any) -> None:
    """When background is a small local model but coding_model is cloud, autonomous tool workers use coding_model."""
    from jaeger_gateway.runtime_modules import turn_model_router as tmr
    from jaeger_models.hybrid_routing import HybridRoutingConfig

    cfg = HybridRoutingConfig(
        primary="codex:gpt-6-sol",
        background="omlx:Qwen3-4B-Instruct-2507-4bit",
        coding_model="codex:gpt-6-sol",
        fallback="omlx:Qwen3-4B-Instruct-2507-4bit",
        jev_local_model="omlx:Qwen3-4B-Instruct-2507-4bit",
    )
    built: list[str] = []

    def _fake_build(_rt: Any, *, model: str) -> Any:
        built.append(model)
        return SimpleNamespace(model_id=model, name=model)

    monkeypatch.setattr(tmr, "build_runtime_model", _fake_build)
    monkeypatch.setattr(
        tmr,
        "evaluate_resource_route",
        lambda _rt, ctx, **_kw: {"target": ctx["target"], "circuit_tripped": False},
    )
    rt = SimpleNamespace(
        model=SimpleNamespace(model_id="codex:gpt-6-sol"),
        routing=SimpleNamespace(load=lambda: cfg),
        reliability=SimpleNamespace(classify_error=lambda _e: "transient"),
        provider_rests=None,
    )
    chosen = tmr.background_model(rt, is_autonomous=True)
    primary = getattr(chosen, "primary", chosen)
    assert primary.model_id == "codex:gpt-6-sol"
    assert built[0] == "codex:gpt-6-sol"


def test_task_board_reopen_clears_stale_verification(tmp_path: Path) -> None:
    """Reopening a failed board item clears stale verification_json so the next attempt sees clean state."""
    board = TaskBoard(tmp_path / "state")
    item = board.add_batch([{
        "title": "Retryable Deliverable",
        "brief": "Write out/file.md",
        "completion": {"artifacts": ["out/file.md"]},
    }])[0]
    board.move(item.item_id, "take", actor_kind="dispatcher", bot_id="codex")
    board.move(
        item.item_id,
        "failed",
        actor_kind="dispatcher",
        text="Missing artifact",
        verification={"status": "failed", "error": "Missing artifact"},
    )
    assert board.get(item.item_id).verification.get("status") == "failed"
    reopened = board.move(item.item_id, "reopen", actor_kind="owner")
    assert reopened.state == "ready"
    assert reopened.verification == {}


def test_cloud_exhaustion_defers_board_and_queues_assignment(tmp_path: Path) -> None:
    from jaeger_gateway.runtime_modules.subagent_loop_builder import _worker_model
    from jaeger_models.fallback_chain import FallbackReason
    from jaeger_models.hybrid_routing import HybridRoutingStore
    from jaeger_models.preflight import PreflightBlockedError, PreflightGate

    def worker(aid, _ws, _prompt):
        route = rt._subagent_meta[aid]["inherited_route"]
        model = _worker_model(rt, aid, None, route, admitted=True, is_autonomous=True)
        try:
            model.complete([])
        except PreflightBlockedError as exc:
            return {"verdict": "failed", "error": str(exc)}
        raise AssertionError("Exhausted providers should never execute")

    rt = _make_runtime(tmp_path, worker_behavior=worker)
    rt.routing = HybridRoutingStore(rt.state_dir)
    rt.routing.update(worker_policy="cloud_only", primary="codex:a", fallback="omlx:b")
    rt.preflight_gate = PreflightGate(config_provider=rt.routing.load)
    rt.preflight_gate.rests.mark_resting("codex", FallbackReason.RATE_LIMITED)
    item = rt.task_board.add_batch([{"title": "Retry cloud", "brief": "Retry", "for_bot": "codex"}])[0]
    claimed = rt.task_board.move(item.item_id, "take", actor_kind="dispatcher", bot_id="codex")
    enq = rt.assignments.enqueue(
        assignee="codex", title=item.title, brief=item.brief,
        requester="task_board", origin="board", reply="none", board_item_id=item.item_id,
    )
    aid = enq["assignment"]["assignment_id"]
    assert launch_board_assignment(rt, claimed, "codex", aid)
    assert rt.task_board.get(item.item_id).later_at is not None
    assert rt.assignments.get(aid).status == "queued"
    assert rt.assignments.get(aid).outcome == "deferred"
