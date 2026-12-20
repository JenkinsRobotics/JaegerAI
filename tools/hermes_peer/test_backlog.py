import asyncio
import json
from functools import partial
from types import SimpleNamespace

from aiohttp import web
from aiohttp.test_utils import TestServer, TestClient
from jaeger_gateway.routes_helpers import ACTOR_KEY
from jaeger_gateway.routes_autonomy_board import register_autonomy_board_routes
from jaeger_gateway.runtime_modules.autonomy_http_service import autonomy_subagents_http
from jaeger_orchestration import TaskBoard
from .link import Gateway
from . import panel


def test_native_proposal(tmp_path):
    async def exercise():
        @web.middleware
        async def owner(request, handler):
            if request.headers.get('X-Jaeger') == '1':
                request[ACTOR_KEY] = 'owner:loopback'
            return await handler(request)

        app = web.Application(middlewares=[owner])
        board = TaskBoard(tmp_path / 'state')
        runtime = SimpleNamespace(task_board=board)
        register_autonomy_board_routes(app, store=None, extensions=None,
            autonomy_subagents_handler=partial(autonomy_subagents_http, runtime))
        root = tmp_path / 'jaeger-peer'
        root.mkdir()
        records = tmp_path / 'knowledge' / 'chat-actions'
        records.mkdir(parents=True)
        task = dict(id='Y01', title='Check inventory', test='Check duplicates', refs=[9])
        (records / 'intake.json').write_text(json.dumps(dict(tasks=[task], chats={'private':'hidden'})))
        (records / 'state.json').write_text(json.dumps({'Y01': {'state':'ready'}}))
        async with TestClient(TestServer(app)) as client:
            g = Gateway(dict(port=client.port, model='unused', session='sess_'+'b'*12))
            path = '/v1/autonomy/board/hermes'
            assert (await client.post(path,json={})).status == 403
            assert (await client.post(path,headers={'X-Jaeger':'1'},json={'move':'run'})).status == 400
            async def call(**kw):
                return await asyncio.to_thread(panel.backlog, root, g, kw)
            view = await call(action='backlog')
            assert 'hidden' not in str(view)
            row = view['rows'][0]
            assert row['state'] == 'ready' and row['plan'] is None
            proposal = dict(action='propose', id='Y01', revision=row['revision'])
            response = await call(**proposal)
            pid = response['plan']['id']
            assert response['plan']['state'] == 'suggested'
            assert (await call(**proposal))['plan']['id'] == pid
            assert len(board.list_plans()) == 1 and not board.list_items()
            board.move_plan(pid, 'dismiss')
            assert (await call(**proposal))['plan']['state'] == 'dismissed'
            assert (await call(action='backlog'))['rows'][0]['plan']['state'] == 'dismissed'
            (records / 'state.json').write_text(json.dumps({'Y01': {'state':'verified'}}))
            assert 'error' in await call(**proposal)
            assert not board.list_items()
    asyncio.run(exercise())


def test_backlog_profiles_are_isolated_and_params_strict(tmp_path):
    async def exercise():
        @web.middleware
        async def owner(request, handler):
            if request.headers.get('X-Jaeger') == '1':
                request[ACTOR_KEY] = 'owner:loopback'
            return await handler(request)

        app = web.Application(middlewares=[owner])
        board = TaskBoard(tmp_path / 'state')
        runtime = SimpleNamespace(task_board=board)
        register_autonomy_board_routes(app, store=None, extensions=None,
            autonomy_subagents_handler=partial(autonomy_subagents_http, runtime))
        roots = {}
        for prof, sid_tail in (('pA', 'a'), ('pB', 'b')):
            root = tmp_path / prof / 'jaeger-peer'
            root.mkdir(parents=True)
            records = root.parent / 'knowledge' / 'chat-actions'
            records.mkdir(parents=True)
            task = dict(id=sid_tail.upper() + '01', title='Item ' + prof,
                        test='Synthetic criteria', refs=[1])
            (records / 'intake.json').write_text(json.dumps(dict(tasks=[task])))
            (records / 'state.json').write_text(json.dumps({task['id']: {'state': 'ready'}}))
            roots[prof] = (root, task, Gateway(
                dict(port=0, model='unused', session='sess_' + sid_tail + '0' * 11)))
        async with TestClient(TestServer(app)) as client:
            for root, _task, g in roots.values():
                g.port = client.port

            async def call(prof, **kw):
                root = roots[prof][0]
                g = roots[prof][2]
                return await asyncio.to_thread(panel.backlog, root, g, kw)

            view_a = await call('pA', action='backlog')
            row_a = view_a['rows'][0]
            proposal = dict(action='propose', id=row_a['id'], revision=row_a['revision'])

            # Malformed proposals must be rejected without touching the board.
            for bad in (
                {**proposal, 'extra': 1},
                {'action': 'propose', 'id': row_a['id']},
                {'action': 'propose', 'id': 123, 'revision': row_a['revision']},
                {'action': 'propose', 'id': row_a['id'], 'revision': None},
                {'action': 'delete_everything'},
                {'action': 'backlog', 'scope': 'x'},
            ):
                resp = await call('pA', **bad)
                assert 'error' in resp, (bad, resp)
            root_a, _t, g_a = roots['pA']
            assert 'error' in await asyncio.to_thread(panel.backlog, root_a, g_a, None)
            assert board.list_plans() == []

            # Each profile scope sees only its own register and its own plans.
            resp = await call('pA', **proposal)
            pid = resp['plan']['id']
            assert resp['plan']['state'] == 'suggested'
            view_b = await call('pB', action='backlog')
            assert view_b['rows'][0]['plan'] is None
            row_b = view_b['rows'][0]
            resp_b = await call('pB', action='propose', id=row_b['id'], revision=row_b['revision'])
            assert resp_b['plan']['id'] != pid
            assert len(board.list_plans()) == 2
            cards = [p['source']['card_id'] for p in board.list_plans()]
            assert len(set(cards)) == 2 and next(
                p for p in board.list_plans() if p['id'] == pid)['source']['card_id'] in cards

            # Repeat dismissal stays dismissed and never creates work items.
            board.move_plan(pid, 'dismiss')
            again = await call('pA', **proposal)
            assert again['plan']['state'] == 'dismissed' and again['plan']['id'] == pid
            assert board.list_items() == []
    asyncio.run(exercise())
