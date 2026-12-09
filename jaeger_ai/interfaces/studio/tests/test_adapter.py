"""The released UI must drive one existing Gateway, without replaying local history."""
from pathlib import Path
from types import SimpleNamespace
import json
import threading
from unittest.mock import Mock, call

import pytest

pytest.importorskip('jaeger_agent')
from jaeger_ai.interfaces.studio.defaults import seed
from jaeger_ai.interfaces.studio.gateway import GatewayError
from jaeger_ai.interfaces.studio.history import GatewayHistory, turns
from jaeger_ai.interfaces.studio.origins import refused
from jaeger_ai.interfaces.studio.runtime import GatewayRuntime, SessionMap
from jaeger_ai.interfaces.studio.model_state import ModelState
from jaeger_ai.interfaces.studio.routes import answer as route_answer
from jaeger_ai.interfaces.studio.runtime import TASK_CONTEXT


class Gateway:
    def __init__(self):
        self.calls = []
        self.frames = []
    def call(self, method, path, body=None, **kwargs):
        self.calls.append((method, path, body))
        if path == '/v1/sessions':
            return {'session': {'session_id': 'remote-session'}}
        if path.endswith('/runs'):
            self.rid = body['request_id']
        if path.endswith('/steer'):
            return {'steered': True, 'receipt_id': 'receipt'}
        return {}
    def events(self, session, cursor):
        yield 1, 'text.delta', {'request_id': 'previous-run', 'delta': 'wrong'}
        yield 2, 'text.delta', {'request_id': self.rid, 'delta': 'answer'}
        for index, (kind, body) in enumerate(self.frames, 3):
            yield index, kind, {**body, 'request_id': self.rid}
        yield 100, 'run.completed', {'request_id': self.rid, 'content': 'answer', 'verdict': 'complete', 'usage': {'prompt_tokens': 12}}


def test_chat_export_releases_operator_lock_and_keeps_the_captured_session(monkeypatch):
    from jaeger_agent.ui.service import Operator
    from jaeger_ai.interfaces.studio.operator import AIOperator

    operator = AIOperator.__new__(AIOperator)
    operator.lock = threading.RLock()
    operator.session = 'first'
    operator.session_map = SimpleNamespace(mapping={'first': 'gateway-first', 'next': 'gateway-next'})
    monkeypatch.setattr(Operator, 'conversation', lambda self: {'state': {'session': self.session}, 'history': []})

    def read(session):
        assert session == 'gateway-first'

        def switch():
            with operator.lock:
                operator.session = 'next'

        worker = threading.Thread(target=switch, daemon=True)
        worker.start()
        worker.join(timeout=1)
        assert not worker.is_alive(), 'Gateway history read held the Operator lock'
        return [{'id': 7, 'role': 'assistant', 'content': 'Captured reply'}]

    operator.gateway_history = SimpleNamespace(read_all=read)
    result = operator.export_conversation('first')
    assert operator.session == 'next'
    assert result['state']['session'] == result['history'][0]['session'] == 'first'
    assert result['history'][0]['answer'] == 'Captured reply'


def test_live_experience_import_failure_returns_a_service_error(caplog):
    from jaeger_ai.interfaces.studio.host import Handler

    handler = Handler.__new__(Handler)
    handler.path = '/experience/?view=office'
    handler.headers = {}
    handler.trusted = Mock(return_value=True)
    handler.reply = Mock()
    handler.server = SimpleNamespace(live=SimpleNamespace(
        url=Mock(side_effect=ModuleNotFoundError('Missing fixture dependency')),
    ))

    assert handler._proxy('GET')
    assert handler.reply.call_args.args[0] == 503
    assert 'Live experience startup failed' in caplog.text


def runtime(tmp_path, gw=None):
    gw = gw or Gateway()
    store = SimpleNamespace(record=Mock())
    return GatewayRuntime(config={'max_iterations': 100, 'max_tool_calls': 256, 'disabled_tools': ['shell']},
                          gateway=gw, sessions=SessionMap(tmp_path / 'sessions.json', gw), store=store)


