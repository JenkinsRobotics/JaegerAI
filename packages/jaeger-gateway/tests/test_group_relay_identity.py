from unittest.mock import Mock

from jaeger_gateway.runtime_modules.group_turn_runner import build_core_group_relay_dispatcher


def test_relay_never_inherits_owner_identity():
    store, coordinator = Mock(), Mock()
    store.get_session.return_value = {'metadata': {'kind': 'group', 'group_id': 'room'}}
    coordinator.submit.return_value = ('grprelay_msg', None)
    relay = build_core_group_relay_dispatcher(store, coordinator)
    result = relay({'group_id': 'room'}, {'message_id': 'msg', 'content': 'hello', 'owner_authenticated': True})
    assert result['dispatched'] is True
    coordinator.submit.assert_called_once_with(
        'sess_group_room', 'hello', request_id='grprelay_msg', owner_authenticated=False
    )


def test_relay_rejects_non_group_and_mismatched_linked_session():
    store, coordinator = Mock(), Mock()
    store.dispatch_id = 'sess_main'
    relay = build_core_group_relay_dispatcher(store, coordinator)
    for target, metadata in (
        ('sess_main', {'kind': 'chat'}),
        ('sess_other', {'kind': 'group', 'group_id': 'different'}),
        ('sess_other', {'kind': 'bot_dm', 'group_id': 'room'}),
    ):
        store.get_session.return_value = {'metadata': metadata}
        result = relay({'group_id': 'room', 'metadata': {'session_id': target}},
                       {'message_id': 'msg', 'content': 'hello'})
        assert result == {'dispatched': False, 'reason': 'group_session_mismatch'}
    coordinator.submit.assert_not_called()
