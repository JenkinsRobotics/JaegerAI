from pathlib import Path

import pytest
from jaeger_orchestration.task_board import BoardError, TaskBoard


@pytest.mark.parametrize("action", ["submit_review", "request_review", "for_review"])
@pytest.mark.parametrize("followup", [None, "request_changes", "release"])
def test_legacy_review_survives_restart_and_rework(tmp_path: Path, action, followup):
    board = TaskBoard(tmp_path)
    key = board.add_item(title="Build").item_id
    child = board.add_item(title="Deliver", needs=[key])
    board.move(key, action, actor_kind="owner")
    if followup:
        board.move(key, followup, actor_kind="owner", text="Fix")
    board = TaskBoard(tmp_path)
    with pytest.raises(BoardError) as exc:
        board.move(key, "done", actor_kind="dispatcher")
    assert exc.value.code == "board_review_required"
    waiting = board.get(child.item_id)
    assert waiting and waiting.state == "waiting"
    if followup:
        board.move(key, "submit_review", actor_kind="owner")
    board.decide_review(key, decision="approve", decided_by="owner")
    ready = board.get(child.item_id)
    assert ready and ready.state == "ready"


def test_manual_legacy_acceptance_records_owner_not_peer(tmp_path: Path):
    board = TaskBoard(tmp_path)
    key = board.add_item(title="Build").item_id
    board.move(key, "submit_review", actor_kind="owner")
    board.move(key, "done", actor_kind="owner")
    review, = board.list_reviews(item_id=key)
    assert review["decided_by"] == "owner"
    assert "not independent" in review["summary"]


def test_prior_approval_does_not_apply_to_reopened_work(tmp_path: Path):
    board = TaskBoard(tmp_path)
    key = board.add_item(title="Build").item_id
    board.request_review(key, reviewer="qa")
    board.decide_review(key, decision="approve", decided_by="qa")
    board.move(key, "reopen", actor_kind="owner")
    with pytest.raises(BoardError) as exc:
        board.move(key, "done", actor_kind="owner")
    assert exc.value.code == "board_review_required"


def test_reopening_relocks_ready_child_until_fresh_approval(tmp_path: Path):
    board = TaskBoard(tmp_path)
    key = board.add_item(title='Build').item_id
    child = board.add_item(title='Ship', needs=[key]).item_id
    board.request_review(key, reviewer='qa')
    board.decide_review(key, decision='approve', decided_by='qa')
    assert board.get(child).state == 'ready'
    board.move(key, 'reopen', actor_kind='owner')
    board = TaskBoard(tmp_path)
    assert board.get(child).state == 'waiting'
    with pytest.raises(BoardError, match='Dependencies'):
        board.move(child, 'done', actor_kind='dispatcher')
    with pytest.raises(BoardError, match='Dependencies'):
        board.request_review(child, reviewer='qa')
    board.request_review(key, reviewer='qa')
    board.decide_review(key, decision='approve', decided_by='qa')
    assert board.get(child).state == 'ready'


def interrupted(path):
    board = TaskBoard(path)
    parent = board.add_item(title='Build').item_id
    child = board.add_item(title='Ship', needs=[parent]).item_id
    board.move(parent, 'done')
    board.move(child, 'take', bot_id='worker')
    return board, parent, child


@pytest.mark.parametrize('action,state', [('release', 'waiting'), ('failed', 'failed')])
def test_interrupted_cleanup(tmp_path, action, state):
    board, parent, child = interrupted(tmp_path)
    board.move(parent, 'reopen', actor_kind='owner')
    assert board.move(child, action, actor_kind='bot', actor_id='worker').state == state
    board.move(parent, 'done')
    assert board.get(child).state == ('ready' if action == 'release' else 'failed')


@pytest.mark.parametrize('pending', [False, True])
def test_restoration_requires_fresh_validation(tmp_path, pending):
    board, parent, child = interrupted(tmp_path)
    if pending:
        old = board.request_review(child, summary='obsolete')['review']['review_id']
    board.move(parent, 'reopen', actor_kind='owner')
    board = TaskBoard(tmp_path)
    board.move(parent, 'done')
    if pending:
        with pytest.raises(BoardError):
            board.decide_review(child, review_id=old, decision='approve', decided_by='qa')
        assert board.list_reviews(item_id=child)[0]['status'] == 'superseded'
    with pytest.raises(BoardError):
        board.move(child, 'done', actor_kind='bot', actor_id='worker')
    assert board.get(child).state == 'ready'
    assert not board.get(child).result
    board.move(child, 'take', bot_id='worker')
    with pytest.raises(BoardError):
        board.move(child, 'done', actor_kind='bot', actor_id='worker')
    fresh = board.request_review(child, summary='revalidated')['review']['review_id']
    with pytest.raises(BoardError):
        board.decide_review(child, decision='approve', decided_by='qa')
    board.decide_review(child, review_id=fresh, decision='approve', decided_by='qa')
    assert board.get(child).state == 'done'


def test_delayed_changes_request_preserves_fresh_review(tmp_path):
    board, parent, child = interrupted(tmp_path)
    old = board.request_review(child, summary='obsolete')['review']['review_id']
    board.move(parent, 'reopen', actor_kind='owner')
    board.move(parent, 'done')
    board.move(child, 'take', bot_id='worker')
    fresh = board.request_review(child, summary='revalidated')['review']['review_id']
    board = TaskBoard(tmp_path)
    for callback in ({'review_id': old}, {}):
        with pytest.raises(BoardError):
            board.decide_review(child, decision='request_changes', decided_by='qa',
                                feedback='delayed feedback', **callback)
        assert board.get(child).state == 'for_review'
        assert [r['review_id'] for r in board.list_reviews(item_id=child)
                if r['status'] == 'pending'] == [fresh]
    board.decide_review(child, review_id=fresh, decision='request_changes',
                        decided_by='qa', feedback='current feedback')
    assert board.get(child).state == 'ready'
