"""Market shortcuts are preferences, never installations."""
import asyncio

from aiohttp import web

from .routes_navigation import owner_body

KEYS = ('market', 'office', 'mac', 'logs', 'feed', 'creator', 'developer', 'robotics')


def register_market_sidebar_routes(app, store):
    with store._connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS nexus_shortcuts (name TEXT PRIMARY KEY)')

    def apply(body):
        with store._connect() as db:
            if not body:
                names = {row[0] for row in db.execute('SELECT name FROM nexus_shortcuts')}
                return {'ids': [name for name in KEYS if name in names]}
            sql = ('INSERT OR IGNORE INTO nexus_shortcuts(name) VALUES(?)' if body['added']
                   else 'DELETE FROM nexus_shortcuts WHERE name=?')
            db.execute(sql, (body['id'],))
            return body

    async def handle(request):
        body = await owner_body(request)
        if request.method == 'PUT' and (set(body) != {'id', 'added'} or body['id'] not in KEYS
                                        or type(body['added']) is not bool):
            raise web.HTTPBadRequest()
        return web.json_response({'ok': True, **await asyncio.to_thread(apply, body)})

    app.router.add_get('/v1/market/sidebar', handle, allow_head=False)
    app.router.add_put('/v1/market/sidebar', handle)
