import pytest

from jaeger_gateway.client_controls import ClientControls, ClientToolGate
from jaeger_gateway.owner_recall import SEARCH_SCOPE
from jaeger_gateway.store import GatewayStore


@pytest.mark.parametrize('fallback', [False, True])
def test_owner_scope(tmp_path, fallback):
    store = GatewayStore(tmp_path / 'test.db')
    if fallback:
        store._sessions._db._fts_ready = False

    def chat(**metadata):
        sid = store.create_session(metadata=metadata)['session_id']
        store.append_message(sid, 'user', 'gimbal')
        return sid

    current, other = chat(), chat(kind='chat', character_id='default')
    private = chat(private=True)
    chat(kind='guest')
    chat(restricted=True)
    chat(owner_id='someone')
    chat(source='external_channel')
    chat(kind='group')
    chat(agent_id='rivet')
    store.append_message(other, 'assistant', 'gimbal', metadata={'private': True})

    def search(origin=current, enabled=True, **args):
        gate = ClientToolGate(ClientControls(), None, session_id=origin, owner_recall=enabled)
        return gate.on_tool_call(None, 'session_search', {'query': 'gimbal', **args},
                                 lambda _, a: [r['session_id'] for r in store.search_messages(**a)])

    assert sorted(search()) == sorted([current, other])
    assert search(session_id=other) == [other]
    assert search(session_id=private) == []
    assert search(origin=private, session_id=other) == []
    assert search(enabled=False) == [current]
    assert not search(enabled=False, session_id=other).ok
    store.set_session_status(other, 'archived')
    assert search(include_archived=False) == [current]
    assert SEARCH_SCOPE.get() is None
    gate = ClientToolGate(ClientControls(), None, session_id=current, owner_recall=True)
    assert not gate.on_tool_call(None, 'session_reset', {'session_id': other}, None).ok
