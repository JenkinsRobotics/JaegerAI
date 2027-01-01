"""Select a private handler *before* any owner, loopback, compatibility or WS shortcut.

The prefix only selects a verifier. It never grants access. A recognizable member
credential (including a stale one) cannot fall through to any other verifier.
"""
from pathlib import Path

from aiohttp import web

from .member_admin import manage
from .member_phone import MemberPhone, member_ticket
from .standard_auth import _COOKIE as MEMBER_COOKIE
from .standard_portal import MEMBER_PREFIX, service
from .web_login import LEGACY_WEB_COOKIE, WebLogin

PHONE_COOKIE = 'jaeger_hermes_session'
PRIVATE_POSTS = frozenset({'/threads', '/new', '/state', '/chat', '/memory', '/password', '/logout'})
NO_STORE = {'Cache-Control': 'no-store'}


def _credential(request, members):
    # Don't let an explicit bearer, owner cookie or query token override a restricted identity.
    headers = request.headers
    # Mapping-style cookie access discards earlier duplicate names. Reject
    # ambiguous inputs before either the owner or member verifier sees them.
    selected = WebLogin.browser_cookie(request)
    names = (selected, PHONE_COOKIE, MEMBER_COOKIE)
    seen = set()
    for line in headers.getall('Cookie', []):
        for pair in line.split(';'):
            name = pair.partition('=')[0].strip()
            if name in names or name == LEGACY_WEB_COOKIE:
                if name in seen:
                    raise web.HTTPUnauthorized()
                seen.add(name)
    if seen and len(headers.getall('Cookie', [])) > 1:
        raise web.HTTPUnauthorized()
    credentials = [v.partition(' ')[2].strip() for v in headers.getall('Authorization', [])]
    credentials.extend(headers.getall('X-Jaeger-Token', []))
    credentials.extend(request.query.getall('token', []))
    credentials.extend(request.cookies[k] for k in names if k in request.cookies)
    # A live restricted identity on this origin cannot be masked by a new cookie.
    legacy = request.cookies.get(LEGACY_WEB_COOKIE)
    if selected != LEGACY_WEB_COOKIE and members and legacy in members.browser_origins:
        if members.browser_origins[legacy] == WebLogin._origin(request):
            credentials.append(legacy)
    member = next((c for c in credentials if c.startswith(MEMBER_PREFIX)), None)
    if member and any(c != member for c in credentials):
        raise web.HTTPUnauthorized()
    return member


