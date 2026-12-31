"""Gateway-local owner profiles. No Office roles, default changes or chat provisioning."""
import asyncio
import json
import sqlite3
import unicodedata
from uuid import uuid4

from aiohttp import web

from jaeger_memory import SpecialistMemoryStore

from . import native_identity
from .routes_helpers import SCOPES_KEY, is_owner_actor
from .routes_teammates import _resolve_roster, register_teammate_routes
from .runtime_modules.specialist_memory_identity import (
    canonical_specialist_id,
    delete_specialist_note,
    owner_memory_overview,
    recall_specialist_notes,
)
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
        roster = _resolve_roster(app, store)
        result = await asyncio.to_thread(native_identity.load, store, key, roster=roster)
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
                seen = {
                    str(row.get('agent_id') or row.get('id') or '').strip()
                    for row in roster['agents']
                    if isinstance(row, dict)
                }
                for profile in await asyncio.to_thread(_profiles, store):
                    pid = str(profile.get('agent_id') or '').strip()
                    if pid and pid not in seen:
                        roster['agents'].append(profile)
                        seen.add(pid)
                response.text = json.dumps(roster)
                response.headers['Cache-Control'] = 'private, no-store'
        return response

    app.middlewares.append(owner_roster)
    app.router.add_get('/v1/agent-profiles', profiles, allow_head=False)
    app.router.add_post('/v1/agent-profiles', profiles)

    memory_store = SpecialistMemoryStore(store.db_path.parent)

    async def specialist_memory(request: web.Request) -> web.Response:
        body = await owner_body(request)
        agent_id = request.match_info['agent_id']
        try:
            memory_id = canonical_specialist_id(agent_id)
        except ValueError:
            raise web.HTTPBadRequest() from None
        if request.method == 'GET':
            q = str(request.query.get('q') or '').strip()
            category = str(request.query.get('category') or '').strip()
            try:
                limit = int(request.query.get('limit') or 50)
            except ValueError:
                raise web.HTTPBadRequest() from None
            try:
                notes = await asyncio.to_thread(
                    recall_specialist_notes, memory_store, memory_id, query=q, category=category, limit=limit,
                )
            except ValueError:
                raise web.HTTPBadRequest() from None
            return web.json_response(
                {'ok': True, 'agent_id': agent_id, 'specialist_id': memory_id, 'notes': [n.to_dict() for n in notes]},
                headers={'Cache-Control': 'private, no-store'},
            )
        content = body.get('content')
        if not isinstance(content, str) or not content.strip():
            return web.json_response({'ok': False, 'error': 'content is required'}, status=400)
        key = str(body.get('key') or '').strip()
        category = str(body.get('category') or 'note').strip() or 'note'
        raw_tags = body.get('tags') or ()
        tags = tuple(str(t) for t in raw_tags) if isinstance(raw_tags, list) else ()
        try:
            note = await asyncio.to_thread(
                memory_store.record,
                memory_id,
                content,
                key=key,
                category=category,
                tags=tags,
                source='owner',
            )
        except ValueError as exc:
            return web.json_response({'ok': False, 'error': str(exc)}, status=400)
        return web.json_response(
            {'ok': True, 'agent_id': agent_id, 'specialist_id': memory_id, 'note': note.to_dict()},
            status=201,
            headers={'Cache-Control': 'private, no-store'},
        )

    async def delete_specialist_memory(request: web.Request) -> web.Response:
        if not is_owner_actor(request) or '*' not in request.get(SCOPES_KEY, ()):
            raise web.HTTPForbidden()
        agent_id = request.match_info['agent_id']
        note_id = request.match_info['note_id']
        try:
            memory_id = canonical_specialist_id(agent_id)
            deleted = await asyncio.to_thread(delete_specialist_note, memory_store, memory_id, note_id)
        except ValueError:
            raise web.HTTPBadRequest() from None
        if not deleted:
            raise web.HTTPNotFound()
        return web.json_response(
            {'ok': True, 'agent_id': agent_id, 'deleted': note_id},
            headers={'Cache-Control': 'private, no-store'},
        )


    async def specialist_memory_overview(request: web.Request) -> web.Response:
        await owner_body(request)
        if request.query:
            raise web.HTTPBadRequest()
        specialists = await asyncio.to_thread(owner_memory_overview, memory_store)
        return web.json_response(
            {'ok': True, 'specialists': specialists},
            headers={'Cache-Control': 'private, no-store'},
        )

    app.router.add_get('/v1/agent-profiles/memory', specialist_memory_overview, allow_head=False)
    mem_path = '/v1/agent-profiles/{agent_id}/memory'
    app.router.add_get(mem_path, specialist_memory, allow_head=False)
    app.router.add_post(mem_path, specialist_memory)
    app.router.add_delete(mem_path + '/{note_id}', delete_specialist_memory)
    register_teammate_routes(app, store)

