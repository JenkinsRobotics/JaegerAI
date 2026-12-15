from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from jaeger_gateway.runtime_modules import grokbot_team_service as service
from jaeger_gateway.tools.tools_grokbot_team import register_grokbot_team_tools


def test_tool_drafts_only():
    rt = Mock()
    tools = {}
    register_grokbot_team_tools(rt, lambda name, desc, schema, fn, **kw: tools.update({name: fn}))
    for args in ({'enabled': True}, {'enabled': 'false'}, {'routine_id': 'old'}, {'deliver_to': 'unsupported'}):
        assert not tools['save_routine'](args)['ok']
    rt.routines.save_routine.assert_not_called()
    tools['save_routine']({'name': 'draft', 'instruction': 'inspect'})
    assert rt.routines.save_routine.call_args.kwargs['enabled'] is False
    rt.reset_mock()
    assert tools['run_routine_now']({'routine_id': 'draft'})['ok'] is False
    assert not rt.mock_calls


def test_routine_restrictions(tmp_path):
    root = tmp_path / 'workspace'
    root.mkdir()
    (root / 'escape').symlink_to(tmp_path)
    rt = SimpleNamespace(workspace=root)
    for folder in (str(tmp_path), 'missing', 'escape'):
        with pytest.raises(ValueError):
            service._routine_profile(rt, folder)
    profile = service._routine_profile(rt, '')
    assert profile.read_only_default and not profile.allow_network
    assert profile.workspace == root.resolve()


def test_receipt_identity(tmp_path):
    from jaeger_gateway.navigation_inbox import InboxStore
    def box(p):
        return InboxStore(tmp_path/'in.db', owner_id='o', connection_id='c', profile_id=p)
    a, b = box('a'), box('b')
    a.initialize()
    data = dict(delivery_id='1', session_id='s', job_name='report', delivered_at=1, result='ok')
    a.deliver(**data)
    assert not b.unread_count()
    with pytest.raises(KeyError):
        a.mark_read(delivery_id='1', session_id='wrong')
    for _ in range(2):
        a.mark_read(delivery_id='1', session_id='s')
    a.deliver(**data)
    assert not a.unread_count()
    with pytest.raises(ValueError):
        a.deliver(**dict(data, result='other'))


@pytest.mark.asyncio
async def test_owner_only(tmp_path):
    from aiohttp import web
    from aiohttp.test_utils import TestClient, TestServer

    from jaeger_gateway.routes_market_sidebar import register_market_sidebar_routes
    from jaeger_gateway.routes_navigation import register_navigation_routes
    from jaeger_gateway.store import GatewayStore
    store = GatewayStore(tmp_path/'db')
    app = web.Application()
    register_market_sidebar_routes(app, store)
    register_navigation_routes(app, store)
    async with TestClient(TestServer(app)) as c:
        assert (await c.put('/v1/market/sidebar', json={'id':'office','added':True})).status == 403
        assert (await c.post('/v1/navigation/read', json={'id':'library','params':{}})).status == 403
