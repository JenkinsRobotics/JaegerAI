"""Regression tests for safe automatic post-restart chat & assignment resumption."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace as NS
from typing import Any

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub
from jaeger_gateway.runtime_modules.restart_resume_service import (
    schedule_post_restart_resumes,
)


def _wait_for(pred, *, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_safe_interrupted_running_and_queued_turns_auto_resume_on_boot(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    sid_a = store.create_session(title="Ares")["session_id"]
    sid_b = store.create_session(title="Alpha")["session_id"]

    # Session A: running turn whose started tool already completed (no pending_tools / outcome_unknown).
    store.admit_request(sid_a, "Finish building the session resume fix", request_id="in_run_a")
    store.settle_request(
        "in_run_a",
        "running",
        {"tool_receipts": [{"call_id": "c1", "tool": "read_file", "status": "completed"}]},
    )

    # Session B: queued turn that never even started before restart.
    store.admit_request(sid_b, "Audit the test suite and report results", request_id="in_queued_b")

    hub = SessionEventHub()
    seen: list[tuple[str, str]] = []
    lock = threading.Lock()

    def execute(session_id: str, prompt: str, _gen: int, _hub: Any, _images: Any = None) -> dict[str, Any]:
        with lock:
            seen.append((session_id, prompt))
        return {"ok": True, "verdict": "complete", "content": f"resumed {session_id}"}

    coord = RunCoordinator(store=store, hub=hub, executor=execute)
    published_global: list[tuple[str, dict[str, Any]]] = []
    rt = NS(
        store=store,
        hub=hub,
        coordinator=coord,
        governor=NS(snapshot=lambda: {"estop_active": False}),
        global_bus=NS(publish=lambda ev, payload: published_global.append((ev, dict(payload)))),
        _closed=False,
    )
    try:
        report = schedule_post_restart_resumes(rt, delay_s=0.0)
        assert set(report["scheduled_chat_resumes"]) == {"in_run_a", "in_queued_b"}
        assert _wait_for(lambda: len(seen) == 2)

        by_sid = dict(seen)
        assert "Automatic Resume After Gateway Restart" in by_sid[sid_a]
        assert "Finish building the session resume fix" in by_sid[sid_a]
        assert "read_file" in by_sid[sid_a]
        # Queued turn resumes cleanly with its original user prompt.
        assert by_sid[sid_b] == "Audit the test suite and report results"
        assert any(ev == "session.restart_resumed" for ev, _ in published_global)
    finally:
        coord.close()


def test_unknown_tool_outcome_and_safety_guards_never_auto_resume(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    sid_unknown = store.create_session(title="Mid-write crash")["session_id"]
    sid_retry_loop = store.create_session(title="Already resumed once")["session_id"]
    sid_guest = store.create_session(session_id="sess_guest_123", title="Guest")["session_id"]
    sid_slash = store.create_session(title="Slash")["session_id"]
    sid_stale = store.create_session(title="Stale")["session_id"]

    # 1. Pending unconfirmed write -> outcome_unknown -> MUST NOT auto-resume.
    store.admit_request(sid_unknown, "Write config", request_id="in_mid_write")
    store.settle_request(
        "in_mid_write",
        "running",
        {"pending_tools": {"w1": {"tool": "write_file", "call_id": "w1"}}},
    )

    # 2. Already a restart-resume turn -> MUST NOT crash-loop across restarts.
    store.admit_request(sid_retry_loop, "Resume loop", request_id="resume_restart:prev_1")
    store.settle_request("resume_restart:prev_1", "running", {"tool_receipts": []})

    # 3. Guest session -> MUST NOT auto-resume.
    store.admit_request(sid_guest, "Guest prompt", request_id="in_guest_1")
    store.settle_request("in_guest_1", "running", {"tool_receipts": []})

    # 4. Slash command -> MUST NOT auto-resume.
    store.admit_request(sid_slash, "/fresh", request_id="in_slash_1")
    store.settle_request("in_slash_1", "running", {"tool_receipts": []})

    # 5. Stale request (> 1 hour old) -> MUST NOT auto-resume.
    store.admit_request(sid_stale, "Ancient task", request_id="in_stale_1")
    store.settle_request("in_stale_1", "running", {"tool_receipts": []})
    with store._connect() as conn:
        conn.execute("UPDATE requests SET updated_at = ? WHERE request_id = ?", (time.time() - 7200, "in_stale_1"))
        conn.commit()

    hub = SessionEventHub()
    executed: list[str] = []
    coord = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda sid, *_a: executed.append(sid) or {"ok": True, "content": "x"},
    )
    rt = NS(
        store=store,
        hub=hub,
        coordinator=coord,
        governor=NS(snapshot=lambda: {"estop_active": False}),
        global_bus=NS(publish=lambda *_a, **_kw: None),
        _closed=False,
    )
    try:
        report = schedule_post_restart_resumes(rt, delay_s=0.0)
        assert report["scheduled_chat_resumes"] == []
        assert len(report["skipped"]) == 5
        time.sleep(0.1)
        assert executed == []
    finally:
        coord.close()


def test_estop_blocks_post_restart_auto_resume_and_kicks_resumed_assignments_when_clear(tmp_path: Path) -> None:
    store = GatewayStore(tmp_path / "gateway.db")
    sid = store.create_session(title="Owner")["session_id"]
    store.admit_request(sid, "Continue deploying", request_id="in_estop_check")
    store.settle_request("in_estop_check", "running", {"tool_receipts": []})

    hub = SessionEventHub()
    executed: list[str] = []
    coord = RunCoordinator(
        store=store,
        hub=hub,
        executor=lambda s, *_a: executed.append(s) or {"ok": True, "content": "ok"},
    )
    poked: list[str] = []
    rt = NS(
        store=store,
        hub=hub,
        coordinator=coord,
        governor=NS(snapshot=lambda: {"estop_active": True}),
        global_bus=NS(publish=lambda *_a, **_kw: None),
        board_dispatcher=NS(poke=lambda: poked.append("board")),
        _last_boot_auto_resume={"resumed": ["as_boot_1"]},
        _closed=False,
    )
    try:
        blocked = schedule_post_restart_resumes(rt, delay_s=0.0)
        assert blocked["blocked_by"] == "estop_active"
        assert blocked["scheduled_chat_resumes"] == []
        assert not poked

        # Once E-Stop is clear, board/assignment resumes get kicked and chat resumes execute.
        rt.governor = NS(snapshot=lambda: {"estop_active": False})
        resumed = schedule_post_restart_resumes(rt, delay_s=0.0)
        assert resumed["scheduled_chat_resumes"] == ["in_estop_check"]
        assert _wait_for(lambda: executed == [sid] and "board" in poked)
    finally:
        coord.close()
