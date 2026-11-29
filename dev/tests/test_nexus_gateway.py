"""Nexus uses the modular Gateway's auth policy rather than legacy client state."""

from types import SimpleNamespace

import pytest

from jaeger_ai.interfaces.nexus.gateway import Bridge, Gateway, translate


def test_nexus_does_not_send_legacy_menu_bar_token(monkeypatch, tmp_path):
    token_dir = tmp_path / "caller_tokens"
    token_dir.mkdir()
    (token_dir / "menubar.token").write_text("obsolete-credential")
    monkeypatch.setenv("JAEGER_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("JAEGER_CALLER_TOKEN", raising=False)

    req = Gateway("http://127.0.0.1:33418")._req("GET", "/v1/chat/session")
    assert req.get_header("Authorization") is None


def test_nexus_honors_explicit_caller_token(monkeypatch):
    monkeypatch.setenv("JAEGER_CALLER_TOKEN", " test-token ")

    req = Gateway("http://127.0.0.1:33418")._req("GET", "/v1/chat/session")
    assert req.get_header("Authorization") == "Bearer test-token"


def test_nexus_distinguishes_rejected_credentials_from_a_missing_session():
    bridge = Bridge(SimpleNamespace(call=lambda *_: (401, {})))

    with pytest.raises(PermissionError, match="Gateway rejected Nexus credentials"):
        bridge._open(None)


@pytest.mark.parametrize('cancelled', [True, False])
def test_stop_uses_gateway_without_emitting_premature_done(cancelled):
    def call(method, path, body):
        assert (method, path, body) == ('POST', '/v1/sessions/example/cancel', {'reason': 'Stopped by owner'})
        return 200, {'ok': True, 'cancelled': cancelled}

    bridge = Bridge(SimpleNamespace(call=call))
    events = bridge.listen()
    assert events.get_nowait() == {'event': 'reset'}
    bridge.ready, bridge.session = True, 'example'
    assert bridge.send({'op': 'interrupt'})['cancelled'] is cancelled
    assert events.empty()
    assert translate('run.cancelled', {}) == [{'event': 'done'}]


def test_stop_exposes_gateway_refusal():
    bridge = Bridge(SimpleNamespace(call=lambda *_: (403, {'error': 'Owner access required'})))
    bridge.ready, bridge.session = True, 'example'
    with pytest.raises(RuntimeError, match='Owner access required'):
        bridge.send({'op': 'interrupt'})


def test_reconnect_replays_partial_reply_before_live_tail():
    bridge = Bridge(SimpleNamespace())
    bridge.session = 'chat'
    bridge._record('chat', 1, translate('run.started', {'prompt': 'Hi'}))
    bridge._record('chat', 2, translate('text.delta', {'delta': 'Hel'}))
    bridge._record('chat', 3, translate('text.delta', {'delta': 'lo'}))
    events = bridge.listen()
    assert not bridge._record('chat', 3, translate('text.delta', {'delta': 'lo'}))
    assert not bridge._record('old', 4, translate('text.delta', {'delta': 'stale'}))
    bridge._record('chat', 4, translate('text.delta', {'delta': '!'}))
    bridge._record('chat', 5, translate('run.completed', {'content': 'Hello!'}))
    assert [events.get_nowait() for _ in range(events.qsize())] == [
        {'event': 'reset'}, {'event': 'user', 'text': 'Hi'}, {'event': 'state', 'text': 'Thinking'},
        {'event': 'delta', 'text': 'Hello'}, {'event': 'delta', 'text': '!'},
        {'event': 'assistant', 'text': 'Hello!'}, {'event': 'done'}]
