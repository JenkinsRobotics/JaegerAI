"""Member-only HTTP/WS router, sharing the existing phone discovery and PKCE broker.

There is no second listening application. The owner adapter owns authorization
requests until a username selects a member account. Only a pending challenge
crosses that boundary, never tokens, stores, handlers or owner runtime state.
"""
import json

from aiohttp import web

from . import standard_auth, standard_phone
from .standard_portal import MEMBER_PREFIX

_MEMBER_AUTH_FIELDS = {
    '/auth/password-login': 'username', '/auth/native/finish': 'username',
    '/auth/native/token': 'code', '/auth/native/refresh': 'refresh_token',
}


def member_ticket(request):
    protocols = request.headers.get('Sec-WebSocket-Protocol', '').split(',')
    return request.query.get('ticket', '').startswith(MEMBER_PREFIX) or any(
        p.strip().startswith('hermes-gateway-ticket.' + MEMBER_PREFIX) for p in protocols
    )


class MemberPhone:
    def __init__(self, app, members, login, install_id):
        self.members = members
        self.login = login
        self.brokers = {}
        private = web.Application()
        self.auth = standard_auth.register(
            private, login._origin, members.login, members.resolve, members.revoke,
            install_id=install_id, prefix=MEMBER_PREFIX, role=members.role, brokers=self.brokers,
        )
        standard_phone.register(private, self.auth, members.chats, install_id=install_id, ticket_prefix=MEMBER_PREFIX)
        self.router = private.router
        self.router.freeze()
        app[PHONE_ACCESS] = self

    async def sign_in(self, request, pending):
        """Called inside the existing login rate limiter. None means owner protocol."""
        field = _MEMBER_AUTH_FIELDS.get(request.path)
        if not field or request.method != 'POST':
            return None
        if request.content_length is None or request.content_length > 16384:
            raise web.HTTPBadRequest()
        if request.path == '/auth/native/finish':
            if request.content_type != 'application/x-www-form-urlencoded':
                raise web.HTTPBadRequest()
            data = dict(await request.post())
        else:
            raw = await request.read()
            if not raw.strip():
                return None
            try:
                data = json.loads(raw)
            except (ValueError, RecursionError):
                raise web.HTTPBadRequest() from None
        if not isinstance(data, dict):
            raise web.HTTPBadRequest()
        value = standard_auth._field(data, field).strip()
        if field == 'username':
            if not self.members.contains(value):
                return None
        elif not value.startswith(MEMBER_PREFIX):
            return None
        if not self.login._trusted_transport(request):
            raise web.HTTPForbidden()
        if request.headers.getall('Origin', []) not in ([], [self.login._origin(request)]):
            raise web.HTTPForbidden()
        if request.path == '/auth/native/finish':
            broker = standard_auth._field(data, 'broker')
            item = pending.pop(broker, None)
            if item:
                self.brokers[broker] = standard_auth._Pending(**item)
        request[standard_auth.LOGIN_BODY] = data
        return await self.handle(request)

    async def handle(self, request):
        match = await self.router.resolve(request)
        if match.http_exception is not None:
            raise web.HTTPForbidden()
        # The parent router may use {session_id} or a catch-all instead of {sid}.
        request.match_info.update(match)
        return await match.handler(request)


PHONE_ACCESS = web.AppKey('member_phone_access', MemberPhone)
