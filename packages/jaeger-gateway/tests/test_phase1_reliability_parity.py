"""Deterministic Phase 1 Reliability & Parity regression tests (R1-01..R1-09, R2-04, R2-06)."""

from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request

from jaeger_gateway.compat.hermes.phone_protocol import transcript
from jaeger_gateway.routes_memory_research import register_memory_research_routes
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.assignment_coordinator import extract_turn_evidence
from jaeger_gateway.runtime_modules.assignment_reporting import (
    _reconcile_stalled_active_goals,
    is_goal_eligible_for_background,
)
from jaeger_gateway.runtime_modules.autonomy_http_service import build_decision_digest
from jaeger_gateway.runtime_modules.board_worker_coordinator import (
    reconcile_board_results,
    run_board_item_worker,
)
from jaeger_gateway.runtime_modules.session_lifecycle import session_compress
from jaeger_gateway.runtime_modules.slash_commands import _handle_goal_status
from jaeger_loop.turn_harness import _maybe_retry_bare_intent_first_step
from jaeger_models import omlx
from jaeger_orchestration.task_board import TaskBoard, TaskBoardDispatcher


def test_paused_goal_cannot_reactivate_on_budget_continuation_or_dispatch(tmp_path: Path) -> None:
    """R1-01: Pausing a goal while a worker is in flight must hold across budget_exhausted and future dispatch."""
    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    try:
        goal = rt.learning.upsert_goal(
            goal_id="goal_pause_hold",
            domain="engineering",
            title="Pause authority test",
            status="active",
            priority=1,
            checkpoint={"owner_note": "initial"},
        )
        callbacks: list = []

        def _fake_spawn(task, **kwargs):
            callbacks.append(kwargs["on_complete"])
            return f"sub_pause_{len(callbacks)}"

        rt.subagents.spawn = _fake_spawn  # type: ignore[method-assign]
        out = rt._autonomous_goal_step({"goal": {**goal.to_dict(), "_item_kind": "goal"}})  # noqa: SLF001
        assert out["acted"] is True

        # Owner pauses goal and adds a checkpoint note while worker is in flight.
        rt.learning.upsert_goal(
            goal_id="goal_pause_hold",
            domain="engineering",
            title="Pause authority test",
            status="paused",
            priority=1,
            checkpoint={"owner_note": "paused_by_owner"},
        )

        callbacks[-1](
            {
                "agent_id": "sub_pause_1",
                "content": "**Edited module and hit step cap.**",
                "steps": 30,
                "verdict": "budget_exhausted",
                "tool_calls": [{"tool": "write_file", "args": {"path": "a.py"}, "ok": True}],
            }
        )

        reloaded = next(g for g in rt.learning.list_goals(status=None) if g.goal_id == "goal_pause_hold")
        assert reloaded.status == "paused"
        assert reloaded.checkpoint.get("owner_note") == "paused_by_owner"

        # Subsequent dispatch attempt with stale active payload must also refuse.
        out2 = rt._autonomous_goal_step({"goal": {**goal.to_dict(), "_item_kind": "goal"}})  # noqa: SLF001
        assert out2["acted"] is False
        assert out2["reason"] == "goal_inactive"
    finally:
        rt.close()


def test_board_worker_refuses_launch_when_parent_goal_paused(tmp_path: Path) -> None:
    """R1-01: Board worker refuses to launch items under a paused normal parent goal."""
    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    try:
        rt.learning.upsert_goal(
            goal_id="goal_parent_paused",
            domain="engineering",
            title="Parent goal",
            status="paused",
            priority=1,
        )
        item = rt.task_board.add_item(
            title="Child board task",
            brief="Do work",
            for_bot="systems_principal",
            goal_id="goal_parent_paused",
        )
        assert run_board_item_worker(rt, item, "systems_principal") is False
        assert rt.assignments.list_assignments(board_item_id=item.item_id, limit=5) == []
    finally:
        rt.close()


