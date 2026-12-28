import json
import os
import sqlite3
import time

from jaeger_orchestration.assignment_runtime import AssignmentRuntime, build_deliverable_reconciler
from jaeger_orchestration.subagent_resume import SubagentResumeController
from jaeger_orchestration.task_board import TaskBoard


def _board_item(state_dir, completion):
    board = TaskBoard(state_dir)
    conn = sqlite3.connect(state_dir / "task_board.sqlite3")
    try:
        cols = [r[1] for r in conn.execute("pragma table_info(board_items)")]
    finally:
        conn.close()
    item = board.add_item(title="Deliverable task", brief="write the file") if hasattr(board, "create") else None
    return board, cols


def _set_completion(state_dir, item_id, completion):
    conn = sqlite3.connect(state_dir / "task_board.sqlite3")
    try:
        conn.execute("UPDATE board_items SET completion_json = ? WHERE item_id = ?", (json.dumps(completion), item_id))
        conn.commit()
    finally:
        conn.close()


def _link(rt, aid, item_id):
    conn = sqlite3.connect(rt._db)
    try:
        conn.execute("UPDATE assignments SET board_item_id = ? WHERE assignment_id = ?", (item_id, aid))
        conn.commit()
    finally:
        conn.close()


def _running_outward(rt, board_item_id=""):
    rec = rt.enqueue(title="Shell task", brief="write file", requester="chief", assignee="systems_principal",
                     board_item_id=board_item_id)
    aid = rec["assignment"]["assignment_id"]
    rt.start_execution(aid, agent_id="agent-1")
    assert rt.record_outward_action(aid, "attempt:shell", agent_id="agent-1")
    return aid


def _item_id(board):
    conn = sqlite3.connect(board._db)
    try:
        return conn.execute("SELECT item_id FROM board_items ORDER BY created_at DESC LIMIT 1").fetchone()[0]
    finally:
        conn.close()


def test_boot_resume_verifies_board_deliverables_on_disk(tmp_path):
    state = tmp_path / "state"
    ws = tmp_path / "ws"
    (ws / "out").mkdir(parents=True)
    board = TaskBoard(state)
    board.add_item(title="Deliverable task", brief="write the file")
    item_id = _item_id(board)
    _set_completion(state, item_id, {"artifacts": ["out/result.md"]})
    rt = AssignmentRuntime(state)
    aid = _running_outward(rt, item_id)
    (ws / "out" / "result.md").write_text("done\n")

    report = SubagentResumeController(rt).run_post_restart_auto_resume(workspace=ws)
    assert aid in report["reconciled"]["reconciled"]
    rec = rt.get(aid)
    assert rec.status == "completed" and rec.outcome == "reconciled_verified"
    assert "out/result.md" in rec.result


def test_boot_resume_keeps_interrupted_when_deliverable_missing_or_stale(tmp_path):
    state = tmp_path / "state"
    ws = tmp_path / "ws"
    ws.mkdir()
    board = TaskBoard(state)
    board.add_item(title="Deliverable task", brief="write the file")
    item_id = _item_id(board)
    _set_completion(state, item_id, {"artifacts": ["missing.md"]})
    rt = AssignmentRuntime(state)
    aid = _running_outward(rt, item_id)
    out = rt.reconcile_on_boot(workspace=ws)
    assert aid in out["interrupted"] and aid not in out["reconciled"]
    rec = rt.get(aid)
    assert rec.status == "failed" and rec.outcome == "interrupted"
    assert "expected deliverable missing: missing.md" in rec.outcome_detail

    # A deliverable left over from before the assignment started is not proof of this run.
    stale = ws / "stale.md"
    stale.write_text("old\n")
    old = time.time() - 3600
    os.utime(stale, (old, old))
    board.add_item(title="Second", brief="write")
    item2 = _item_id(board)
    _set_completion(state, item2, {"artifacts": ["stale.md"]})
    aid2 = _running_outward(rt, item2)
    out = rt.reconcile_on_boot(workspace=ws)
    assert aid2 in out["interrupted"]
    assert "not modified during this assignment" in rt.get(aid2).outcome_detail


def test_boot_resume_without_board_link_stays_interrupted(tmp_path):
    rt = AssignmentRuntime(tmp_path)
    aid = _running_outward(rt)
    out = rt.reconcile_on_boot(workspace=tmp_path)
    assert aid in out["interrupted"]
    assert "no declared deliverables" in rt.get(aid).outcome_detail


def test_reconciler_enforces_json_checks(tmp_path):
    state = tmp_path / "state"
    ws = tmp_path / "ws"
    ws.mkdir()
    board = TaskBoard(state)
    board.add_item(title="JSON", brief="write")
    item_id = _item_id(board)
    _set_completion(state, item_id, {"artifacts": ["r.json"], "checks": [{"path": "r.json", "pointer": "/ok", "equals": True}]})
    rt = AssignmentRuntime(state)
    aid = _running_outward(rt, item_id)
    (ws / "r.json").write_text(json.dumps({"ok": False}))
    probe = build_deliverable_reconciler(state, ws)(rt.get(aid))
    assert probe["status"] == "unverified" and "check failed" in probe["detail"]
    (ws / "r.json").write_text(json.dumps({"ok": True}))
    probe = build_deliverable_reconciler(state, ws)(rt.get(aid))
    assert probe["status"] == "completed"
