"""Tests enforcing independent peer verification and real captured output."""

from __future__ import annotations

import pytest

from jaeger_orchestration.delegation import PeerVerificationError, verify_peer_receipt


def test_author_cannot_verify_own_work() -> None:
    with pytest.raises(PeerVerificationError) as exc_info:
        verify_peer_receipt(
            author_id="worker_a",
            verifier_id="worker_a",
            captured_output="12 passed in 0.4s",
            command="pytest -q",
        )
    assert exc_info.value.code == "self_verification_forbidden"


def test_receipt_without_captured_output_rejected() -> None:
    with pytest.raises(PeerVerificationError) as exc_info:
        verify_peer_receipt(
            author_id="worker_a",
            verifier_id="swe",
            captured_output="   ",
            command="pytest -q",
        )
    assert exc_info.value.code == "missing_captured_output"


def test_independent_peer_receipt_passes() -> None:
    receipt = verify_peer_receipt(
        author_id="worker_a",
        verifier_id="swe",
        captured_output="42 passed in 1.2s",
        command="pytest packages/jaeger-orchestration/tests -q",
        exit_code=0,
        assignment_id="as_1234",
    )
    assert receipt["event"] == "work.receipt.recorded"
    assert receipt["evidence_verified"] is True
    assert receipt["verifier_id"] == "swe"


def test_task_board_review_rejects_self_verifier(tmp_path) -> None:
    from jaeger_orchestration.task_board import BoardError, TaskBoard

    board = TaskBoard(tmp_path)
    item = board.add_item(title="Ship patch", brief="Commit patch", for_bot="worker_a")
    board.move(item.item_id, "take", actor_kind="dispatcher", bot_id="worker_a")
    with pytest.raises(BoardError) as exc_info:
        board.request_review(item.item_id, requested_by="worker_a", reviewer="worker_a", summary="Self review")
    assert exc_info.value.code == "self_verification_forbidden"

    board.request_review(item.item_id, requested_by="worker_a", reviewer="swe", summary="Peer review")
    with pytest.raises(BoardError) as exc_empty:
        board.verify_and_approve_review(item.item_id, verifier_id="swe", captured_output="")
    assert exc_empty.value.code == "missing_captured_output"

    approved = board.verify_and_approve_review(
        item.item_id,
        verifier_id="swe",
        captured_output="156 passed in 4.1s",
        command="pytest packages/jaeger-orchestration/tests -q",
    )
    assert approved["item"]["state"] == "done"
    assert approved["receipt"]["evidence_verified"] is True
