"""Actions: exactly one board item per actionable item, with a source link; drafts, never sends."""

from __future__ import annotations

import time

from jaeger_memory.intake.actions import ActionSink
from jaeger_memory.intake.store import TRIAGE_ACTION
from jaeger_orchestration.task_board import TaskBoard


def _actionable(store, *, source_id: str = "m1", link: str = "message://<1@example.test>", source: str = "mail"):
    store.commit_items(
        cursor={"after": source_id},
        items=[{"source": source, "source_id": source_id, "text": "please confirm", "title": "Confirm", "ts": time.time(), "link": link}],
        source=source,
    )
    item = store.item_by_source_id(source, source_id)
    store.mark_triage(
        item["item_id"], TRIAGE_ACTION, model="qwen3.5:9b",
        payload={"action": {"kind": "reply", "summary": "Confirm the parts"}},
    )
    return store.item(item["item_id"])


def test_action_creates_exactly_one_board_item_with_source_link(store, board) -> None:
    item = _actionable(store)
    sink = ActionSink(store, board)
    first = sink.apply(item, item["triage"])
    assert first.created is True
    rows = board.list_items()
    assert len(rows) == 1
    task = rows[0]
    assert task.labels["origin"] == "intake"
    assert task.labels["source"] == "mail"
    assert task.labels["item"] == item["item_id"]
    assert item["link"] in task.brief, "the board item must link back to the source"
    assert task.created_by == "intake"

    # Second poll / retry: no second task.
    assert sink.apply(item, item["triage"]).created is False
    assert len(board.list_items()) == 1
    assert store.action_for_item(item["item_id"])["board_item_id"] == first.board_item_id


def test_action_ledger_self_heals_when_the_board_was_reset(store, board, state_dir) -> None:
    item = _actionable(store)
    first = ActionSink(store, board).apply(item, item["triage"])
    # The owner resets the board (its DB is wiped): the ledger row survives, the task is gone.
    (state_dir / "task_board.sqlite3").unlink()
    reset_board = TaskBoard(state_dir)
    assert reset_board.get(first.board_item_id) is None
    sink = ActionSink(store, reset_board)
    repaired = sink.apply(item, item["triage"])
    assert repaired.created is True
    assert len(reset_board.list_items()) == 1, "a reset board gets exactly one replacement, not a duplicate"
    assert store.action_for_item(item["item_id"])["board_item_id"] == repaired.board_item_id, "the ledger follows the replacement"
    assert sink.apply(item, item["triage"]).created is False, "and the replacement is not duplicated on the next poll"


def test_owner_cancelled_task_is_not_resurrected(store, board) -> None:
    item = _actionable(store)
    sink = ActionSink(store, board)
    first = sink.apply(item, item["triage"])
    board.move(first.board_item_id, "cancel", actor_kind="owner")
    assert board.get(first.board_item_id).state == "cancelled"
    # A later re-read of the same item must not bring back a task the owner cancelled.
    assert sink.apply(item, item["triage"]).created is False
    assert len(board.list_items()) == 1


def test_non_actionable_item_creates_no_task(store, board) -> None:
    store.commit_items(
        cursor={"after": "k1"},
        items=[{"source": "mail", "source_id": "k1", "text": "fact", "title": "t", "ts": time.time()}],
    )
    item = store.item_by_source_id("mail", "k1")
    store.mark_triage(item["item_id"], "knowledge", payload={"knowledge": []})
    assert ActionSink(store, board).apply(item, item["triage"]) is None
    assert board.list_items() == []


def test_reply_becomes_a_draft_card_and_is_never_sent(store) -> None:
    item = _actionable(store)
    sink = ActionSink(store, board=None)  # no board needed for drafts
    draft_id = sink.create_reply_draft(item, "Thanks — confirming the parts order.")
    rows = store.drafts(item_id=item["item_id"])
    assert len(rows) == 1
    assert rows[0]["draft_id"] == draft_id
    assert rows[0]["status"] == "draft"
    assert rows[0]["channel"] == "mail"
    assert rows[0]["recipient"] == "owner@example.test" or rows[0]["recipient"] == "sender@example.test" or rows[0]["recipient"] == ""
    assert store.drafts(status="approved") == [], "nothing is approved without the owner"


def test_draft_recipient_prefers_the_original_sender(store) -> None:
    store.commit_items(
        cursor={"after": "m2"},
        items=[{
            "source": "mail", "source_id": "m2", "text": "hi", "title": "hi", "ts": time.time(),
            "people": [{"role": "from", "handle": "ada@example.test", "display": "Ada"}],
        }],
    )
    item = store.item_by_source_id("mail", "m2")
    sink = ActionSink(store, board=None)
    sink.create_reply_draft(item, "hello ada")
    assert store.drafts()[0]["recipient"] == "ada@example.test"


def test_draft_status_change_is_owner_only(store) -> None:
    item = _actionable(store)
    draft_id = ActionSink(store, board=None).create_reply_draft(item, "body")
    import pytest

    with pytest.raises(PermissionError):
        store.set_draft_status(draft_id, "approved", actor="intake")
    assert store.drafts()[0]["status"] == "draft"