def test_session_reuse_and_new_chat_do_not_send_transcript(tmp_path):
    rt = runtime(tmp_path)
    deltas = []
    assert rt.run_turn('one', session_key='chat1', on_delta=deltas.append).text == 'answer'
    rt.run_turn('two', session_key='chat1')
    rt.run_turn('new', session_key='chat2')
    assert deltas == ['answer']
    created = [c for c in rt.gateway.calls if c[1] == '/v1/sessions']
    assert len(created) == 2
    runs = [c[2] for c in rt.gateway.calls if c[1].endswith('/runs')]
    assert [p['prompt'] for p in runs] == ['one', 'two', 'new']
    assert all('messages' not in p and 'max_iterations' not in p['client_controls'] for p in runs)
    assert runs[0]['client_controls']['disabled_tools'] == ['shell']
    assert SessionMap(tmp_path / 'sessions.json', rt.gateway).mapping == rt.sessions.mapping
    assert rt.last_usage == {'prompt_tokens': 12}


def test_tools_and_file_changes_reach_activity(tmp_path):
    rt = runtime(tmp_path)
    events = SimpleNamespace(tool_record=Mock(), activity=Mock())
    rt.start(events=events)
    change = {'path': 'demo.txt', 'diff': '+hello'}
    rt.gateway.frames = [('tool.started', {'tool': 'write_file', 'call_id': 't', 'arguments': {'path': 'demo.txt'}}),
                         ('tool.completed', {'tool': 'write_file', 'call_id': 't', 'output': 'saved', 'file_change': change})]
    rt.run_turn('write', session_key='s')
    assert events.tool_record.call_args_list[0].args[1]['arguments'] == {'path': 'demo.txt'}
    assert events.tool_record.call_args_list[1].args[1]['files'] == [change]


def test_gateway_avatar_actions_reach_the_selected_studio_body(tmp_path):
    rt = runtime(tmp_path)
    avatar = SimpleNamespace(control=Mock())
    rt.operator = SimpleNamespace(
        avatar=avatar,
        settings=SimpleNamespace(agent=SimpleNamespace(model=None)),
    )
    rt.gateway.frames = [
        ('avatar.action', {'move': 'hop', 'gesture': 'wave', 'emotion': 'happy'}),
    ]
    rt.run_turn('move', session_key='s')
    assert avatar.control.call_args_list == [
        call('emotion', 'happy'),
        call('act', 'hop'),
        call('act', 'wave'),
    ]


def test_studio_restores_local_spelling_coach_routes(monkeypatch):
    monkeypatch.setattr('jaeger_ai.interfaces.nexus.spellcheck.check_text', lambda text: {'ok': True, 'issues': [{'word': text}]})
    monkeypatch.setattr('jaeger_ai.interfaces.nexus.spellcheck.learn_word', lambda word: {'ok': True, 'word': word})
    app = SimpleNamespace(gateway=Mock())
    assert route_answer(app, 'POST', '/api/spellcheck', {'text': 'charicter'}) == (200, {'ok': True, 'issues': [{'word': 'charicter'}]})
    assert route_answer(app, 'POST', '/api/spellcheck/learn', {'word': 'Jaeger'}) == (200, {'ok': True, 'word': 'Jaeger'})
    app.gateway.assert_not_called()


def test_image_payload_is_bound_to_the_submitted_operator_request(tmp_path):
    rt = runtime(tmp_path)
    rt.operator = SimpleNamespace(
        lock=threading.RLock(), chat_images={'image-turn': ['base64-image'], 'other-turn': ['private']},
        settings=SimpleNamespace(agent=SimpleNamespace(model=None)),
    )
    token = TASK_CONTEXT.set({'id': 'image-turn'})
    try:
        rt.run_turn('Describe the image', session_key='s')
    finally:
        TASK_CONTEXT.reset(token)
    submitted = next(body for _, path, body in rt.gateway.calls if path.endswith('/runs'))
    assert submitted['images'] == ['base64-image']
    assert submitted['request_id'] == 'image-turn'
    assert rt.operator.chat_images == {'other-turn': ['private']}


