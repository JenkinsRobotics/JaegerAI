"""Restricted phone listener sharing the Gateway's existing canonical chat handler."""
from __future__ import annotations

import asyncio
import secrets
import time

from aiohttp import web

from .routes_helpers import ACTOR_KEY, SCOPES_KEY

CHAT_WS = web.AppKey("jaeger_chat_socket", object)
PHONE = web.AppKey("phone_session", object)
PHONE_METHODS = frozenset({
    "client.hello", "runtime.describe", "profiles.list", "session.create", "session.resume", "session.list",
    "session.history", "session.events.since", "prompt.submit", "prompt.stop", "prompt.steer",
    "request.respond",
})


class PhoneListener:
    def __init__(self, store, handler):
        self.store, self.handler = store, handler
        self.sessions = {}
        self.tickets = {}
        self.runner = None
        self.lock = asyncio.Lock()
        self.sockets = set()
        self.install_id = None

    async def start(self, port=33419):
        async with self.lock:
            if self.runner:
                return
            self.install_id = await asyncio.to_thread(self.store.phone_install_id)
            app = web.Application(client_max_size=8192)
            app.router.add_get("/api/status", self.status)
            app.router.add_get("/api/health", self.status)
            app.router.add_get("/api/auth/providers", self.providers)
            app.router.add_post("/auth/password-login", self.login)
            app.router.add_get("/api/auth/me", self.me)
            app.router.add_get("/api/profiles", self.profiles)
            app.router.add_post("/api/auth/ws-ticket", self.ticket)
            app.router.add_get("/api/ws", self.upgrade)
            runner = web.AppRunner(app, access_log=None, shutdown_timeout=3)
            await runner.setup()
            try:
                await web.TCPSite(runner, "127.0.0.1", port).start()
            except OSError:
                await runner.cleanup()
                raise
            self.runner = runner

    async def stop(self, _app=None):
        for ws in list(self.sockets):
            await ws.close()
        if self.runner:
            await self.runner.cleanup()
            self.runner = None
        self.sessions.clear()
        self.tickets.clear()

    async def status(self, request):
        return web.json_response(dict(ok=True, gateway_running=True, gateway_state="running",
                                      auth_required=True, auth_providers=["basic"], auth_flows=["cookie"],
                                      backend="jaeger", version="0.0.9", experimental=True,
                                      install_id=self.install_id))

    async def providers(self, request):
        return web.json_response({"providers": [{"name": "basic", "label": "JaegerAI", "display_name": "JaegerAI", "supports_password": True}]})

    def prune(self):
        now = time.time()
        self.sessions = {k: v for k, v in self.sessions.items() if v[2] > now}
        self.tickets = {k: v for k, v in self.tickets.items() if v[1] > now}

    async def login(self, request):
        if request.content_type != "application/json":
            raise web.HTTPBadRequest()
        body = await request.json()
        if not isinstance(body, dict) or body.get("provider") != "basic":
            raise web.HTTPUnauthorized()
        did, key = str(body.get("username", "")), str(body.get("password", ""))
        binding = await asyncio.to_thread(self.store.authenticate_chat, did, key)
        if not binding:
            raise web.HTTPUnauthorized()
        self.prune()
        token = secrets.token_urlsafe(32)
        expires = time.time() + 86400
        self.sessions[token] = (did, binding, expires)
        result = web.json_response(dict(ok=True, next="/", access_token=token, token_type="Bearer", expires_at=expires),
                                   headers={"Cache-Control": "no-store"})
        result.set_cookie("jaeger_phone", token, secure=True, httponly=True, samesite="Strict", max_age=86400)
        return result

    def bearer(self, request):
        auth = request.headers.get("Authorization", "")
        return auth[7:] if auth.startswith("Bearer ") else request.cookies.get("jaeger_phone", "")

    async def authenticated(self, token):
        session = self.sessions.get(token)
        if session and session[2] > time.time() and await asyncio.to_thread(self.store.valid_chat, *session[:2]):
            return session[0]
        raise web.HTTPUnauthorized()

    async def me(self, request):
        did = await self.authenticated(self.bearer(request))
        return web.json_response(dict(user_id=did, display_name="Paired iPhone", provider="basic"))

    def profile_listing(self):
        """One paired Gateway profile. Never enumerate unrelated Hermes accounts or home paths."""
        profile = dict(name="default", display_name="JaegerAI", active=True, is_default=True,
                       path="", model="", provider="", description="JaegerAI on this Mac",
                       skill_count=0, previous_names=[], has_avatar=False)
        return dict(profiles=[profile], active="default", install_id=self.install_id)

    async def profiles(self, request):
        await self.authenticated(self.bearer(request))
        return web.json_response(self.profile_listing())

    async def ticket(self, request):
        token = self.bearer(request)
        await self.authenticated(token)
        self.prune()
        key = secrets.token_urlsafe(32)
        self.tickets[key] = (token, time.time() + 30)
        return web.json_response(dict(ticket=key, ttl_seconds=30), headers={"Cache-Control": "no-store"})

    async def upgrade(self, request):
        protocols = request.headers.get("Sec-WebSocket-Protocol", "").split(",")
        ticket = next((p.strip().split(".", 1)[1] for p in protocols
                       if p.strip().startswith("hermes-gateway-ticket.")), request.query.get("ticket"))
        if ticket:
            token, expires = self.tickets.pop(ticket, ("", 0))
            if expires <= time.time():
                raise web.HTTPUnauthorized()
        elif "Origin" not in request.headers and request.headers.get("Authorization", "").startswith("Bearer "):
            token = self.bearer(request)
        else:
            raise web.HTTPUnauthorized()
        did = await self.authenticated(token)
        request[ACTOR_KEY] = "owner:phone:" + did
        # This is the device-only chat socket. Never forward its identity to the HTTP admin surface.
        request[SCOPES_KEY] = frozenset({"chat", "phone:approve"})
        request[PHONE] = (self, token)
        return await self.handler(request)

    async def guard(self, ws, token):
        self.sockets.add(ws)
        try:
            while not ws.closed:
                await asyncio.sleep(1)
                await self.authenticated(token)
        except web.HTTPUnauthorized:
            await ws.close(code=1008, message=b"Pairing expired or revoked")
        finally:
            self.sockets.discard(ws)
