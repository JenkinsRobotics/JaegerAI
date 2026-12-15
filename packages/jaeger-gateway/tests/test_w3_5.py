import pytest

from jaeger_gateway.navigation_inbox import read_inbox
from jaeger_gateway.store import GatewayStore, MAIN_CHAT_SESSION_ID


def settle(store, sid=MAIN_CHAT_SESSION_ID, *, status='done', **fields):
    job = store.create_scheduled_job(session_id=sid, prompt='not for inbox', due_at=1)
    assert store.claim_due_job()['job_id'] == job['job_id']
    events = []
    store.settle_scheduled_job(job['job_id'], status=status, on_delivery=events.append,
                               result={'verdict': 'complete', 'content': 'public summary', **fields})
    return events[0]


def test_owner_delivery_survives_replay_and_restart(tmp_path):
    from jaeger_gateway.inbox_delivery import deliver_completed_job, inbox_for

    store = GatewayStore(tmp_path / 'gateway.db')
    store.main_chat_session()
    inbox = inbox_for(store)
    inbox.initialize()
    event = settle(store)
    key = deliver_completed_job(store, event)
    assert key and inbox.unread_count() == 1
    identity = dict(delivery_id=key, session_id=MAIN_CHAT_SESSION_ID)
    assert read_inbox(inbox, identity)['result'] == event['content']
    inbox.mark_read(**identity)
    reopened = GatewayStore(store.db_path)
    assert deliver_completed_job(reopened, event) == key
    assert inbox_for(reopened).unread_count() == 0
    assert deliver_completed_job(reopened, settle(reopened)) != key
    assert len(read_inbox(inbox, {})['items']) == 2
    other = inbox_for(GatewayStore(tmp_path / 'other.db'))
    other.initialize()
    assert other.unread_count() == 0


@pytest.mark.parametrize('metadata', [{'source': 'external_channel'}, {'archived': True}, {'private': True}])
def test_ineligible_session(tmp_path, metadata):
    from jaeger_gateway.inbox_delivery import deliver_completed_job, inbox_for

    store = GatewayStore(tmp_path / 'gateway.db')
    store.create_session(session_id=MAIN_CHAT_SESSION_ID, metadata=metadata)
    inbox = inbox_for(store)
    inbox.initialize()
    assert deliver_completed_job(store, settle(store)) is None
    assert inbox.unread_count() == 0


def test_invalid_provenance(tmp_path):
    from jaeger_gateway.inbox_delivery import deliver_completed_job, inbox_for

    store = GatewayStore(tmp_path / 'gateway.db')
    store.main_chat_session()
    inbox = inbox_for(store)
    inbox.initialize()
    event = settle(store)
    side = store.create_session(metadata={'owner_id': 'local_owner'})['session_id']
    for invalid in (settle(store, side), settle(store, status='failed'), settle(store, verdict='uncertain'),
                    event | {'message_id': 999}, event | {'job_id': 'missing'}, {},
                    event | {'session_id': 'sess_agent_internal'}):
        assert deliver_completed_job(store, invalid) is None
    assert inbox.unread_count() == 0