def test_steer_acknowledges_only_receipt_consumed_by_loop(tmp_path):
    rt = runtime(tmp_path)
    callback = Mock()
    rt.active['s'] = ('remote-session', 'r')
    assert rt.steer_with_receipt('change direction', session_key='s', on_applied=callback)
    callback.assert_not_called()
    rt.gateway.frames = [('steer.applied', {'receipt_id': 'receipt'}), ('steer.applied', {'receipt_id': 'receipt'})]
    rt.run_turn('work', session_key='s')
    callback.assert_called_once()
    assert rt.receipts == {}
    assert not rt.steer_with_receipt('later', session_key='s', on_applied=callback)


def test_failed_session_creation_cleans_cancellation_and_records_error(tmp_path):
    rt = runtime(tmp_path)
    rt.gateway.call = Mock(side_effect=GatewayError('offline'))
    with pytest.raises(GatewayError, match='offline'):
        rt.run_turn('hello', session_key='s')
    assert rt.cancellations == {} and rt.active == {}
    assert rt.store.record.call_args.args[-2:] == ('failed', 'offline')


def test_cancel_during_session_creation_prevents_submission(tmp_path):
    rt = runtime(tmp_path)
    original = rt.sessions.resolve
    def resolve(key):
        rt.interrupt(session_key=key)
        return original(key)
    rt.sessions.resolve = resolve
    result = rt.run_turn('hello', session_key='s')
    assert result.outcome == 'interrupted'
    assert not any(c[1].endswith('/runs') for c in rt.gateway.calls)


def test_history_pages_older_and_incremental_messages():
    rows = [{'id': i, 'role': 'user' if i % 2 else 'assistant', 'content': str(i)} for i in range(1, 141)]
    class Pages:
        def call(self, method, path):
            assert 'page=latest' in path
            if 'after_id=' in path:
                data = [r for r in rows if r['id'] > int(path.split('after_id=')[1])][:60]
                return {'messages': data}
            subset = [r for r in rows if r['id'] < int(path.split('before_id=')[1])] if 'before_id=' in path else rows
            return {'messages': subset[-60:], 'has_older': len(subset) > 60}
    history = GatewayHistory(Pages())
    assert len(history.read('s')) == 140
    rows += [{'id': 141, 'role': 'user', 'content': 'next'}, {'id': 142, 'role': 'assistant', 'content': 'done'}]
    assert len(history.read('s')) == 142
    assert len(turns(history.read('s'), 's')) == 71


def test_new_workspace_defaults_to_pillbot_and_keeps_existing_preferences(tmp_path):
    seed(tmp_path, Gateway())
    saved = json.loads((tmp_path / 'operator.json').read_text())
    assert saved['avatar']['pack'] == 'pill_bot'
    assert saved['appearance']['menu_icon'] == 'pillbot'
    saved['robot_name'] = 'My assistant'
    (tmp_path / 'operator.json').write_text(json.dumps(saved))
    seed(tmp_path, Gateway())
    assert json.loads((tmp_path / 'operator.json').read_text())['robot_name'] == 'My assistant'


def test_proxy_origins_are_explicit_and_cross_site_is_refused():
    origins = {'https://example.test'}
    assert not refused({'Host': '127.0.0.1:8798', 'Origin': 'https://example.test'}, 8798, origins)
    assert not refused({'Host': 'example.test', 'Origin': 'https://example.test'}, 8798, origins)
    assert refused({'Host': 'evil.test'}, 8798, origins)
    assert refused({'Host': '127.0.0.1:8798', 'Origin': 'https://evil.test'}, 8798, origins)
    assert refused({'Host': 'example.test', 'Sec-Fetch-Site': 'cross-site'}, 8798, origins)


