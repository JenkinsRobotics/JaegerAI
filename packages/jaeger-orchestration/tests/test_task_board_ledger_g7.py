from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from jaeger_orchestration.task_board import (
    BOARD_STATE_TO_LEDGER_STATUS,
    LEDGER_STATUSES,
    BoardError,
    TaskBoard,
    ledger_status_to_states,
    normalize_ledger_status,
)


def test_ledger_status_mapping_and_aliases(tmp_path: Path) -> None:
    assert LEDGER_STATUSES == ("queued", "in_progress", "for_review", "done", "canceled")
    assert normalize_ledger_status("in-progress") == "in_progress"
    assert normalize_ledger_status("for-review") == "for_review"
    assert normalize_ledger_status("cancelled") == "canceled"
    assert set(ledger_status_to_states("queued")) == {"waiting", "ready"}
    assert set(ledger_status_to_states("in_progress")) == {"working", "needs_person"}
    assert set(ledger_status_to_states("for_review")) == {"for_review"}
    assert set(ledger_status_to_states("done")) == {"done"}
    assert set(ledger_status_to_states("canceled")) == {"failed", "cancelled"}
    assert BOARD_STATE_TO_LEDGER_STATUS["for_review"] == "for_review"

    with pytest.raises(BoardError) as exc_info:
        normalize_ledger_status("unknown_status")
    assert exc_info.value.status == 400


def test_submit_review_request_changes_and_done_unlocks_dependents(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    first, second = board.add_batch(
        [
            {"key": "a", "title": "Implement feature"},
            {"key": "b", "title": "Follow-up deploy", "needs": ["a"]},
        ]
    )
    assert first.ledger_status == "queued"
    assert second.state == "waiting"
    assert second.ledger_status == "queued"

    working = board.move(first.item_id, "take", actor_kind="dispatcher", bot_id="coder")
    assert working.ledger_status == "in_progress"

    in_review = board.move(
        first.item_id,
        "submit_review",
        actor_kind="bot",
        actor_id="coder",
        text="Ready for owner review",
    )
    assert in_review.state == "for_review"
    assert in_review.ledger_status == "for_review"
    assert in_review.human_status() == "For review"
    assert in_review.to_dict()["ledger_status"] == "for_review"
    assert in_review.result == "Ready for owner review"

    assert board.get(second.item_id).state == "waiting"

    rework = board.move(
        first.item_id,
        "request_changes",
        actor_kind="owner",
        text="Add edge-case test",
    )
    assert rework.state == "ready"
    assert rework.ledger_status == "queued"
    assert "[Review feedback]: Add edge-case test" in rework.brief

    board.move(first.item_id, "take", actor_kind="dispatcher", bot_id="coder")
    board.move(first.item_id, "submit_review", actor_kind="bot", actor_id="coder", text="Tests added")
    done = board.move(first.item_id, "done", actor_kind="owner", text="Approved")
    assert done.state == "done"
    assert done.ledger_status == "done"
    assert board.get(second.item_id).state == "ready"


def test_task_key_uniqueness_lookup_and_reuse_after_close(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    item = board.add_item(
        title="Sync billing ledger",
        task_key="invoice:2026-12",
        message_links=[
            {"session_id": "sess_1", "message_id": "msg_10", "channel": "web", "label": "Owner ask"},
            {"session_id": "sess_1", "message_id": "msg_10", "channel": "web"},
        ],
    )
    assert item.task_key == "invoice:2026-12"
    assert len(item.message_links) == 1
    assert item.message_links[0]["session_id"] == "sess_1"
    assert item.message_links[0]["message_id"] == "msg_10"

    found = board.get_by_key("invoice:2026-12")
    assert found is not None and found.item_id == item.item_id

    with pytest.raises(BoardError) as exc_info:
        board.add_item(title="Duplicate", task_key="invoice:2026-12")
    assert exc_info.value.code == "board_duplicate_key"
    assert exc_info.value.status == 409

    linked = board.link_message(
        item.item_id,
        {"channel": "slack", "url": "https://slack.example/archives/C1/p123", "label": "Thread"},
    )
    assert len(linked.message_links) == 2

    with pytest.raises(BoardError) as bad_link:
        board.link_message(item.item_id, {"label": "missing target"})
    assert bad_link.value.status == 400

    board.move(item.item_id, "cancel", actor_kind="owner")
    assert board.get(item.item_id).ledger_status == "canceled"
    reopened_new = board.add_item(title="Retry billing ledger", task_key="invoice:2026-12")
    assert reopened_new.item_id != item.item_id
    assert board.get_by_key("invoice:2026-12").item_id == reopened_new.item_id


def test_list_items_filters_by_ledger_status_and_task_key(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    i1 = board.add_item(title="Queued task", task_key="k1")
    i2 = board.add_item(title="Review task", task_key="k2")
    i3 = board.add_item(title="Canceled task", task_key="k3")

    board.move(i2.item_id, "submit_review", actor_kind="owner", text="Checking")
    board.move(i3.item_id, "cancel", actor_kind="owner")

    assert [x.item_id for x in board.list_items(ledger_status="queued")] == [i1.item_id]
    assert [x.item_id for x in board.list_items(ledger_status="for-review")] == [i2.item_id]
    assert [x.item_id for x in board.list_items(ledger_status="canceled")] == [i3.item_id]
    assert [x.item_id for x in board.list_items(task_key="k2")] == [i2.item_id]


def test_legacy_sqlite_migration_adds_task_key_and_message_links(tmp_path: Path) -> None:
    db_path = tmp_path / "task_board.sqlite3"
    conn = sqlite3.connect(str(db_path))
    conn.execute(
        """CREATE TABLE board_items (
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
        )"""
    )
    conn.execute(
        "INSERT INTO board_items(item_id, title, created_at, updated_at) VALUES ('tb_legacy', 'Legacy', 1.0, 1.0)"
    )
    conn.commit()
    conn.close()

    board = TaskBoard(tmp_path)
    legacy = board.get("tb_legacy")
    assert legacy is not None
    assert legacy.task_key == ""
    assert legacy.message_links == []
    assert legacy.ledger_status == "queued"
