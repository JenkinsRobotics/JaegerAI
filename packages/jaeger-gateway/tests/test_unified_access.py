"""Real Gateway, disposable accounts and no external model or owner data."""
import base64
import hashlib
import json
import re
import secrets
import sqlite3
from contextlib import asynccontextmanager, closing
from urllib.parse import parse_qs, urlsplit

import pytest
from aiohttp import WSServerHandshakeError
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import GatewayStore, SessionEventHub, create_gateway_app, standard_portal
from jaeger_gateway.contracts import CANONICAL_WS_PATH
from jaeger_gateway.web_login import set_web_password


@asynccontextmanager
async def gateway(root, monkeypatch):
    bundle = root / 'ui'
    bundle.mkdir(exist_ok=True)
    (bundle / 'index.html').write_text('owner application')
    (bundle / 'standard.html').write_text('member application')
    monkeypatch.setenv('JAEGER_WEBUI_DIR', str(bundle))
    monkeypatch.setenv('JAEGER_HERMES_COMPAT_ENABLED', '1')
    app = create_gateway_app(store=GatewayStore(root / 'gateway.db'), coordinator=None, hub=SessionEventHub())
    async with TestClient(TestServer(app)) as client:
        yield client, {'Origin': str(client.make_url('/')).rstrip('/')}


async def login(client, headers, name, password):
    result = await client.post('/web/login', data={'username': name, 'password': password, 'next': '/settings'},
                               headers=headers, allow_redirects=False)
    assert result.status == 303
    cookie = result.cookies[f'jaeger_web_session_http_{client.port}']
    assert cookie['httponly'] and cookie['samesite'] == 'Strict'
    client.session.cookie_jar.clear()
    return {**headers, 'Cookie': f'{cookie.key}={cookie.value}'}


@pytest.mark.asyncio
async def test_legacy_account_uses_shared_login_not_owner_loopback(tmp_path, monkeypatch):
    password = secrets.token_urlsafe(20)
    set_web_password(tmp_path, 'operator', password)
    root = tmp_path / 'standard'
    root.mkdir(mode=0o700)
    with closing(sqlite3.connect(root / 'members.db', isolation_level=None)) as db:
        db.execute("CREATE TABLE members(name TEXT PRIMARY KEY, verifier BLOB NOT NULL, memory TEXT DEFAULT '', history TEXT DEFAULT '[]')")
        db.execute('INSERT INTO members VALUES(?,?,?,?)', ('alex', standard_portal.derive(password, secrets.token_bytes(16)),
                   'preferences', json.dumps([{'role': 'user', 'content': 'old message'}])))
    async with gateway(tmp_path, monkeypatch) as (client, origin):
        member = await login(client, origin, 'alex', password)
        assert await (await client.get('/', headers=member)).text() == 'member application'
        state = await (await client.post('/state', headers=member, json={})).json()
        assert state['role'] == 'standard' and state['memory'] == 'preferences'
        assert state['history'][0]['content'] == 'old message'
        assert (await client.get('/v1/sessions')).status == 401
        for path in ('/v1/sessions', '/agent/history', '/events', '/api/modules', '/api/terminal',
                     '/deck/state', '/v1/settings', '/api/audio/voice', '/v1/peers/inbound', '/future'):
            assert (await client.get(path, headers=member)).status == 403, path
        with pytest.raises(WSServerHandshakeError) as denied:
            await client.ws_connect(CANONICAL_WS_PATH, headers=member)
        assert denied.value.status == 403
        owner = await login(client, origin, 'operator', password)
        assert await (await client.get('/', headers=owner)).text() == 'owner application'
        assert (await client.get('/v1/sessions', headers=owner)).status == 200
        assert (await client.post('/web/logout', headers=member, allow_redirects=False)).status == 303
        assert (await client.get('/v1/sessions', headers=member)).status == 401
        assert (await client.post('/state', headers=member, json={})).status == 401


