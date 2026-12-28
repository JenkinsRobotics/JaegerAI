"""F-022 follow-up: background-initiated coordinate_bots dispatches do not get owner priority."""

from __future__ import annotations

import time
from pathlib import Path

from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
from jaeger_gateway.runtime_modules.assignment_coordinator import coordinate_bots_initiated_by
from jaeger_orchestration.assignment_runtime import AssignmentRuntime


def _with_ctx(ctx, fn):
    token = ACTIVE_RUN_CONTEXT.set(ctx)
    try:
        return fn()
    finally:
        ACTIVE_RUN_CONTEXT.reset(token)


def test_initiated_by_classification():
    assert coordinate_bots_initiated_by("chief") == ""  # no active turn context
    assert _with_ctx({"session_id": "sess_jaeger_chat", "reactive_wake": False}, lambda: coordinate_bots_initiated_by("chief")) == ""
    assert _with_ctx({"session_id": "sess_jaeger_chat", "reactive_wake": True}, lambda: coordinate_bots_initiated_by("chief")) == "background"
    assert _with_ctx({"session_id": "sess_job_daily", "reactive_wake": False}, lambda: coordinate_bots_initiated_by("chief")) == "background"
    # Owner direct DM stays owner-initiated even inside a wake
    assert _with_ctx({"session_id": "sess_bot_coder", "reactive_wake": True}, lambda: coordinate_bots_initiated_by("sess_bot_coder")) == ""


def test_background_person_origin_assignments_do_not_jump_owner_queue(tmp_path: Path):
    ar = AssignmentRuntime(tmp_path)
    bg_coord = ar.enqueue(assignee="ops", title="Wake-initiated coordination", brief="bg", requester="chief",
                          origin="person", initiated_by="background")["assignment"]
    time.sleep(0.01)
    check_back = ar.enqueue(assignee="ops", title="Check-back", brief="cb", requester="chief", origin="check_back")["assignment"]
    time.sleep(0.01)
    owner = ar.enqueue(assignee="coder", title="Owner ask", brief="owner", requester="sess_bot_coder", origin="person")["assignment"]

    assert bg_coord["initiated_by"] == "background"
    assert owner["initiated_by"] == ""
    ready = ar.list_assignments(status=("queued", "resume"), limit=16, ready_only=True)
    ids = [r.assignment_id for r in ready]
    assert ids[0] == owner["assignment_id"]
    assert ids[1:] == [bg_coord["assignment_id"], check_back["assignment_id"]]  # FIFO among non-owner, nothing dropped
    assert ar.get(bg_coord["assignment_id"]).initiated_by == "background"


def test_initiated_by_column_migrates_existing_database(tmp_path: Path):
    import sqlite3

    ar = AssignmentRuntime(tmp_path)
    rec = ar.enqueue(assignee="coder", title="t", brief="b", requester="chief", origin="person")["assignment"]
    db = next(tmp_path.glob("*.sqlite*"), None)
    assert db is not None
    with sqlite3.connect(db) as conn:
        conn.execute("ALTER TABLE assignments DROP COLUMN initiated_by")
    reopened = AssignmentRuntime(tmp_path)
    assert reopened.get(rec["assignment_id"]).initiated_by == ""
