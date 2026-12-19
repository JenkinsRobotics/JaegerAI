from __future__ import annotations

from pathlib import Path

import pytest

from jaeger_orchestration.task_board import BoardError, TaskBoard


def test_task_board_comments_attachments_events_and_notifications(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    item = board.add_item(title="Ship H7 board activity", task_key="h7:backend")

    events = board.list_events(item_id=item.item_id)
    assert len(events) == 1
    assert events[0]["event_type"] == "created"
    assert events[0]["payload"]["task_key"] == "h7:backend"

    c1 = board.add_comment(item.item_id, "Starting implementation", author="owner", kind="comment")
    assert c1["comment_id"].startswith("cmt_")
    assert board.list_notifications(unread_only=True) == []

    c2 = board.add_comment(item.item_id, "Ready for your review", author="bot:coder", kind="review")
    comments = board.list_comments(item.item_id)
    assert [c["comment_id"] for c in comments] == [c1["comment_id"], c2["comment_id"]]

    notifs = board.list_notifications(unread_only=True)
    assert len(notifs) == 1
    assert notifs[0]["event_type"] == "comment_added"
    assert notifs[0]["read"] is False

    att = board.add_attachment(
        item.item_id,
        name="design-spec.md",
        path="docs/design-spec.md",
        mime_type="text/markdown",
        size_bytes=2048,
        note="Updated schema",
    )
    assert att["attachment_id"].startswith("att_")
    assert len(board.list_attachments(item.item_id)) == 1

    removed = board.delete_attachment(item.item_id, att["attachment_id"])
    assert removed["deleted"] is True
    assert board.list_attachments(item.item_id) == []

    board.move(item.item_id, "submit_review", actor_kind="owner", text="All tests green")
    unread = board.list_notifications(unread_only=True)
    assert len(unread) == 2
    assert any(n["event_type"] == "moved" for n in unread)

    acked = board.ack_notification(unread[0]["notification_id"])
    assert acked["read"] is True
    assert acked["read_at"] is not None
    assert len(board.list_notifications(unread_only=True)) == 1

    count = board.ack_all_notifications()
    assert count == 1
    assert board.list_notifications(unread_only=True) == []

    move_events = board.list_events(item_id=item.item_id, event_type="moved")
    assert len(move_events) == 1
    assert move_events[0]["payload"]["to_state"] == "for_review"


def test_task_board_h7_validation_and_not_found(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    item = board.add_item(title="Validation test")

    with pytest.raises(BoardError) as e_empty:
        board.add_comment(item.item_id, "   ")
    assert e_empty.value.status == 400

    with pytest.raises(BoardError) as e_kind:
        board.add_comment(item.item_id, "hi", kind="bogus")
    assert e_kind.value.status == 400

    with pytest.raises(BoardError) as e_att:
        board.add_attachment(item.item_id, name="bad.txt", url="javascript:alert(1)")
    assert e_att.value.status == 400

    with pytest.raises(BoardError) as e_missing:
        board.list_comments("tb_missing")
    assert e_missing.value.status == 404

    with pytest.raises(BoardError) as e_notif:
        board.ack_notification("ntf_missing")
    assert e_notif.value.status == 404
