from threading import Event

import pytest
from types import SimpleNamespace

from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub
from jaeger_gateway.client_controls import ClientControls, ClientToolGate
from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
from jaeger_gateway.tools.chat_tasks import register_chat_tasks


@pytest.mark.parametrize('cancel', [True, False])
def test_parallel_owner_task(tmp_path, cancel):
    store = GatewayStore(tmp_path/'store.db')
    home = store.main_chat_session()['session_id']
    started, release, reported = Event(), Event(), Event()
    reports = []

    def wake(**kwargs):
        reports.append(kwargs)
        reported.set()

    def run(sid, prompt, gen, hub):
        if sid != home:
            assert not ACTIVE_RUN_CONTEXT.get()['owner_authenticated']
            started.set()
            assert release.wait(5)
        return {'ok': True, 'content': 'test result'}

    coord = RunCoordinator(store=store, hub=SessionEventHub(), executor=run)
    rt = SimpleNamespace(store=store, coordinator=coord, reactive_wake=SimpleNamespace(on_assignment_wake=wake))
    funcs = {}
    register_chat_tasks(rt, lambda name, desc, schema, fn, **kw: funcs.update({name: fn}))
    gate = ClientToolGate(ClientControls(), None, session_id=home, owner_recall=True)
    ctx = dict(session_id=home, owner_local=True, owner_authenticated=True, request_id='owner')
    token = ACTIVE_RUN_CONTEXT.set(ctx)

    def call(**args):
        name = 'chat_task_control' if args else 'chat_tasks'
        return gate.on_tool_call(None, name, args, lambda n, a: funcs[n](a))

    try:
        assert not funcs['chat_tasks']({})['ok']
        for meta in ({'private': True}, {'local_only': True}, {'agent_id': 'alpha'}, {'temporary': True}):
            store.create_session(metadata=meta)
        assert call()['sessions'] == []
        ctx['owner_authenticated'] = False
        assert not call()['ok']
        ctx['owner_authenticated'] = True
        args = dict(action='start', title='Review', instruction='test')
        task = call(**args)
        assert task['ok'] and started.wait(2)
        assert not call(**args)['ok']
        assert coord.submit(home, 'owner continues')[1].result(2)['ok']
        row, = call()['sessions']
        target = dict(target=task['session_id'], generation=row['generation'])
        assert not call(action='cancel', target=task['session_id'], generation=row['generation']+1)['ok']
        assert call(action='steer', instruction='review only', **target)['steered']
        if cancel:
            assert call(action='cancel', **target)['cancelled']
        release.set()
        assert reported.wait(2)
        assert reports[0]['session_id'] == home
        assert ('needs review' if cancel else 'completed') in reports[0]['summary_lines'][0]
    finally:
        release.set()
        ACTIVE_RUN_CONTEXT.reset(token)
        coord.close()