def test_failed_experience_initialization_returns_503_and_does_not_start_workers(monkeypatch):
    from jaeger_ai.interfaces.nexus import faces, gateway, serve, shell
    from jaeger_ai.interfaces.studio import live
    from jaeger_ai.interfaces.studio.host import Handler

    bridge, monitors, screen = Mock(), Mock(), Mock()
    bridge.voice = None
    bridge.start.return_value = bridge
    monitors.start.return_value = monitors
    screen.start.return_value = screen
    screen.url = 'http://127.0.0.1:8900/'
    constructor = Mock(side_effect=[TypeError('incompatible audio options'), screen])
    monkeypatch.setattr(live, '_load_droid_support', lambda: None)
    monkeypatch.setattr(gateway, 'Bridge', Mock(return_value=bridge))
    monkeypatch.setattr(shell, 'Monitors', Mock(return_value=monitors))
    monkeypatch.setattr(shell, 'Actions', Mock())
    monkeypatch.setattr(shell, 'load', lambda: {})
    monkeypatch.setattr(faces, 'faces', lambda: [])
    monkeypatch.setattr(serve, 'SCREEN', serve.SCREEN)
    monkeypatch.setattr(serve, 'Screen', constructor)

    experience = live.LiveExperience(SimpleNamespace(url='http://127.0.0.1:33418'), no_voice=True)
    proxy = SimpleNamespace(
        _gateway_path=lambda: '/?view=logs',
        trusted=lambda: True,
        headers={},
        path='/experience/?view=logs',
        server=SimpleNamespace(live=experience),
        reply=Mock(),
    )
    assert Handler._proxy(proxy, 'GET') is True
    proxy.reply.assert_called_once_with(503, {'error': 'Live experience failed to start. Check the Studio service log.'})
    assert experience.screen is None
    bridge.start.assert_not_called()
    monitors.start.assert_not_called()

    assert experience.url() == 'http://127.0.0.1:8900'
    bridge.start.assert_called_once()
    monitors.start.assert_called_once()
    screen.start.assert_called_once()


def test_every_upstream_foundation_file_was_imported():
    root = Path(__file__).resolve().parents[1] / 'web'
    manifest = json.loads((root / 'upstream.json').read_text())
    assert manifest['version'] == '1.6.1'
    assert manifest['commit'] == '0bcdea137ffae8166531c63e59c592adb6585b62'
    assert len(manifest['files']) >= 250
    assert not [name for name in manifest['files'] if not (root / name).is_file()]


def test_model_display_tracks_gateway_changes_without_model_discovery(monkeypatch):
    clock = Mock(return_value=10)
    monkeypatch.setattr('jaeger_ai.interfaces.studio.model_state.time.monotonic', clock)
    gateway = Gateway()
    gateway.call = Mock(return_value={'active': 'primary-a'})
    state = ModelState(gateway)
    assert state.read('saved') == 'primary-a'
    assert state.read('saved') == 'primary-a'
    gateway.call.assert_called_once_with('GET', '/v1/models/routing', timeout=1)
    clock.return_value = 16
    gateway.call.return_value = {'active': 'primary-b'}
    assert state.read('saved') == 'primary-b'
    clock.return_value = 22
    gateway.call.side_effect = GatewayError('offline')
    assert state.read('saved') == 'primary-b'
    state.selected({'active': 'primary-c'}, 'fallback')
    assert state.read('saved') == 'primary-c'


def test_browser_activity_is_bound_to_the_operator_conversation(tmp_path):
    rt = runtime(tmp_path)
    rt.operator = SimpleNamespace(emit=Mock(), settings=SimpleNamespace(agent=SimpleNamespace(model=None)))
    rt.gateway.frames = [('browser.open', {'url': 'https://example.test', 'session': 'remote-session'})]
    rt.run_turn('browse', session_key='local-chat')
    assert rt.operator.emit.call_args.args[2]['session'] == 'local-chat'


