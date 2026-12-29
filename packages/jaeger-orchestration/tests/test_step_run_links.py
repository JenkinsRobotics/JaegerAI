"""Tests for durable step-run storage links and legacy DB migration."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from jaeger_orchestration.live_work import LiveWorkSources, build_live_work_snapshot
from jaeger_orchestration.step_run_links import (
    get_step_for_run,
    link_run_to_step,
    list_active_run_links,
    list_runs_for_step,
    unlink_run_from_step,
)
from jaeger_orchestration.task_board import TaskBoard


def test_link_unlink_and_active_run_id_on_board_item(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    item = board.add_item(title="Build backend", for_bot="coder", goal_id="goal_1")

    link = link_run_to_step(
        board,
        run_id="sub_coder_01",
        plan_id="",
        step_id=item.item_id,
        agent="coder",
        session_id="sess_1",
        kind="subagent",
    )
    assert link["plan_id"] == "goal_1"
    assert link["step_id"] == item.item_id
    assert link["status"] == "running"

    updated = board.get(item.item_id)
    assert updated is not None
    assert updated.active_run_id == "sub_coder_01"

    active = list_active_run_links(board, plan_id="goal_1")
    assert "sub_coder_01" in active
    assert get_step_for_run(board, "sub_coder_01")["step_id"] == item.item_id
    assert len(list_runs_for_step(board, item.item_id, active_only=True)) == 1

    closed = unlink_run_from_step(board, "sub_coder_01", final_status="completed")
    assert closed is not None and closed["status"] == "completed"
    after = board.get(item.item_id)
    assert after is not None and after.active_run_id == ""
    assert list_active_run_links(board) == {}
    assert len(list_runs_for_step(board, item.item_id, active_only=False)) == 1


def test_legacy_db_migrates_without_losing_old_rows(tmp_path: Path) -> None:
    db_path = tmp_path / "task_board.sqlite3"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE board_items (
            item_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            brief TEXT NOT NULL DEFAULT '',
            state TEXT NOT NULL DEFAULT 'ready',
            needs_json TEXT NOT NULL DEFAULT '[]',
            for_bot TEXT NOT NULL DEFAULT '',
            holder TEXT NOT NULL DEFAULT '',
            holder_since REAL NOT NULL DEFAULT 0.0,
            attempts INTEGER NOT NULL DEFAULT 0,
            question TEXT NOT NULL DEFAULT '',
            later_at REAL,
            later_note TEXT NOT NULL DEFAULT '',
            later_count INTEGER NOT NULL DEFAULT 0,
            result TEXT NOT NULL DEFAULT '',
            priority INTEGER NOT NULL DEFAULT 2,
            labels_json TEXT NOT NULL DEFAULT '{}',
            goal_id TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL DEFAULT 'owner',
            created_at REAL NOT NULL,
            updated_at REAL NOT NULL
        );
        INSERT INTO board_items(item_id, title, goal_id, created_at, updated_at)
        VALUES ('legacy_1', 'Old task', 'plan_old', 1.0, 2.0);
        """
    )
    conn.commit()
    conn.close()

    board = TaskBoard(tmp_path)
    legacy = board.get("legacy_1")
    assert legacy is not None
    assert legacy.title == "Old task"
    assert legacy.active_run_id == ""

    link_run_to_step(board, run_id="run_legacy", plan_id="plan_old", step_id="legacy_1", agent="swe")
    assert board.get("legacy_1").active_run_id == "run_legacy"


def test_live_work_resolves_run_plan_and_step_from_storage_links(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    step = board.add_item(title="Verify API", for_bot="verifier", goal_id="goal_alpha")
    link_run_to_step(
        board,
        run_id="sub_worker_99",
        plan_id="goal_alpha",
        step_id=step.item_id,
        agent="worker-renamed",
        kind="subagent",
    )

    snap = build_live_work_snapshot(
        LiveWorkSources(
            module_statuses=lambda: None,
            active_runs=lambda: [],
            subagents=lambda: [{
                "agent_id": "sub_worker_99",
                "role": "worker-renamed",
                "status": "running",
                "task": "Running verification",
            }],
            open_tools=lambda _sid: [],
            plans=lambda _pid: [],
            receipts=lambda _limit: [],
            latest_seq=lambda: 3,
            run_links=lambda: list_active_run_links(board),
        )
    )
    assert len(snap.runs) == 1
    assert snap.runs[0].plan_id == "goal_alpha"
    assert snap.runs[0].step_id == step.item_id
