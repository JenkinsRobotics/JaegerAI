"""Profile API exercised without a listener or a running gateway."""
import json
from unittest.mock import AsyncMock, Mock

import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request

from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.store import GatewayStore

pytestmark = pytest.mark.asyncio
URL = '/v1/agent-profiles'


def api(path):
    from jaeger_gateway.routes_agent_profiles import register_agent_profile_routes

    async def specialists(request):
        return web.json_response({'ok': True, 'agents': [{'agent_id': 'builtin'}], 'office_team': []})

    app = web.Application()
    app.router.add_get('/v1/agents', specialists)
    register_agent_profile_routes(app, GatewayStore(path))
    app.freeze()

    async def call(method='GET', body='', url=URL, actor='owner:token', scope='*'):
        raw = body.encode()
        payload = Mock(readexactly=AsyncMock(return_value=raw))
        payload.at_eof.return_value = not raw
        req = make_mocked_request(method, url, headers={'Content-Type': 'application/json',
                                  'Content-Length': str(len(raw))}, payload=payload, app=app)
        req[ACTOR_KEY] = actor
        req[SCOPES_KEY] = frozenset([scope])
        try:
            result = await app._handle(req)
        except web.HTTPException as error:
            return error.status, None
        return result.status, json.loads(result.body)
    return call


async def test_persistent_profile_and_owner_roster(tmp_path):
    path = tmp_path / 'gateway.db'
    call = api(path)
    assert await call() == (200, {'ok': True, 'agents': []})
    status, created = await call('POST', '{"name":"Café"}')
    assert status == 201 and created['ok'] is True
    agent = created['agent']
    assert agent['name'] == 'Café' and agent['agent_id'].strip()
    assert (await call(url='/v1/agents'))[1] == {
        'ok': True, 'agents': [{'agent_id': 'builtin'}, agent], 'office_team': []}
    assert (await call(url='/v1/agents', scope='read'))[1]['agents'] == [{'agent_id': 'builtin'}]
    assert await api(path)() == (200, {'ok': True, 'agents': [agent]})
    assert (await api(tmp_path / 'other.db')())[1]['agents'] == []
    assert (await call('POST', '{"name":"CAFÉ"}'))[0] == 409
    assert (await call())[1]['agents'] == [agent]


async def test_rejects_untrusted_scope_and_invalid_names(tmp_path):
    call = api(tmp_path / 'gateway.db')
    for identity in ({'scope': 'read'}, {'actor': 'peer:other'}):
        assert (await call(**identity))[0] == 403
        assert (await call('POST', '{"name":"Ada"}', **identity))[0] == 403
    for body in ('{}', '{"name":"Ada","owner":"other"}', '{"name":"A","name":"B"}',
                 *(json.dumps({'name': value}) for value in
                   [None, 1, '', ' ', ' Ada', 'A\nB', '../Ada', 'A\u202eB', 'a' * 81])):
        assert (await call('POST', body))[0] == 400
    assert (await call('POST', '{"name":"Ada"}', URL + '?scope=other'))[0] == 400
    assert (await call())[1]['agents'] == []