@pytest.mark.asyncio
async def test_member_phone_login_ticket_and_revocation(tmp_path, monkeypatch):
    password = secrets.token_urlsafe(20)
    root = tmp_path / 'standard'
    standard_portal.add(root, 'alex', password)
    standard_portal.add(root, 'other', password)
    set_web_password(tmp_path, 'operator', password)
    async with gateway(tmp_path, monkeypatch) as (client, origin):
        owner = await login(client, origin, 'operator', password)
        alex = await login(client, origin, 'alex', password)
        other = await login(client, origin, 'other', password)
        mine = (await (await client.post('/new', headers=alex, json={})).json())['id']
        foreign = (await (await client.post('/new', headers=other, json={})).json())['id']
        response = await client.post('/auth/password-login', json={'username': 'alex', 'password': password})
        assert response.status == 200
        client.session.cookie_jar.clear()
        token = (await response.json())['access_token']
        bearer = {'Authorization': 'Bearer ' + token}
        assert (await (await client.get('/api/auth/me', headers=bearer)).json())['role'] == 'standard'
        assert (await client.get('/api/sessions/' + foreign + '/messages', headers=bearer)).status == 404
        assert (await client.get('/api/sessions/' + mine + '/messages', headers=bearer)).status == 200
        assert (await client.get('/api/tools', headers=bearer)).status == 403
        assert (await client.get('/v1/sessions', headers={**owner, **bearer})).status == 401
        legacy_member = 'jaeger_web_session=' + alex['Cookie'].split('=', 1)[1]
        mixed = {'Cookie': legacy_member + '; ' + owner['Cookie']}
        assert (await client.get('/v1/sessions', headers=mixed)).status == 401
        assert (await client.get('/v1/sessions', headers={**alex, 'Authorization': 'Bearer invalid'})).status == 401
        assert (await client.get('/v1/sessions', headers={'Cookie': alex['Cookie'] + '; ' + owner['Cookie']})).status == 401
        assert (await client.get('/v1/sessions', headers=bearer)).status == 403
        ticket = (await (await client.post('/api/auth/ws-ticket', headers=bearer)).json())['ticket']
        protocols = ('hermes-gateway-v1', 'hermes-gateway-ticket.' + ticket)
        with pytest.raises(WSServerHandshakeError) as mixed:
            await client.ws_connect('/api/ws', protocols=protocols, headers=owner)
        assert mixed.value.status == 401
        async with client.ws_connect('/api/ws', protocols=protocols) as ws:
            assert (await ws.receive_json())['params']['event'] == 'gateway.ready'
            for method, code in [('session.history', 4004), ('terminal.open', 4003)]:
                await ws.send_json({'id': 1, 'method': method, 'params': {'session_id': foreign}})
                assert (await ws.receive_json())['error']['code'] == code
            await ws.send_json({'id': 2, 'method': 'session.list', 'params': {}})
            assert [s['id'] for s in (await ws.receive_json())['result']['sessions']] == [mine]
            with closing(standard_portal.database(root)) as db:
                db.execute("UPDATE members SET role='guest' WHERE name='alex'")
            await ws.send_json({'id': 3, 'method': 'session.list'})
            assert (await ws.receive(timeout=4)).data == 1008
        assert (await client.get('/api/sessions', headers=bearer)).status == 401
        assert (await client.post('/threads', headers=alex, json={})).status == 401
        with pytest.raises(WSServerHandshakeError):
            await client.ws_connect('/api/ws', protocols=protocols)


