"""Regression tests for autonomous reactive continuation after worker settlement."""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub
from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
from jaeger_gateway.runtime_modules.reactive_wake_coordinator import (
    MAX_REACTIVE_WAKE_DEPTH,
    ReactiveWakeCoordinator,
)
from jaeger_orchestration import TaskBoard


def _wait_for(predicate, *, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_reactive_wake_delivers_full_depth_cap_without_owner_prompt(
    tmp_path: Path,
) -> None:
    """All MAX_REACTIVE_WAKE_DEPTH autonomous continuations must fire before the cap suppresses."""
    store = GatewayStore(tmp_path / "gateway.db")
    hub = SessionEventHub()
    sid = store.main_chat_session()["session_id"]
    board = TaskBoard(tmp_path)

    runs: list[dict] = []
    runs_lock = threading.Lock()
    rt = NS(
        store=store,
        hub=hub,
        task_board=board,
        governor=NS(snapshot=lambda: {"estop_active": False}),
    )
    rt.reactive_wake = ReactiveWakeCoordinator(rt, debounce_s=0.05)

    def execute(
        session_id: str,
        prompt: str,
        _gen: int,
        _hub: SessionEventHub,
        _images: list[str] | None = None,
    ) -> Mapping[str, Any]:
        ctx = dict(ACTIVE_RUN_CONTEXT.get() or {})
        rt.reactive_wake.note_turn_started(
            session_id, is_reactive=bool(ctx.get("reactive_wake"))
        )
        with runs_lock:
            runs.append(
                {
                    "session_id": session_id,
                    "prompt": prompt,
                    "reactive_wake": bool(ctx.get("reactive_wake")),
                    "owner_authenticated": bool(ctx.get("owner_authenticated")),
                    "owner_local": bool(ctx.get("owner_local")),
                }
            )
        return {"ok": True, "content": f"continued #{len(runs)}"}

    rt.coordinator = RunCoordinator(store=store, hub=hub, executor=execute)
    try:
        # Wakes 1..(MAX_REACTIVE_WAKE_DEPTH - 1) via on_assignment_wake, final wake via on_board_group_settled — zero owner prompts.
        for idx in range(1, MAX_REACTIVE_WAKE_DEPTH):
            assert rt.reactive_wake.on_assignment_wake(
                session_id=sid,
                summary_lines=[
                    f"- **@systems_principal (completed, 2 verified tool calls)** on *step {idx}*: ok"
                ],
                dedup_key=f"asg-{idx}",
            )
            assert _wait_for(lambda n=idx: len(runs) == n), (
                f"Wake {idx} did not run (runs={len(runs)})"
            )

        # Final autonomous continuation (depth == MAX_REACTIVE_WAKE_DEPTH - 1) via settled TaskBoard group.
        created = board.add_batch(
            [{"goal_id": "goal-auto-3", "title": "Final check", "brief": "verify"}],
            created_by="chief",
        )
        item = created[0]
        board.move(item.item_id, "done", actor_kind="owner", text="verified pass")

        assert rt.reactive_wake.on_board_group_settled(
            goal_id="goal-auto-3",
            item_id=item.item_id,
            title=item.title,
            state="done",
            summary="verified pass",
        )
        assert _wait_for(lambda: len(runs) == MAX_REACTIVE_WAKE_DEPTH), (
            f"3rd reactive wake (depth {MAX_REACTIVE_WAKE_DEPTH - 1}->{MAX_REACTIVE_WAKE_DEPTH}) was missed! "
            f"runs={len(runs)}, depth={rt.reactive_wake.current_depth(sid)}"
        )
        assert "goal-auto-3" in runs[-1]["prompt"]

        # Approval/authority limits preserved on every autonomous continuation.
        for run in runs:
            assert run["session_id"] == sid
            assert run["reactive_wake"] is True
            assert run["owner_authenticated"] is False
            assert run["owner_local"] is False

        # Next autonomous wake with still no owner prompt MUST be suppressed by depth cap.
        assert not rt.reactive_wake.on_assignment_wake(
            session_id=sid,
            summary_lines=[
                "- **@systems_principal (completed, 1 verified tool calls)** on *capped step*: capped"
            ],
            dedup_key="asg-capped",
        )
        time.sleep(0.15)
        assert len(runs) == MAX_REACTIVE_WAKE_DEPTH
        assert rt.reactive_wake.current_depth(sid) == MAX_REACTIVE_WAKE_DEPTH

        # Real owner turn resets depth so future settlements can resume.
        rt.reactive_wake.note_turn_started(sid, is_reactive=False)
        assert rt.reactive_wake.current_depth(sid) == 0
        assert rt.reactive_wake.on_assignment_wake(
            session_id=sid,
            summary_lines=[
                "- **@systems_principal (completed, 1 verified tool calls)** on *resumed step*: resumed"
            ],
            dedup_key="asg-resumed",
        )
        assert _wait_for(lambda: len(runs) == MAX_REACTIVE_WAKE_DEPTH + 1)
    finally:
        rt.reactive_wake.close()
        rt.coordinator.close()


def test_reactive_wake_estop_and_submit_error_preserve_gates_and_depth(
    tmp_path: Path,
) -> None:
    """E-Stop blocks wake without leaking depth; transient submit error rolls back depth."""
    store = GatewayStore(tmp_path / "gateway.db")
    hub = SessionEventHub()
    sid = store.main_chat_session()["session_id"]
    estop = {"estop_active": False}
    runs: list[str] = []

    rt = NS(
        store=store,
        hub=hub,
        governor=NS(snapshot=lambda: dict(estop)),
    )
    rt.reactive_wake = ReactiveWakeCoordinator(rt, debounce_s=0.05)
    rt.coordinator = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda _sid, prompt, _g, _h, _imgs=None: (
            runs.append(prompt),
            {"ok": True, "content": "ok"},
        )[1],
    )
    try:
        # Queue wake while E-Stop is clear, then latch E-Stop before timer fires.
        assert rt.reactive_wake.on_assignment_wake(
            session_id=sid,
            summary_lines=[
                "- **@systems_principal (completed, 1 verified tool calls)** on *estop*: halt"
            ],
            dedup_key="asg-estop",
        )
        estop["estop_active"] = True
        time.sleep(0.15)
        assert runs == []
        assert rt.reactive_wake.current_depth(sid) == 0

        # Clear E-Stop; transient submit failure must roll back depth.
        estop["estop_active"] = False
        real_submit = rt.coordinator.submit
        fail_once = {"fail": True}

        def flaky_submit(*args, **kwargs):
            if fail_once["fail"]:
                fail_once["fail"] = False
                raise RuntimeError("Gateway is draining")
            return real_submit(*args, **kwargs)

        rt.coordinator.submit = flaky_submit
        assert rt.reactive_wake.on_assignment_wake(
            session_id=sid,
            summary_lines=[
                "- **@systems_principal (completed, 1 verified tool calls)** on *drain*: retry"
            ],
            dedup_key="asg-drain",
        )
        time.sleep(0.15)
        assert runs == []
        assert rt.reactive_wake.current_depth(sid) == 0

        # Next wake succeeds cleanly.
        assert rt.reactive_wake.on_assignment_wake(
            session_id=sid,
            summary_lines=[
                "- **@systems_principal (completed, 1 verified tool calls)** on *recover*: ok"
            ],
            dedup_key="asg-recover",
        )
        assert _wait_for(lambda: len(runs) == 1)
        assert rt.reactive_wake.current_depth(sid) == 1
    finally:
        rt.reactive_wake.close()
        rt.coordinator.close()


