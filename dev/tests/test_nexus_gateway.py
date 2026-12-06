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
    assert events.get_nowait() == {'event': 'history', 'messages': []}
    bridge.ready, bridge.session = True, 'example'
    assert bridge.send({'op': 'interrupt'})['cancelled'] is cancelled
    assert events.empty()
    assert translate('run.cancelled', {}) == [{'event': 'status', 'text': 'Stopped'}, {'event': 'done'}]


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
    got = [events.get_nowait() for _ in range(events.qsize())]
    affect_events = [e for e in got if e.get('event') == 'affect']
    # Live affect cue fires once on run.completed (not replayed from run.started history on reconnect).
    assert len(affect_events) == 1
    assert affect_events[0]['eye_contact_lock'] is True
    assert [e for e in got if e.get('event') != 'affect'] == [
        {'event': 'history', 'messages': []}, {'event': 'user', 'text': 'Hi'}, {'event': 'state', 'text': 'Thinking'},
        {'event': 'delta', 'text': 'Hello'}, {'event': 'delta', 'text': '!'},
        {'event': 'assistant', 'text': 'Hello!'}, {'event': 'done'}]


def test_open_replaces_reconnecting_clients_with_history_without_reset():
    messages = [{'id': 7, 'role': 'user', 'content': 'Keep this conversation'}]

    def call(method, path, body=None):
        if path == '/v1/chat/session':
            return 200, {'session': {'session_id': 'main'}}
        if path == '/v1/sessions/main/messages?page=latest':
            return 200, {'messages': messages, 'after_seq': 9, 'has_older': False}
        raise AssertionError((method, path, body))

    bridge = Bridge(SimpleNamespace(call=call))
    events = bridge.listen()
    assert events.get_nowait() == {'event': 'history', 'messages': []}
    bridge._open(None)
    assert events.get_nowait() == {'event': 'history', 'hasOlder': False, 'messages': [
        {'id': 7, 'role': 'user', 'open': False, 'tools': [], 'text': 'Keep this conversation'},
    ]}
    assert events.empty()


def test_new_topic_resets_context_inside_the_same_master_log(monkeypatch):
    calls = []

    def call(method, path, body=None):
        calls.append((method, path, body))
        if (method, path) == ('GET', '/v1/chat/session'):
            return 200, {'session': {'session_id': 'master'}}
        if (method, path) == ('POST', '/v1/sessions/master/reset'):
            return 200, {'ok': True, 'archived_messages_preserved': 4}
        raise AssertionError((method, path, body))

    bridge = Bridge(SimpleNamespace(call=call))
    opened = []
    monkeypatch.setattr(bridge, '_open', opened.append)

    bridge.new_session()

    assert calls == [
        ('GET', '/v1/chat/session', None),
        ('POST', '/v1/sessions/master/reset', {'reason': 'user_new_topic'}),
    ]
    assert opened == ['master']


