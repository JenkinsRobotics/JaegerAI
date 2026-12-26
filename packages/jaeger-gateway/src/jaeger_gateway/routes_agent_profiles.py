"""Gateway-local owner profiles. No Office roles, default changes or chat provisioning."""
import asyncio
import json
import sqlite3
import unicodedata
from uuid import uuid4

from aiohttp import web

from . import native_identity
from .routes_helpers import SCOPES_KEY, is_owner_actor
from .routes_navigation import owner_body
from .store import GatewayStore


def _profiles(store: GatewayStore) -> list[dict[str, str]]:
    with store._connect() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                          "AND name='nexus_agent_profiles'").fetchone():
            return []
        return [dict(row) for row in db.execute(
            'SELECT agent_id, name FROM nexus_agent_profiles ORDER BY rowid')]


def _create(store: GatewayStore, name: str, identity=None) -> dict[str, str]:
    agent_id = f'profile-{uuid4().hex}'
    key = unicodedata.normalize('NFKC', name).casefold()
    with store._connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('CREATE TABLE IF NOT EXISTS nexus_agent_profiles ('
                   'agent_id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE)')
        db.execute('INSERT INTO nexus_agent_profiles(agent_id, name, name_key) VALUES (?, ?, ?)',
                   (agent_id, name, key))
        if identity:
            native_identity.save(db, agent_id, identity)
        return dict(db.execute('SELECT agent_id, name FROM nexus_agent_profiles WHERE agent_id=?',
                               (agent_id,)).fetchone())


def register_agent_profile_routes(app: web.Application, store: GatewayStore) -> None:
    """Register alongside the specialist roster, after gateway authentication."""
    async def profiles(request: web.Request) -> web.Response:
        body = await owner_body(request)
        if request.query or (request.method == 'GET' and request.can_read_body):
            raise web.HTTPBadRequest()
        if request.method == 'GET':
            return web.json_response({'ok': True, 'agents': await asyncio.to_thread(_profiles, store)},
                                     headers={'Cache-Control': 'private, no-store'})
        try:
            identity = native_identity.validate(body.pop('identity', {}))
        except ValueError:
            raise web.HTTPBadRequest() from None
        name = body.get('name')
        if (set(body) != {'name'} or not isinstance(name, str) or not 1 <= len(name) <= 80
                or name != name.strip() or not name.isprintable() or name in {'.', '..'}
                or '/' in name or '\\' in name):
            return web.json_response({'ok': False, 'error': 'Invalid profile name'}, status=400)
        try:
            agent = await asyncio.to_thread(_create, store, name, identity)
        except sqlite3.IntegrityError:
            return web.json_response({'ok': False, 'error': 'Profile already exists'}, status=409)
        return web.json_response({'ok': True, 'agent': agent}, status=201)

    async def identity(request):
        body = await owner_body(request)
        key = request.match_info['agent_id']
        result = await asyncio.to_thread(native_identity.load, store, key)
        if not result:
            raise web.HTTPNotFound()
        agent, data = result
        if request.method == 'POST':
            if set(body) != {'identity'}:
                raise web.HTTPBadRequest()
            try:
                data = native_identity.defaults(agent) | native_identity.validate(body['identity'])
            except ValueError:
                raise web.HTTPBadRequest() from None

            def persist():
                with store._connect() as db:
                    native_identity.save(db, key, data)
            await asyncio.to_thread(persist)
        return web.json_response({'ok': True, 'agent_id': key, 'identity': data},
                                 headers={'Cache-Control': 'private, no-store'})

    path = '/v1/agent-profiles/{agent_id}/identity'
    app.router.add_get(path, identity, allow_head=False)
    app.router.add_post(path, identity)

    @web.middleware
    async def owner_roster(request, handler):
        response = await handler(request)
        if (request.method == 'GET' and request.path == '/v1/agents' and response.status == 200
                and is_owner_actor(request) and '*' in request.get(SCOPES_KEY, ())):
            roster = json.loads(response.body)
            if roster.get('ok') is True and isinstance(roster.get('agents'), list):
                roster['agents'].extend(await asyncio.to_thread(_profiles, store))
                response.text = json.dumps(roster)
                response.headers['Cache-Control'] = 'private, no-store'
        return response

    app.middlewares.append(owner_roster)
    app.router.add_get('/v1/agent-profiles', profiles, allow_head=False)
    app.router.add_post('/v1/agent-profiles', profiles)