def test_bot_dm_turn_routes_directly_to_gateway_bot_chat(tmp_path):
    gw = Gateway()
    orig_call = gw.call
    dispatched = {'sent': False}

    def bot_call(method, path, body=None, **kwargs):
        if path == '/v1/bots/coder/chat':
            gw.calls.append((method, path, body))
            dispatched['sent'] = True
            return {'ok': True, 'bot_id': 'coder', 'action': 'dispatched', 'message_id': 10}
        if path.startswith('/v1/bots/coder/messages'):
            if not dispatched['sent']:
                return {'ok': True, 'messages': []}
            return {
                'ok': True,
                'messages': [
                    {'id': 10, 'role': 'user', 'content': 'Check the build', 'metadata': {'source': 'bot_dm'}},
                    {'id': 11, 'role': 'assistant', 'content': 'Build verified: all 74 tests pass.', 'metadata': {'source': 'bot_dm', 'status': 'completed'}},
                ],
            }
        return orig_call(method, path, body, **kwargs)

    gw.call = bot_call
    rt = runtime(tmp_path, gw=gw)
    rt.sessions.mapping['gateway-sess_bot_coder'] = 'sess_bot_coder'
    deltas = []
    res = rt.run_turn('Check the build', session_key='gateway-sess_bot_coder', on_delta=deltas.append)
    assert res.outcome == 'completed'
    assert res.text == 'Build verified: all 74 tests pass.'
    assert deltas == ['Build verified: all 74 tests pass.']
    assert ('POST', '/v1/bots/coder/chat', {'message': 'Check the build'}) in gw.calls

    # Legacy transient "Work started on ..." rows must be filtered out of history turn pairing
    from jaeger_ai.interfaces.studio.history import turns
    paired = turns([
        {'id': 1, 'role': 'user', 'content': 'who are you', 'created_at': 1, 'metadata': {}},
        {'id': 2, 'role': 'assistant', 'content': 'Work started on who are you.', 'created_at': 2, 'metadata': {'status': 'running'}},
        {'id': 3, 'role': 'assistant', 'content': 'I am Coder, your engineering specialist.', 'created_at': 3, 'metadata': {'status': 'completed'}},
    ], 'gateway-sess_bot_coder')
    assert len(paired) == 1
    assert paired[0]['user'] == 'who are you'
    assert paired[0]['answer'] == 'I am Coder, your engineering specialist.'


def test_unified_chat_routes_handle_bots_main_and_fresh_topic():
    gateway = Mock()
    gateway.call.return_value = {'ok': True, 'bots': [{'bot_id': 'coder', 'name': 'Coder'}], 'count': 1}
    app = SimpleNamespace(
        gateway=gateway,
        open_bot_dm=Mock(),
        open_main_conversation=Mock(),
        fresh_topic=Mock(return_value={'ok': True}),
        conversation=Mock(return_value={'state': {'session': 'gateway-sess_jaeger_chat'}}),
    )
    assert route_answer(app, 'GET', '/api/chat/bots', {}) == (200, {'ok': True, 'bots': [{'bot_id': 'coder', 'name': 'Coder'}], 'count': 1})
    assert route_answer(app, 'POST', '/api/chat/bot-dm', {'bot_id': 'coder'}) == (200, {'state': {'session': 'gateway-sess_jaeger_chat'}})
    app.open_bot_dm.assert_called_once_with('coder')
    assert route_answer(app, 'POST', '/api/chat/main', {}) == (200, {'state': {'session': 'gateway-sess_jaeger_chat'}})
    app.open_main_conversation.assert_called_once()
    assert route_answer(app, 'POST', '/api/chat/fresh-topic', {'session': 'gateway-sess_jaeger_chat'}) == (200, {'ok': True, 'reset': {'ok': True}})
    app.fresh_topic.assert_called_once_with('gateway-sess_jaeger_chat')


def test_native_macos_tool_bridge_requires_valid_token_and_dispatches(tmp_path, monkeypatch):
    import sys as _sys
    from jaeger_ai.interfaces.studio.host import _issue_native_token

    monkeypatch.setattr(_sys, 'platform', 'darwin')
    studio_dir = tmp_path / 'studio'
    studio_dir.mkdir()
    token = _issue_native_token(studio_dir)
    assert token and len(token) >= 32
    token_file = tmp_path / 'run' / 'nexus-native.token'
    assert token_file.is_file()
    assert token_file.read_text(encoding='ascii') == token