def test_file_change_receipt_reaches_nexus_live_and_on_reload(tmp_path):
    from jaeger_gateway.runtime import _SseLoopMiddleware
    from jaeger_gateway.store import GatewayStore
    from jaeger_gateway.stream import SessionEventHub
    from jaeger_tools import ToolRegistry, register_builtin_tools

    path = tmp_path / 'example.txt'
    path.write_text('unchanged\nold line\n')
    registry = ToolRegistry(workspace=tmp_path)
    register_builtin_tools(registry, workspace=tmp_path, include_macos=False, include_process_tools=False)
    store = GatewayStore(tmp_path / 'gateway.sqlite3')
    sid = store.create_session(title='Changes', workspace=str(tmp_path))['session_id']
    store.admit_request(sid, 'Edit the example', request_id='turn')
    store.settle_request('turn', 'running', {})
    hub = SessionEventHub(save_tool_receipt=store.save_tool_receipt)
    generation = hub.open_generation(sid, request_id='turn')
    middleware = _SseLoopMiddleware(sid, generation, hub)
    ctx = SimpleNamespace(step=1)

    middleware.on_tool_call(ctx, 'edit_file', {
        'path': 'example.txt', 'target': 'old line', 'replacement': 'new line',
    }, registry.execute)
    middleware.on_tool_call(ctx, 'write_file', {
        'path': 'example.txt', 'content': 'unchanged\nnew line\n',
    }, registry.execute)
    middleware.on_tool_call(ctx, 'edit_file', {
        'path': 'example.txt', 'target': 'missing line', 'replacement': 'another line',
    }, registry.execute)

    started, edited, _, noop, _, failed = hub.replay_after(sid)
    assert 'file_change' not in started['payload']
    assert 'file_change' not in noop['payload']
    assert failed['event'] == 'tool.failed' and 'file_change' not in failed['payload']
    assert path.read_text() == 'unchanged\nnew line\n'
    live = translate(edited['event'], edited['payload'])[0]
    change = live.pop('fileChange')
    assert live['event'] == 'tool' and live['data'] == 'Applied exact replacement.'
    assert (change['path'], change['added'], change['removed']) == ('example.txt', 1, 1)
    assert '-old line\n+new line\n' in change['diff']

    parts = hub.transcript_parts(sid, 'turn', 'Done')
    store.append_message(sid, 'assistant', 'Done', metadata={'presentation': parts})
    store.recover_interrupted_runs()
    gateway = SimpleNamespace(call=lambda *_: (200, {
        'messages': store.list_messages(sid, include_presentation=True), 'after_seq': failed['seq'],
    }))
    events, _ = Bridge(gateway)._history(sid)
    finished, recovered = events[0]['messages']
    for message in (finished, recovered):
        assert [tool.get('fileChange') for tool in message['tools']] == [change, None, None]


def test_goal_command_saves_one_goal_and_preserves_the_chat_anchor(tmp_path):
    from jaeger_gateway.coordinator import RunCoordinator
    from jaeger_gateway.runtime import ModularGatewayRuntime
    from jaeger_gateway.store import GatewayStore
    from jaeger_gateway.stream import SessionEventHub
    from jaeger_memory import PersistentLearningStore

    runtime = ModularGatewayRuntime.__new__(ModularGatewayRuntime)
    runtime.store = GatewayStore(tmp_path / 'gateway.sqlite3')
    runtime.learning = PersistentLearningStore(tmp_path / 'goals.sqlite3')
    sid = runtime.store.main_chat_session()['session_id']
    hub = SessionEventHub()
    coordinator = RunCoordinator(store=runtime.store, hub=hub, executor=runtime._execute_turn)
    command = '[In character: A helpful assistant.]\n\n/goal Finish the report with all checks green'
    try:
        _, denied = coordinator.submit(sid, command, request_id='unauthorized')
        assert denied.result(timeout=4)['verdict'] == 'denied'
        assert runtime.learning.list_goals() == []
        _, future = coordinator.submit(sid, command, request_id='owner-goal', owner_schedule_proposal_allowed=True)
        result = future.result(timeout=4)
        _, replay = coordinator.submit(sid, command, request_id='owner-goal', owner_schedule_proposal_allowed=True)
        assert replay.result(timeout=4)['goal'] == result['goal']
        [goal] = PersistentLearningStore(tmp_path / 'goals.sqlite3').list_goals()
        assert goal.title == 'Finish the report with all checks green'
        assert goal.goal_id == result['goal']['goal_id']
        [work, _] = runtime.store.list_chat_work(sid)
        assert work['message_id'] == goal.checkpoint['message_id']
        assert work['goal_id'] == goal.goal_id and work['title'].startswith('/goal ')
        assert goal.checkpoint['session_id'] == sid
        [started] = [e for e in hub.replay_after(sid) if e['event'] == 'run.started' and e['payload']['request_id'] == 'owner-goal']
        assert translate('run.started', started['payload'])[0]['messageId'] == work['message_id']
    finally:
        coordinator.close()


def test_nexus_translates_scheduled_result_without_foreground_completion_or_voice():
    payload = {"message_id": 17, "job_id": "job_fixture", "content": "Independent report"}
    assert translate("scheduled.result", payload) == [
        {"event": "scheduled_result", "messageId": 17, "text": "Independent report"},
    ]
    assert translate("scheduled.result", {"content": "No durable record"}) == []
    rows = [{"id": 17, "role": "assistant", "content": "Independent report",
             "metadata": {"job_id": "job_fixture", "background_session_id": "sess_job_fixture"}}]
    result, = Bridge._format_rows(rows)
    assert result["background"] is True and result["open"] is False