@pytest.mark.asyncio
@pytest.mark.parametrize('username', ['alex', 'operator'])
async def test_member_native_pkce_rotation(tmp_path, monkeypatch, username):
    password = secrets.token_urlsafe(20)
    salt = secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=16384, r=8, p=1)
    digest = f'scrypt$16384$8$1${base64.b64encode(salt).decode()}${base64.b64encode(key).decode()}'
    cfg = tmp_path / 'phone-login.yaml'
    cfg.write_text(f"dashboard:\n  basic_auth:\n    username: operator\n    password_hash: '{digest}'\n")
    monkeypatch.setenv('JAEGER_PHONE_HERMES_CONFIG', str(cfg))
    standard_portal.add(tmp_path / 'standard', 'alex', password)
    async with gateway(tmp_path, monkeypatch) as (client, _):
        status = await (await client.get('/api/status')).json()
        assert 'native_pkce' in status['auth_flows']
        params = {'redirect_uri': 'http://127.0.0.1:9876/cb', 'state': 'state', 'code_challenge_method': 'S256',
                  'code_challenge': 'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM'}
        form = await (await client.get('/auth/native/authorize', params=params)).text()
        broker = re.search(r'name=broker value="([^"]+)"', form)[1]
        result = await client.post('/auth/native/finish', data={'broker': broker, 'username': username, 'password': password},
                                   allow_redirects=False)
        assert result.status == 302
        code = parse_qs(urlsplit(result.headers['Location']).query)['code'][0]
        body = {'code': code, 'code_verifier': 'dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk'}
        pair = await (await client.post('/auth/native/token', json=body)).json()
        assert (await client.post('/auth/native/token', json=body)).status == 400
        original = {'Authorization': 'Bearer ' + pair['access_token']}
        refresh = {'refresh_token': pair['refresh_token']}
        new = await (await client.post('/auth/native/refresh', json=refresh)).json()
        assert (await client.post('/auth/native/refresh', json=refresh)).status == 401
        assert new['user_id'] == 'basic:' + username
        if username == 'operator':
            headers = {'Authorization': 'Bearer ' + new['access_token']}
            assert (await client.get('/api/auth/me', headers=headers)).status == 200
            assert (await client.get('/v1/sessions', headers=headers)).status == 401
            return
        assert (await client.get('/api/profiles', headers=original)).status == 401
        current = {'Authorization': 'Bearer ' + new['access_token']}
        assert (await (await client.get('/api/profiles', headers=current)).json())['install_id'] == status['install_id']
        assert (await client.get('/v1/sessions', headers=current)).status == 403
        assert (await client.post('/auth/logout', headers=current, allow_redirects=False)).status == 302
        assert (await client.get('/api/profiles', headers=current)).status == 401


@pytest.mark.asyncio
async def test_account_management_is_not_owner_or_history_access(tmp_path, monkeypatch):
    password = secrets.token_urlsafe(20)
    set_web_password(tmp_path, 'operator', password)
    async with gateway(tmp_path, monkeypatch) as (client, origin):
        path = '/web/members'
        owner = await login(client, origin, 'operator', password)
        assert (await client.get(path)).status == 401

        async def manage(actor, **form):
            return (await client.post(path, data=form, headers=actor, allow_redirects=False)).status

        for role in ('admin', 'guest', 'standard'):
            assert await manage(owner, action='create', name=role, role=role, password=password) == 303
        assert await manage(owner, action='create', name='operator', role='guest', password=password) == 403
        assert await manage(owner, action='role', name='guest', role='owner') == 403
        admin = await login(client, origin, 'admin', password)
        guest = await login(client, origin, 'guest', password)
        standard = await login(client, origin, 'standard', password)
        for headers, role in ((owner, 'owner'), (admin, 'admin'), (guest, 'guest'), (standard, 'standard')):
            assert (await (await client.get('/web/me', headers=headers)).json())['role'] == role
        assert (await client.get('/v1/sessions', headers=admin)).status == 403
        assert (await client.get(path, headers=standard)).status == 403
        assert (await client.get(path, headers=guest)).status == 403
        assert (await client.post('/memory', headers=guest, json={'memory': 'blocked'})).status == 403
        assert (await client.post('/memory', headers=standard, json={'memory': 'private notes'})).status == 200
        assert (await client.post('/memory', headers={**standard, 'X-Jaeger-Member': 'guest'}, json={'memory': 'mixed'})).status == 401
        page = await (await client.get(path, headers=admin)).text()
        assert 'guest' in page and 'private notes' not in page and 'operator' not in page
        assert await manage(admin, action='role', name='guest', role='admin') == 403
        assert await manage(admin, action='disable', name='admin') == 403
        assert await manage(admin, action='disable', name='operator') == 403
        assert await manage(guest, action='disable', name='standard') == 403
        assert await manage({**admin, 'Origin': 'https://invalid.example'}, action='disable', name='guest') == 403
        assert await manage(admin, action='disable', name='guest') == 303
        assert await manage(admin, action='enable', name='guest') == 303
        assert (await client.get('/web/me', headers=guest)).status == 401
        assert await manage(owner, action='role', name='admin', role='standard') == 303
        assert (await client.get(path, headers=admin)).status == 401
        assert await manage(owner, action='role', name='standard', role='guest') == 303
        downgraded = await login(client, origin, 'standard', password)
        assert (await (await client.post('/state', headers=downgraded, json={})).json())['memory'] == ''