def test_failed_batch_retry_and_stale_timer(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    sid = store.main_chat_session()["session_id"]
    attempts = []

    def submit(session, prompt, **kwargs):
        attempts.append(prompt)
        assert kwargs["system_wake"] and not kwargs["owner_authenticated"]
        if len(attempts) == 1:
            raise RuntimeError("queue unavailable")

    rt = NS(
        store=store,
        governor=NS(snapshot=dict),
        coordinator=NS(active_generation=lambda _: 0, submit=submit),
    )
    wake = ReactiveWakeCoordinator(rt, debounce_s=60)

    def enqueue(key):
        return wake._enqueue_note(sid, dedup_key=key, note=key, barrier_fn=lambda: True)

    try:
        assert enqueue("first-job")
        old = wake._timers[sid]
        assert enqueue("second-job")
        current = wake._timers[sid]
        current.cancel()
        old.function(*old.args)
        assert wake._timers[sid] is current and not attempts
        current.function(*current.args)
        assert len(attempts) == 1 and wake.current_depth(sid) == 0
        assert enqueue("first-job")
        assert enqueue("second-job")
        retry = wake._timers[sid]
        retry.cancel()
        retry.function(*retry.args)
        assert len(attempts) == 2 and attempts[0] == attempts[1]
        assert not enqueue("first-job") and not enqueue("second-job")
    finally:
        wake.close()


def test_worker_summary_cannot_self_certify():
    from jaeger_gateway.runtime_modules.assignment_reporting import _settlement_lines

    line, = _settlement_lines([{"payload": {"status": "completed", "result": "tests passed",
                             "evidence": {"ok_tool_calls": 20, "evidence_verified": True}}}])
    assert "outcome unverified" in line
    assert "verified tool calls" not in line