def test_failed_and_empty_worker_results_never_journal_goal_completed(tmp_path: Path) -> None:
    """R1-02: Empty output, failed verdict with prose, and blocked turns must never journal goal_completed."""
    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    try:
        goal = rt.learning.upsert_goal(
            goal_id="goal_honest_journal",
            domain="engineering",
            title="Honest journal test",
            status="active",
            priority=1,
        )
        callbacks: list = []

        def _fake_spawn(task, **kwargs):
            callbacks.append(kwargs["on_complete"])
            return f"sub_j_{len(callbacks)}"

        rt.subagents.spawn = _fake_spawn  # type: ignore[method-assign]

        # 1. Empty output (provider failure) -> logged as goal_failed
        rt._autonomous_goal_step({"goal": {**goal.to_dict(), "_item_kind": "goal"}})  # noqa: SLF001
        callbacks[-1]({"agent_id": "sub_j_1", "content": "", "verdict": "error", "error": "provider_500"})

        # 2. Failed verdict with plausible prose -> logged as goal_failed, NOT goal_completed
        rt._autonomous_goal_step({"goal": {**goal.to_dict(), "_item_kind": "goal"}})  # noqa: SLF001
        callbacks[-1](
            {
                "agent_id": "sub_j_2",
                "content": "**Looks good overall, tried editing the file.**",
                "steps": 4,
                "verdict": "loop_halted",
                "ok": False,
                "tool_calls": [{"tool": "write_file", "args": {"path": "x.py"}, "ok": True}],
            }
        )

        # 3. Non-terminal active progress -> logged as goal_progress, NOT goal_completed
        rt._autonomous_goal_step({"goal": {**goal.to_dict(), "_item_kind": "goal"}})  # noqa: SLF001
        callbacks[-1](
            {
                "agent_id": "sub_j_3",
                "content": "**Updated parser module and ran tests.**",
                "steps": 5,
                "verdict": "complete",
                "tool_calls": [{"tool": "write_file", "args": {"path": "y.py"}, "ok": True}],
            }
        )

        actions = rt.initiative.list_actions(limit=20)
        kinds_statuses = [(a["kind"], a["status"]) for a in actions]
        assert ("goal_completed", "completed") not in kinds_statuses
        assert kinds_statuses.count(("goal_failed", "failed")) == 2
        assert ("goal_progress", "progressed") in kinds_statuses
    finally:
        rt.close()


def test_reconcile_board_results_revalidates_deliverables_after_restart(tmp_path: Path) -> None:
    """R1-03: Restart recovery must re-verify required deliverables on disk instead of trusting stale receipts."""
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    rt = ModularGatewayRuntime(workspace=ws, state_dir=tmp_path / "state")
    try:
        deliverable = ws / "reports" / "spec.md"
        deliverable.parent.mkdir(parents=True, exist_ok=True)
        deliverable.write_text("# Verified Spec\n", encoding="utf-8")

        item = rt.task_board.add_batch(
            [
                {
                    "title": "Write verified spec",
                    "brief": "Create reports/spec.md",
                    "for_bot": "systems_principal",
                    "completion": {"artifacts": ["reports/spec.md"]},
                }
            ]
        )[0]
        rt.task_board.move(item.item_id, "take", bot_id="systems_principal")
        enq = rt.assignments.enqueue(
            assignee="systems_principal",
            title=item.title,
            brief=item.brief,
            requester="task_board",
            origin="board",
            reply="none",
            board_item_id=item.item_id,
        )
        asg_id = enq["assignment"]["assignment_id"]
        initial_verif = rt._verify_workspace_completion(item.completion)  # noqa: SLF001
        assert initial_verif["status"] == "verified"
        rt.assignments.start_execution(asg_id, agent_id="sub_spec_1")
        rt.assignments.record_execution_end(
            asg_id,
            verdict="complete",
            content="Wrote spec.md",
            evidence={"ok_tool_calls": 2, "mutating_tool_calls": 1, "verification": initial_verif},
        )

        # Remove deliverable before restart reconciliation -> must fail, NOT mark done!
        deliverable.unlink()
        reconcile_board_results(rt)
        after = rt.task_board.get(item.item_id)
        assert after is not None
        assert after.state == "failed"
    finally:
        rt.close()


def test_shared_eligibility_and_prose_artifact_does_not_count_as_progress(tmp_path: Path) -> None:
    """R1-04: Watchdog shares autodream exclusions; prose ARTIFACT: alone never clears readonly_poll_only."""
    ev = extract_turn_evidence(
        {
            "content": "Checked directory.\nARTIFACT: reports/fake.md",
            "steps": 1,
            "tool_calls": [{"tool": "list_dir", "args": {}, "ok": True}],
        }
    )
    assert ev.mutating_tool_calls == 0
    assert ev.readonly_poll_only is True

    now = 1_800_000_000.0
    assert is_goal_eligible_for_background(
        {"goal_id": "g_auto", "status": "active", "checkpoint": {"source": "auto_promoted"}},
        now_ts=now,
    ) is False
    assert is_goal_eligible_for_background(
        {"goal_id": "g_rev", "status": "active", "checkpoint": {"review_only": True}},
        now_ts=now,
    ) is False
    assert is_goal_eligible_for_background(
        {"goal_id": "g_pace", "status": "active", "checkpoint": {"next_eligible_at": now + 60}},
        now_ts=now,
    ) is False

    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    try:
        rt.learning.upsert_goal(
            goal_id="g_review_only",
            domain="engineering",
            title="Review only goal",
            status="active",
            priority=1,
            checkpoint={"review_only": True, "last_auto_at": 0.0},
        )
        nudged = _reconcile_stalled_active_goals(rt, now=now + 7200.0)
        assert nudged is False
    finally:
        rt.close()


