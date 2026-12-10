"""Regression checks for the 1.6 foundation crossing the existing Gateway."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from jaeger_agent.core.runtime_store import RuntimeStore
from jaeger_ai.interfaces.studio.checkpoints import GatewayCheckpoint, continuation_evidence, recovery
from jaeger_ai.interfaces.studio.history import turns
from jaeger_ai.interfaces.studio.routes import answer


def test_checkpoint_records_uncertain_tool_and_completed_evidence(tmp_path):
    store = RuntimeStore(tmp_path / 'runtime.sqlite3')
    try:
        checkpoint = GatewayCheckpoint(store, 'request', 'Create the file')
        checkpoint.event('tool.started', {'call_id': 'write', 'tool': 'write_file', 'arguments': {'path': 'result.txt'}})
        assert store.checkpoints.get('request')['uncertain'][0]['name'] == 'write_file'
        checkpoint.event('tool.completed', {'call_id': 'write', 'tool': 'write_file', 'output': 'saved'})
        assert store.checkpoints.get('request')['uncertain'] == []
        store.save('recovery-request', checkpoint.messages)
        assert 'result.txt' in continuation_evidence(store, 'recovery-request')
        assert not continuation_evidence(store, 'ordinary-chat')
    finally:
        store.close()


def test_activity_uses_the_durable_request_id():
    history = turns([{'id': 1, 'role': 'user', 'content': 'work'},
                     {'id': 2, 'role': 'assistant', 'content': 'done', 'metadata': {'request_id': 'stable'}}], 'chat')
    assert history[0]['request_id'] == 'stable'


def test_both_approval_owners_remain_visible_and_decisions_reach_correct_owner():
    gateway = Mock()
    gateway.call.side_effect = lambda method, path, *args: (
        {'approvals': [{'approval_id': 'remote', 'tool_name': 'shell', 'prompt': 'rm file'}]} if path == '/v1/approvals'
        else {'autonomy_mode': 'workspace_sandbox'})
    app = SimpleNamespace(gateway=gateway, approvals=SimpleNamespace(listing=lambda: [{'id': 'native'}], decide=Mock()),
                          settings=SimpleNamespace(agent=SimpleNamespace(tools_enabled=True, read_only_tools=False)))
    _, payload = answer(app, 'GET', '/api/permissions', {})
    assert [r['id'] for r in payload['pending']] == ['native', 'gateway:remote']
    answer(app, 'POST', '/api/permissions/answer', {'id': 'native', 'approved': False})
    app.approvals.decide.assert_called_once_with('native', False)
    answer(app, 'POST', '/api/permissions/answer', {'id': 'gateway:remote', 'approved': True, 'always': True})
    assert gateway.call.call_args.args == ('POST', '/v1/approvals/remote/resolve', {'decision': 'allow_always'})


@pytest.mark.parametrize('status, verdict', [('running', None), ('queued', None), ('completed', 'complete')])
def test_recovery_cannot_duplicate_live_or_completed_gateway_work(tmp_path, status, verdict):
    store = RuntimeStore(tmp_path / 'runtime.sqlite3')
    try:
        store.task('task', 'operator', 'work', 'interrupted', session='chat', kind='primary')
        gateway = Mock()
        gateway.call.return_value = {'status': status, 'result': {'verdict': verdict}}
        app = SimpleNamespace(store=store, gateway=gateway, session_map=SimpleNamespace(mapping={'chat':'remote'}))
        assert not recovery(app, 'task')['can_continue']
        with pytest.raises(ValueError, match='Gateway work'):
            recovery(app, 'task', resume=True)
    finally:
        store.close()


def test_native_approvals_remain_available_while_gateway_is_offline():
    from jaeger_ai.interfaces.studio.gateway import GatewayError
    gateway = Mock()
    gateway.call.side_effect = GatewayError('offline')
    app = SimpleNamespace(gateway=gateway, approvals=SimpleNamespace(listing=lambda: [{'id': 'native'}]),
                          settings=SimpleNamespace(agent=SimpleNamespace(tools_enabled=True, read_only_tools=False)))
    _, payload = answer(app, 'GET', '/api/permissions', {})
    assert payload['pending'] == [{'id': 'native'}]
    assert payload['gateway_error'] == 'offline'


def test_gateway_ws_url_derives_canonical_endpoint_without_leaking_token(monkeypatch):
    from jaeger_ai.interfaces.studio.host import _canonical_ws_enabled, _gateway_ws_url

    assert _gateway_ws_url(SimpleNamespace(url='http://127.0.0.1:33418', token='secret')) == 'ws://127.0.0.1:33418/v1/rpc/ws'
    assert _gateway_ws_url(SimpleNamespace(url='https://gw.example.test/', token='secret')) == 'wss://gw.example.test/v1/rpc/ws'
    assert _gateway_ws_url(SimpleNamespace(url='ws://127.0.0.1:33418/v1/rpc/ws', token='secret')) == 'ws://127.0.0.1:33418/v1/rpc/ws'
    assert 'secret' not in _gateway_ws_url(SimpleNamespace(url='http://127.0.0.1:33418', token='secret'))
    monkeypatch.delenv('JAEGER_STUDIO_LEGACY_SSE', raising=False)
    assert _canonical_ws_enabled() is True
    monkeypatch.setenv('JAEGER_STUDIO_LEGACY_SSE', '1')
    assert _canonical_ws_enabled() is False