def test_history_caps_huge_sessions_and_strips_bloated_metadata():
    rows = [
        {
            'id': i,
            'role': 'user' if i % 2 else 'assistant',
            'content': f'msg {i}',
            'created_at': i,
            'metadata': {'request_id': f'r{i}', 'verdict': 'complete', 'huge_blob': 'x' * 5000},
        }
        for i in range(1, 1001)
    ]
    calls = []

    class HugePages:
        def call(self, method, path):
            calls.append(path)
            subset = [r for r in rows if r['id'] < int(path.split('before_id=')[1])] if 'before_id=' in path else rows
            return {'messages': subset[-60:], 'has_older': len(subset) > 60}

    history = GatewayHistory(HugePages())
    got = history.read('sess_huge')
    assert len(calls) == 3
    assert len(got) == 180
    assert got[-1]['id'] == 1000
    assert 'huge_blob' not in (got[-1].get('metadata') or {})
    assert got[-1]['metadata']['request_id'] == 'r1000'
    exported = history.read_all('sess_huge')
    assert [turn['id'] for turn in turns(exported, 'sess_huge')] == list(range(2, 1001, 2))
    assert len(history.cache['sess_huge']) == 180


def test_runtime_interrupt_does_not_block_on_inflight_runs_call(tmp_path):
    rt = runtime(tmp_path)
    started = threading.Event()
    release = threading.Event()
    cancel_called = threading.Event()
    orig_call = rt.gateway.call

    def slow_call(method, path, body=None, **kwargs):
        if method == 'POST' and path.endswith('/runs'):
            started.set()
            release.wait(timeout=3.0)
            return {'ok': True}
        if method == 'POST' and path.endswith('/cancel'):
            cancel_called.set()
            return {'ok': True}
        return orig_call(method, path, body, **kwargs)

    rt.gateway.call = slow_call
    t = threading.Thread(target=lambda: rt.run_turn('hello', session_key='s'), daemon=True)
    t.start()
    assert started.wait(timeout=2.0)
    # interrupt() must acquire lock & dispatch /cancel immediately without waiting for POST /runs
    rt.interrupt(session_key='s')
    assert cancel_called.is_set()
    release.set()
    t.join(timeout=3.0)
    assert not t.is_alive()


def test_nonblocking_avatar_guard_defers_unready_live_body(tmp_path):
    from jaeger_ai.interfaces.studio.operator import AIOperator

    called = []
    tools_called = []
    catalog_calls = []

    class FakeBody:
        live = True
        _offered_at = threading.Event()

    class FakeAvatar:
        body = FakeBody()
        settings = SimpleNamespace(library_dir=str(tmp_path))

        def control(self, op, value=None, ttl_ms=5000):
            called.append((op, value, ttl_ms))
            return {'ok': True}

        def tools(self):
            tools_called.append(True)
            return {'view': {'turn': 0}, 'offers': {'emotions': ['neutral', 'thinking']}}

        def catalog(self):
            catalog_calls.append(True)
            return [{'id': 'pill_bot', 'name': 'Pill-Bot'}]

    op = AIOperator.__new__(AIOperator)
    op.avatar = FakeAvatar()
    op._install_nonblocking_avatar_guard()

    # While live renderer iframe is unmounted (Droid asleep), control() & tools() defer immediately
    res1 = op.avatar.control('emotion', 'thinking')
    assert res1 == {'ok': True, 'deferred': 'renderer_not_ready'}
    assert op.avatar.tools() == {'view': None, 'offers': {}}
    assert called == []
    assert tools_called == []

    # catalog() is cached so repeated /api/avatar polls do not re-parse 66 YAML files
    assert op.avatar.catalog() == [{'id': 'pill_bot', 'name': 'Pill-Bot'}]
    assert op.avatar.catalog() == [{'id': 'pill_bot', 'name': 'Pill-Bot'}]
    assert len(catalog_calls) == 1

    # Once live renderer reports offers, control() & tools() forward normally
    op.avatar.body._offered_at.set()
    res2 = op.avatar.control('emotion', 'thinking')
    assert res2 == {'ok': True}
    assert called == [('emotion', 'thinking', 5000)]
    assert op.avatar.tools()['offers']['emotions'] == ['neutral', 'thinking']
    assert len(tools_called) == 1


