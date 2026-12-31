"""Tests for durable task record: findings, waiting_on external queue, and auto-close on delivery."""

from __future__ import annotations

from pathlib import Path

import pytest

from jaeger_orchestration.task_board import BoardError, TaskBoard


def test_task_record_findings_waiting_on_and_auto_close(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    item = board.add_item(title="Vendor license audit", brief="Confirm Apache-2.0", for_bot="jaeger")
    assert item.findings == []
    assert item.waiting_on == ""
    assert item.ledger_status == "queued"

    updated = board.record_finding(item.item_id, "NOTICE file lists Jenkins Robotics and Jonathan Jenkins.")
    assert len(updated.findings) == 1

    waiting = board.set_waiting_on(item.item_id, "External vendor legal team")
    assert waiting.waiting_on == "External vendor legal team"
    assert waiting.state == "waiting"
    assert waiting.ledger_status == "queued"

    # Reload from SQLite to confirm durability
    reloaded = TaskBoard(tmp_path).get(item.item_id)
    assert reloaded is not None
    assert reloaded.findings == ["NOTICE file lists Jenkins Robotics and Jonathan Jenkins."]
    assert reloaded.waiting_on == "External vendor legal team"

    # Auto-close requires concrete evidence
    with pytest.raises(BoardError):
        board.auto_close_on_delivery(item.item_id, result="Delivered", evidence={})

    closed = board.auto_close_on_delivery(
        item.item_id,
        result="License confirmed and archived.",
        evidence={"ok_tool_calls": 1, "evidence_verified": True},
    )
    assert closed.state == "done"
    assert closed.waiting_on == ""
    assert closed.ledger_status == "done"