@pytest.mark.parametrize(
    "prose",
    [
        "You asked whether the work is actually finished. I’ll check the original request against what’s verified, not the last status recap.",
        "You’re asking why internal alerts are landing in this private chat. I’ll trace how worker settlements and check-backs get routed, then explain what’s actually happening.",
        'I\'ll look up what "grok bot" means on this machine and in the Jaeger workspace before planning how to start it.',
        "Slash commands not matching what you expected is a concrete product bug, so I’ll trace how `/agent` and the rest of the slash surface actually run in this repo before proposing a fix.",
    ],
)
def test_bare_intent_step1_guard_catches_all_live_bypass_patterns(prose: str) -> None:
    """R1-05: Every observed live bare-intent bypass triggers the step-1 action-forcing retry."""
    emitted: list[str] = []
    fake_loop = SimpleNamespace(_emit=lambda name, _data: emitted.append(name))
    ctx = SimpleNamespace(tool_history=[], metadata={})
    nudge = _maybe_retry_bare_intent_first_step(
        fake_loop, ctx, prose, step=1, total_steps=10, has_tools=True  # type: ignore[arg-type]
    )
    assert nudge is not None
    assert emitted == ["turn.bare_intent_retry"]


def test_bare_intent_step1_guard_does_not_fire_on_real_findings_or_chat() -> None:
    fake_loop = SimpleNamespace(_emit=lambda *_a, **_kw: None)
    for ok_reply in (
        "Confirmed the bug on line 42: `status` was never reloaded before upsert.",
        "Hello! How can I help you today?",
    ):
        ctx = SimpleNamespace(tool_history=[], metadata={})
        assert _maybe_retry_bare_intent_first_step(
            fake_loop, ctx, ok_reply, step=1, total_steps=10, has_tools=True  # type: ignore[arg-type]
        ) is None


def test_session_compress_rejects_bare_intent_stub_and_preserves_tail_over_1000_msgs(tmp_path: Path) -> None:
    """R1-06 & R2-06: Compaction rejects meta-narration stubs, preserves prior handoff, and keeps newest tail >1,000 msgs."""
    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    try:
        sid = rt.store.create_session(title="Long Compaction Test")["session_id"]
        rt.store.append_message(sid, "user", "First contract: keep header X-Jaeger-Test=1")
        rt.store.append_message(sid, "assistant", "Acknowledged X-Jaeger-Test=1")
        # Seed a real prior handoff and reset marker, then append >1,005 messages to prove newest tail is kept.
        rt.store.patch_session_metadata(
            sid,
            {"compaction_handoff": "## Goal & Constraints\n- Prior verified invariant ABC-999"},
        )
        reset_id = rt.store.append_message(sid, "assistant", "[Session context compressed]\nPrior")
        rt.store.patch_session_metadata(sid, {"context_reset_after_id": reset_id})
        for idx in range(1005):
            rt.store.append_message(sid, "user" if idx % 2 == 0 else "assistant", f"msg-{idx}")
        rt.store.append_message(sid, "user", "FINAL_TAIL_MARKER_Z99")

        stub_model = SimpleNamespace(
            complete=lambda *_a, **_kw: {
                "content": "I'll reconstruct the handoff from the prior summary and the compacted turns. Checking whether the truncated prior summary can be recovered."
            },
            profile=lambda: SimpleNamespace(context_window=32768),
        )
        out = session_compress(rt, sid, reason="auto_context_compaction", model=stub_model)
        assert out["compacted"] is True
        summary = out["summary"]
        assert "I'll reconstruct" not in summary
        assert "Prior verified invariant ABC-999" in summary
        assert "FINAL_TAIL_MARKER_Z99" in summary
    finally:
        rt.close()


def test_phone_transcript_filters_internal_settlement_plumbing() -> None:
    """R2-04: Mobile/Hermes transcript hides internal reactive settlement and handoff plumbing."""
    raw = [
        {"id": 1, "session_id": "sess_1", "role": "user", "content": "Real owner message", "metadata": {}},
        {
            "id": 2,
            "session_id": "sess_1",
            "role": "user",
            "content": "[Reactive Worker Settlement — background workers finished]\n- @vale: done",
            "metadata": {},
        },
        {
            "id": 3,
            "session_id": "sess_1",
            "role": "assistant",
            "content": "**@research_strategist handoff (complete · 9 steps)**\nDone.",
            "metadata": {},
        },
        {
            "id": 4,
            "session_id": "sess_1",
            "role": "assistant",
            "content": "**Check-back update (`@vale` · completed)**\n17 passed.",
            "metadata": {"source": "check_back_result"},
        },
        {"id": 5, "session_id": "sess_1", "role": "assistant", "content": "Clean owner reply", "metadata": {}},
    ]
    rows = transcript(raw)
    assert [r["content"] for r in rows] == ["Real owner message", "Clean owner reply"]