class UnifiedAccess:
    def __init__(self, app, login: WebLogin, static_dir: Path | None, store):
        self.login = login
        self.static_dir = static_dir
        root = login.state_dir / 'standard'
        self.members = service(root) if login.serves_ui or (root / 'members.db').exists() else None
        self.store = store
        self.phone = None
        if self.members:
            from .compat.hermes.phone_ws_rpc_dispatch import PHONE_INSTALL_ID_KEY
            if PHONE_INSTALL_ID_KEY in app:
                self.phone = MemberPhone(app, self.members, login, app[PHONE_INSTALL_ID_KEY])
            # Also lock API-only embeddings once a member store is configured.
            login.serves_ui = True
            app.on_cleanup.append(self.cleanup)
        app[ACCESS] = self

    async def cleanup(self, _app):
        if self.members:
            self.members.db.close()

    async def browser_login(self, request, username, password):
        if not self.members:
            raise web.HTTPUnauthorized()
        token = await self.members.login(username, password)
        previous = request.cookies.get(self.login.browser_cookie(request), '')
        self.members.revoke(previous)
        self.login.revoke_browser(previous)
        self.members.browser_origins[token] = self.login._origin(request)
        response = web.HTTPSeeOther('/', headers=NO_STORE)
        response.set_cookie(self.login.cookie_name(request), token, httponly=True, samesite='Strict',
                            secure=self.login._is_https(request), path='/', max_age=43200)
        response.del_cookie(PHONE_COOKIE, path='/')
        response.del_cookie(MEMBER_COOKIE, path='/', secure=True)
        raise response

    def document(self, path):
        from .routes_nexus_ui import nexus_ui_dir

        root = nexus_ui_dir() or self.static_dir
        if not root:
            raise web.HTTPServiceUnavailable(text='Nexus member build missing')
        root = root.resolve()
        if path in ('/', '/index.html', '/standard.html'):
            asset = root / 'standard.html'
        elif path == '/jaeger-mark.svg' or path.startswith(('/assets/', '/fonts/')):
            asset = (root / path[1:]).resolve()
            if root not in asset.parents or asset.suffix not in {'.js', '.css', '.woff2', '.ttf', '.svg'}:
                raise web.HTTPForbidden()
        else:
            raise web.HTTPForbidden()
        if not asset.is_file() or asset.is_symlink():
            raise web.HTTPServiceUnavailable(text='Nexus member build missing')
        return web.FileResponse(asset, headers={**NO_STORE, 'X-Content-Type-Options': 'nosniff',
            'Content-Security-Policy': "default-src 'none'; connect-src 'self'; script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"})

    def reserved(self):
        from .compat.hermes.phone_login import select_config
        from .web_login import _load_portal_basic_auth

        names = {self.login._credentials()[0].get('username')}
        if self.phone:
            names.add(_load_portal_basic_auth(select_config(self.store, None))[0].get('username'))
        return names

    async def account(self, request, token):
        if not self.login._trusted_transport(request) or not self.login._same_origin(request):
            raise web.HTTPForbidden()

        def identity():
            if token:
                if not self.members:
                    raise web.HTTPUnauthorized()
                name = self.members.resolve(token)
                return name, self.members.role(name)
            session = self.login._session(request)
            if not session:
                raise web.HTTPUnauthorized()
            return session.username, 'owner'

        name, role = identity()
        if request.path == '/web/me' and request.method == 'GET':
            return web.json_response({'username': name, 'role': role}, headers=NO_STORE)
        if request.path == '/web/members' and self.members:
            return await manage(request, self.members, lambda: identity()[1], self.reserved)
        raise web.HTTPForbidden()

    async def dispatch(self, request):
        path = request.path
        if path == '/web/login' and request.method in ('GET', 'POST'):
            return await self.login.login(request)
        if path == '/login' and request.method == 'GET' and self.members and self.members.configured():
            return await self.login.login(request)
        cookie_name = self.login.browser_cookie(request)
        token = _credential(request, self.members)
        ticket = path == '/api/ws' and member_ticket(request)
        if ticket and (cookie_name in request.cookies or PHONE_COOKIE in request.cookies
                       or 'X-Jaeger-Token' in request.headers or 'token' in request.query
                       or ('Authorization' in request.headers and not token)):
            raise web.HTTPUnauthorized()
        if not token and not ticket:
            if path in ('/web/members', '/web/me'):
                return await self.account(request, None)
            if path in PRIVATE_POSTS and request.method == 'POST' and self.members:
                raise web.HTTPUnauthorized()
            return None
        if not self.members or not self.login._trusted_transport(request):
            raise web.HTTPUnauthorized()
        if len(request.headers.getall('Origin', [])) > 1:
            raise web.HTTPForbidden()
        if token not in self.members.browser_origins:
            if not self.phone or not self.login.policy.ws_enabled and path == '/api/ws':
                raise web.HTTPForbidden()
            if 'Origin' in request.headers and not self.login._same_origin(request):
                raise web.HTTPForbidden()
            if not ticket or token:
                self.phone.auth(request)
            if path.startswith('/api/') or path in ('/auth/logout', '/auth/status'):
                return await self.phone.handle(request)
            raise web.HTTPForbidden()
        if not self.login._same_origin(request):
            raise web.HTTPForbidden()
        if self.members.browser_origins.get(token) != self.login._origin(request) or request.cookies.get(cookie_name) != token:
            raise web.HTTPUnauthorized()
        name = self.members.resolve(token)
        if request.headers.get('X-Jaeger-Member', name) != name:
            raise web.HTTPUnauthorized()
        if path in ('/web/members', '/web/me'):
            return await self.account(request, token)
        if request.method == 'POST':
            if path == '/web/logout':
                self.members.revoke(token)
                response = web.HTTPSeeOther('/web/login', headers=NO_STORE)
                response.del_cookie(cookie_name, path='/', secure=self.login._is_https(request))
                raise response
            if path in PRIVATE_POSTS:
                if not 0 < (request.content_length or 0) <= 32768:
                    raise web.HTTPBadRequest()
                response = await self.members.api(request, token)
                response.headers.update(NO_STORE)
                if path in ('/logout', '/password'):
                    response.del_cookie(cookie_name, path='/', secure=self.login._is_https(request))
                return response
        if request.method in ('GET', 'HEAD') and 'Upgrade' not in request.headers:
            if path == '/health':
                return web.json_response({'ok': True, 'account_name': name, 'role': self.members.role(name)}, headers=NO_STORE)
            return self.document(path)
        raise web.HTTPForbidden()


ACCESS = web.AppKey('unified_access', UnifiedAccess)