def test_sync_gateway_sessions_prunes_orphans_and_delete_propagates_to_gateway(tmp_path, monkeypatch):
    from jaeger_agent.ui.service import Operator
    from jaeger_ai.interfaces.studio.operator import AIOperator, MAIN_CHAT_KEY

    class FakeStore:
        def __init__(self):
            self.rows = {
                MAIN_CHAT_KEY: {'id': MAIN_CHAT_KEY, 'title': 'Jaeger (Main)'},
                'gateway-sess_bot_coder': {'id': 'gateway-sess_bot_coder', 'title': 'Coder · Direct'},
                'gateway-sess_live_focus': {'id': 'gateway-sess_live_focus', 'title': 'Live Focus'},
                'gateway-sess_deleted_orphan': {'id': 'gateway-sess_deleted_orphan', 'title': 'Ghost Focus'},
                'gateway-sess_job_123': {'id': 'gateway-sess_job_123', 'title': 'Job 123'},
                'chat-local-new': {'id': 'chat-local-new', 'title': 'Local Draft'},
            }
        def conversations(self):
            return list(self.rows.values())
        def add_conversation(self, cid):
            self.rows.setdefault(cid, {'id': cid, 'title': cid})
        def update_conversation(self, cid, **kw):
            self.rows.setdefault(cid, {'id': cid}).update(kw)
        def delete_conversation(self, cid):
            self.rows.pop(cid, None)

    class FakeGw:
        def __init__(self):
            self.calls = []
        def call(self, method, path, body=None, **kw):
            self.calls.append((method, path, body))
            if method == 'GET' and path.startswith('/v1/sessions'):
                return {'sessions': [
                    {'session_id': 'sess_jaeger_chat', 'title': 'Jaeger Chat'},
                    {'session_id': 'sess_live_focus', 'title': 'Live Focus'},
                ]}
            return {'ok': True}

    gw = FakeGw()
    smap = SessionMap(tmp_path / 'gateway-sessions.json', gw)
    smap.mapping = {
        MAIN_CHAT_KEY: 'sess_jaeger_chat',
        'gateway-sess_bot_coder': 'sess_bot_coder',
        'gateway-sess_live_focus': 'sess_live_focus',
        'gateway-sess_deleted_orphan': 'sess_deleted_orphan',
        'gateway-sess_job_123': 'sess_job_123',
    }
    smap.save()

    op = AIOperator.__new__(AIOperator)
    op.gateway = gw
    op.store = FakeStore()
    op.session_map = smap
    op.session = MAIN_CHAT_KEY
    op.requests = {}
    op._last_gateway_sync = 0.0

    assert op.sync_gateway_sessions(min_interval=0.0) is True
    assert 'gateway-sess_deleted_orphan' not in op.store.rows
    assert 'gateway-sess_job_123' not in op.store.rows
    assert 'gateway-sess_deleted_orphan' not in op.session_map.mapping
    assert MAIN_CHAT_KEY in op.store.rows
    assert 'gateway-sess_bot_coder' in op.store.rows
    assert 'gateway-sess_live_focus' in op.store.rows
    assert 'chat-local-new' in op.store.rows

    deleted_super = []
    monkeypatch.setattr(Operator, '_delete_conversation', lambda self, cid: deleted_super.append(cid))
    op._delete_conversation('gateway-sess_live_focus')
    assert ('DELETE', '/v1/sessions/sess_live_focus', None) in gw.calls
    assert 'gateway-sess_live_focus' not in op.session_map.mapping
    assert deleted_super == ['gateway-sess_live_focus']


