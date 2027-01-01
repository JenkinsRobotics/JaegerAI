"""Owner-only Nexus reads. Do not dispatch arbitrary gateway operations."""
import asyncio
import json

from aiohttp import web

from .routes_helpers import SCOPES_KEY, is_owner_actor, owner_local_only
from .routes_settings import _unique


async def owner_body(request):
    if not is_owner_actor(request) or '*' not in request.get(SCOPES_KEY, ()):
        raise web.HTTPForbidden()
    if request.method == 'GET':
        return {}
    if request.content_type != 'application/json':
        raise web.HTTPUnsupportedMediaType()
    raw = await request.content.readexactly(request.content_length) if request.content_length is not None and 0 < request.content_length <= 8192 else b''
    try:
        data = json.loads(raw.decode('utf8'), object_pairs_hook=_unique)
    except (ValueError, RecursionError):
        raise web.HTTPBadRequest() from None
    if not isinstance(data, dict):
        raise web.HTTPBadRequest()
    return data


def register_navigation_routes(app, store, *, inbox=None, readers=None, plugin_runtime=None):
    from .navigation_inbox import read_inbox

    async def handle(request):
        body = await owner_body(request)
        try:
            if request.method == 'GET':
                status = {'ok': True}
                if inbox is not None:
                    status['inbox_unread'] = await asyncio.to_thread(inbox.unread_count)
                return web.json_response(status)
            if request.path.endswith('/action'):
                if body.get("id") == "market" and body.get("action") == "install" and plugin_runtime is not None:
                    if not owner_local_only(request):
                        raise web.HTTPForbidden()
                    data = body.get("input")
                    if (set(body) != {"id", "action", "input"} or not isinstance(data, dict)
                            or set(data) != {"kind", "id"} or data["kind"] != "plugins"
                            or not isinstance(data["id"], str)):
                        raise ValueError
                    try:
                        plugin = await asyncio.to_thread(plugin_runtime.install, data["id"])
                    except FileExistsError as exc:
                        raise web.HTTPConflict() from exc
                    return web.json_response({"ok": True, "id": plugin["id"], "installed": plugin["installed"]})
                if inbox is None or body.get('id') != 'inbox' or body.get('action') != 'read':
                    raise NotImplementedError
                data = body.get('input')
                if (set(body) != {'id', 'action', 'input'} or not isinstance(data, dict)
                        or set(data) != {'delivery_id', 'session_id', 'unread'} or data['unread'] is not False
                        or not all(isinstance(data[k], str) and data[k].strip() for k in ('session_id', 'delivery_id'))):
                    raise ValueError
                receipt = await asyncio.to_thread(inbox.mark_read, delivery_id=data['delivery_id'], session_id=data['session_id'])
                return web.json_response({**receipt, 'ok': True})
            if set(body) != {'id', 'params'} or not isinstance(body['params'], dict) or not isinstance(body['id'], str):
                raise ValueError
            source = store
            if body['id'] == 'inbox' and inbox is not None:
                reader, source = read_inbox, inbox
            elif body['id'] in ('agents', 'routines', 'connections', 'market') and readers is not None and body['id'] in readers:
                reader = readers[body['id']]
            elif body['id'] == 'market':
                from .navigation_market import read_market as reader
            elif body['id'] == 'library':
                from .navigation_library import read_library as reader
            else:
                raise NotImplementedError
            payload = await asyncio.to_thread(reader, source, body['params'])
            return web.json_response({**payload, 'ok': True})
        except NotImplementedError:
            return web.json_response({'ok': False, 'error': 'unsupported'}, status=501)
        except ValueError:
            return web.json_response({'ok': False, 'error': 'Invalid navigation request'}, status=400)
        except KeyError:
            raise web.HTTPNotFound() from None

    app.router.add_get('/v1/navigation/status', handle, allow_head=False)
    app.router.add_post('/v1/navigation/read', handle)
    app.router.add_post('/v1/navigation/action', handle)