def test_task_board_dispatcher_stop_synchronizes_across_event_loops(tmp_path: Path) -> None:
    """R1-07: Calling TaskBoardDispatcher.stop() from another event loop cancels and awaits completion cleanly."""
    board = TaskBoard(tmp_path)
    disp = TaskBoardDispatcher(
        board=board,
        list_bots=lambda: [],
        is_bot_free=lambda _b: True,
        is_item_active=lambda _i: False,
        start_item=lambda *_a: False,
        poll_interval_s=30.0,
    )
    started = threading.Event()
    bg_loop_holder: list[asyncio.AbstractEventLoop] = []

    def _run_bg() -> None:
        async def _driver() -> None:
            task = disp.start()
            started.set()
            try:
                await task
            except asyncio.CancelledError:
                pass

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        bg_loop_holder.append(loop)
        try:
            loop.run_until_complete(_driver())
        finally:
            loop.close()

    t = threading.Thread(target=_run_bg, daemon=True)
    t.start()
    assert started.wait(5.0)
    time.sleep(0.05)

    asyncio.run(disp.stop())
    t.join(timeout=5.0)
    assert not t.is_alive()
    assert disp._task is None  # noqa: SLF001


@pytest.mark.asyncio
async def test_goal_status_slash_digest_and_checkpoint_preservation(tmp_path: Path) -> None:
    """R1-08: /goal status separates statuses, digest separates dispatches vs completions, upsert preserves checkpoint."""
    rt = ModularGatewayRuntime(workspace=tmp_path / "ws", state_dir=tmp_path / "state")
    try:
        rt.learning.upsert_goal(
            goal_id="g_active", domain="eng", title="Active Goal", status="active", priority=1, checkpoint={"k": "v1"}
        )
        rt.learning.upsert_goal(
            goal_id="g_paused", domain="eng", title="Paused Goal", status="paused", priority=2, checkpoint={"k": "v2"}
        )
        text, meta = _handle_goal_status(rt=rt)
        assert meta["active_count"] == 1
        assert meta["total_count"] == 2
        assert "Active Goal" in text.split("Other goals")[0]
        assert "Paused Goal" in text.split("Other goals")[1]

        rt.initiative.record_action(kind="goal_dispatched", status="acted", reason="r", summary="dispatched")
        rt.initiative.record_action(kind="goal_completed", status="completed", reason="r", summary="verified done")
        digest = build_decision_digest(rt)
        assert digest["completed_count_24h"] == 1
        assert digest["dispatched_count_24h"] == 1

        app = web.Application()
        register_memory_research_routes(app, store=rt.store, learning_store=rt.learning)
        upsert_handler = next(
            r.handler
            for r in app.router.routes()
            if r.method == "POST" and r.resource is not None and r.resource.canonical == "/v1/memory/goals"
        )
        req = make_mocked_request("POST", "/v1/memory/goals")
        req.json = lambda: asyncio.sleep(  # type: ignore[method-assign]
            0, result={"goal_id": "g_active", "title": "Active Goal Renamed", "status": "active"}
        )
        resp = await upsert_handler(req)
        assert resp.status == 201
        payload = json.loads(resp.text or "{}")
        assert payload["goal"]["checkpoint"] == {"k": "v1"}
    finally:
        rt.close()


def test_ollama_verified_unload_uses_generate_and_falls_back_to_chat() -> None:
    """R1-09: Ollama unload calls /api/generate keep_alive=0 first and retries /api/chat if still resident."""
    seen_urls: list[str] = []
    ps_calls = {"n": 0}

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def read(self):
            return b"{}"

    def _fake_urlopen(req, timeout=5.0):
        seen_urls.append(req.full_url)
        return _Resp()

    def _fake_resident(*, base_url=None):
        ps_calls["n"] += 1
        # Stay resident until the /api/chat fallback is actually attempted.
        if not any(u.endswith("/api/chat") for u in seen_urls):
            return [{"id": "ollama:qwen3:14b", "bare_id": "qwen3:14b"}]
        return []

    with patch.object(omlx, "_urlopen", side_effect=_fake_urlopen), patch.object(
        omlx, "list_resident_ollama_models", side_effect=_fake_resident
    ):
        unloaded = omlx.unload_resident_ollama_models_verified(
            base_url="http://127.0.0.1:11434", verify_timeout_s=0.4
        )
    assert unloaded == ["qwen3:14b"]
    assert any(u.endswith("/api/generate") for u in seen_urls)
    assert any(u.endswith("/api/chat") for u in seen_urls)
