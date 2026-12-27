from __future__ import annotations

from pathlib import Path
import pytest

from jaeger_orchestration.task_board import BoardError, TaskBoard


def test_request_review_supersede_and_changes_then_approve_unlocks_dependents(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    parent = board.add_item(title="Implement review API", task_key="H5-API", created_by="builder_bot")
    child = board.add_item(title="Wire review UI", needs=[parent.item_id])
    assert child.state == "waiting"

    # First review request moves item to for_review and creates pending review + comment + event + notification
    r1 = board.request_review(
        parent.item_id,
        requested_by="builder_bot",
        reviewer="owner",
        summary="Ready for first pass",
        checklist=["Unit tests pass", {"label": "Audit guard clean", "passed": True}],
    )
    assert r1["item"]["state"] == "for_review"
    assert r1["item"]["ledger_status"] == "for_review"
    assert r1["review"]["status"] == "pending"
    assert r1["review"]["reviewer"] == "owner"
    assert r1["review"]["checklist"] == [
        {"label": "Unit tests pass", "passed": False},
        {"label": "Audit guard clean", "passed": True},
    ]

    # Re-requesting review supersedes the earlier pending review
    r2 = board.request_review(
        parent.item_id,
        requested_by="builder_bot",
        reviewer="owner",
        summary="Added edge-case tests",
    )
    assert r2["review"]["status"] == "pending"
    reviews = board.list_reviews(item_id=parent.item_id)
    statuses = {r["review_id"]: r["status"] for r in reviews}
    assert statuses[r1["review"]["review_id"]] == "superseded"
    assert statuses[r2["review"]["review_id"]] == "pending"

    # Requesting changes without feedback fails with 400
    with pytest.raises(BoardError) as exc_info:
        board.decide_review(parent.item_id, decision="request_changes", decided_by="owner", feedback="   ")
    assert exc_info.value.status == 400

    # Requesting changes moves item back to ready, records review comment/event/notification
    rc = board.decide_review(
        parent.item_id,
        decision="request_changes",
        decided_by="owner",
        feedback="Please validate target_state values",
    )
    assert rc["review"]["status"] == "changes_requested"
    assert rc["review"]["feedback"] == "Please validate target_state values"
    assert rc["item"]["state"] == "ready"
    assert rc["unlocked"] == []

    # Re-submit for review and approve -> moves to done and unlocks child
    r3 = board.request_review(parent.item_id, requested_by="builder_bot", summary="Validated target_state")
    ap = board.decide_review(
        parent.item_id,
        decision="approve",
        decided_by="owner",
        feedback="Looks great",
        review_id=r3["review"]["review_id"],
    )
    assert ap["review"]["status"] == "approved"
    assert ap["item"]["state"] == "done"
    assert ap["unlocked"] == [child.item_id]
    child_after = board.get(child.item_id)
    assert child_after is not None and child_after.state == "ready"

    # Verify comments, events, and notifications recorded
    comments = board.list_comments(parent.item_id)
    assert any("Changes requested: Please validate target_state values" in c["body"] for c in comments)
    assert any("Approved: Looks great" in c["body"] for c in comments)
    event_types = {e["event_type"] for e in board.list_events(item_id=parent.item_id)}
    assert {"review_requested", "review_changes_requested", "review_approved"}.issubset(event_types)
    notifs = board.list_notifications(recipient="builder_bot")
    assert len(notifs) >= 2


def test_legacy_for_review_item_can_be_approved_without_prior_review_row(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    item = board.add_item(title="Legacy submit_review item", created_by="worker_a")
    board.move(item.item_id, "submit_review", actor_kind="owner", text="Submitted via legacy op")
    res = board.decide_review(item.item_id, decision="approved", decided_by="owner", feedback="Ship it")
    assert res["review"]["status"] == "approved"
    assert res["item"]["state"] == "done"


def test_review_errors_and_queue_filters(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    a = board.add_item(title="Task A", task_key="A-1")
    b = board.add_item(title="Task B", task_key="B-1")
    board.request_review(a.item_id, reviewer="alice", summary="Check A")
    board.request_review(b.item_id, reviewer="bob", summary="Check B")

    alice_pending = board.list_reviews(status="pending", reviewer="alice")
    assert len(alice_pending) == 1
    assert alice_pending[0]["item_id"] == a.item_id
    assert alice_pending[0]["item_task_key"] == "A-1"

    with pytest.raises(BoardError) as bad_status:
        board.list_reviews(status="bogus")
    assert bad_status.value.status == 400

    board.decide_review(a.item_id, decision="approve", decided_by="alice")
    with pytest.raises(BoardError) as term_err:
        board.request_review(a.item_id, reviewer="alice")
    assert term_err.value.status == 409


@pytest.mark.parametrize("actor", ["owner", "dispatcher"])
def test_explicit_review_blocks_direct_completion_through_rework(tmp_path: Path, actor: str) -> None:
    board = TaskBoard(tmp_path)
    key = board.add_item(title="Build").item_id
    child = board.add_item(title="Publish", needs=[key])
    board.request_review(key, requested_by="builder", reviewer="qa")
    for state in ("for_review", "ready"):
        with pytest.raises(BoardError) as err:
            board.move(key, "done", actor_kind=actor, verification={"status": "verified"})
        assert err.value.status == 409
        assert board.get(key).state == state
        assert board.get(child.item_id).state == "waiting"
        if state == "for_review":
            board.decide_review(key, decision="request_changes", decided_by="qa", feedback="Fix")
    board.move(key, "take", bot_id="builder")
    with pytest.raises(BoardError):
        board.move(key, "done", actor_kind="bot", actor_id="builder")
    board.request_review(key, requested_by="builder", reviewer="qa")
    board.decide_review(key, decision="approve", decided_by="qa")
    assert board.get(child.item_id).state == "ready"


def test_pending_review_cannot_complete_cancelled_item(tmp_path: Path) -> None:
    board = TaskBoard(tmp_path)
    key = board.add_item(title="Build").item_id
    board.request_review(key, requested_by="builder", reviewer="qa")
    board.move(key, "cancel", actor_kind="owner")
    with pytest.raises(BoardError):
        board.decide_review(key, decision="approve", decided_by="qa")
    assert board.get(key).state == "cancelled"