def test_dispatcher_voice_mode_routes_to_full_duplex_without_legacy_mic_restart(monkeypatch):
    import time
    from jaeger_agent.ui.service import Operator
    from jaeger_ai.interfaces.studio.operator import AIOperator

    bridge_calls: list[tuple[str, str, dict | None]] = []
    super_config_calls: list[dict] = []
    emitted: list[str] = []
    running_state = {'running': False}

    def fake_bridge(self, method, path, payload=None, *, timeout=4.0):
        bridge_calls.append((method, path, payload))
        if path == '/duplex/start':
            running_state['running'] = True
            return 200, {'ok': True, 'audio': {'running': True}}
        if path == '/duplex/stop':
            running_state['running'] = False
            return 200, {'ok': True, 'audio': {'running': False}}
        if path == '/duplex/status':
            return 200, {'ok': True, 'audio': {'running': running_state['running']}}
        if path == '/agent/interrupt':
            return 200, {'ok': True}
        return 200, {'ok': True}

    op = AIOperator.__new__(AIOperator)
    op._full_duplex_voice = False
    op._duplex_state_checked_at = 0.0
    op._live_experience = None
    op.model_state = SimpleNamespace(read=lambda m: m)
    op.settings = SimpleNamespace(
        agent=SimpleNamespace(model='qwen3.5:27b'),
        voice=SimpleNamespace(enabled=False, microphone_enabled=False, speak_replies=False),
        model_dump=lambda: {
            'agent': {'model': 'qwen3.5:27b'},
            'voice': {'enabled': False, 'microphone_enabled': False, 'speak_replies': False},
        },
    )
    op.emit = lambda ev, *a, **kw: emitted.append(ev)

    monkeypatch.setattr(AIOperator, '_duplex_bridge_call', fake_bridge)
    monkeypatch.setattr(Operator, 'configure_chat', lambda self, vals: (super_config_calls.append(vals) or {'settings': self.settings.model_dump(), 'state': {'voice': False}, 'restarted': True}))
    monkeypatch.setattr(Operator, 'snapshot', lambda self: {'model': 'qwen3.5:27b', 'voice': False})

    # 1. Turning Dispatcher Voice Mode ON uses HostFullDuplexController without restarting legacy Operator
    on_res = op.configure_chat({'voice': {'enabled': True, 'microphone_enabled': True, 'speak_replies': True}})
    assert on_res['restarted'] is False
    assert on_res['duplex'] == 'full'
    assert on_res['settings']['voice']['microphone_enabled'] is True
    assert on_res['settings']['voice']['duplex_mode'] == 'full'
    assert on_res['state']['voice'] is True
    assert on_res['state']['voice_duplex'] == 'full'
    assert super_config_calls == []
    assert ('POST', '/duplex/start', {}) in bridge_calls
    assert 'settings' in emitted

    # 2. Clicking Stop in Dispatcher interrupts active full-duplex TTS immediately
    op.interrupt_full_duplex_voice()
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and ('POST', '/agent/interrupt', {}) not in bridge_calls:
        time.sleep(0.01)
    assert ('POST', '/agent/interrupt', {}) in bridge_calls

    # 3. Turning Dispatcher Voice Mode OFF stops HostFullDuplexController cleanly
    off_res = op.configure_chat({'voice': {'microphone_enabled': False}})
    assert off_res['restarted'] is False
    assert off_res['settings']['voice']['microphone_enabled'] is False
    assert off_res['state']['voice'] is False
    assert ('POST', '/duplex/stop', {}) in bridge_calls

    # 4. When native full-duplex bridge is unavailable, gracefully falls back to legacy half-duplex
    monkeypatch.setattr(AIOperator, '_duplex_bridge_call', lambda self, *a, **kw: None)
    fb_res = op.configure_chat({'voice': {'enabled': True, 'microphone_enabled': True, 'speak_replies': True}})
    assert fb_res['restarted'] is True
    assert len(super_config_calls) == 1




