"""Restricted phone listener sharing the Gateway's existing canonical chat handler."""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from pathlib import Path
import secrets
import time

from aiohttp import web

from .routes_hermes_iphone_bridge import _load_basic_auth_config, verify_scrypt_password
from .contracts import ContractValidationError
from .phone_protocol import CHAT_READS, transcript
from .phone_session_usage import with_session_usage
from .phone_ws_rpc_dispatch import EXTENDED_PHONE_WS_METHODS
from .routes_helpers import ACTOR_KEY, SCOPES_KEY

_LOG = logging.getLogger(__name__)

CHAT_WS = web.AppKey("jaeger_chat_socket", object)
PHONE_SESSIONS = web.AppKey("phone_session_list", object)
PHONE = web.AppKey("phone_session", object)
PHONE_METHODS = CHAT_READS | frozenset({
    "connectors.accounts", "mcp.servers.list", "delegation.status",
    "session.close", "session.active_list", "model.options", "projects.list", "projects.tree", "display.status", "groups.capabilities", "groups.list",
    "ping", "client.capabilities", "gateway.capabilities", "client.hello", "runtime.describe", "profiles.list", "session.create", "session.resume", "session.list",
    "session.history", "session.events.since", "prompt.submit", "prompt.stop", "prompt.steer",
    "request.respond", "approval.respond", "session.activate",
    "prompt.replace_queued", "clarify.lock", "clarify.respond",
}) | EXTENDED_PHONE_WS_METHODS


class PhoneListener:
    def __init__(self, store, handler, *, session_list=None, login_config="", login_device=""):
        self.session_list = session_list
        self.login_device = login_device
        self.config = Path(login_config) if login_device and login_config else None
        self.attempts = deque()
        self.login_lock = asyncio.Lock()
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
            app.router.add_get("/", self.landing)
            app.router.add_get("/api/sessions/{session_id}/mutation-snapshot", self.snapshot)
            app.router.add_get("/api/sessions/{session_id}/messages", self.messages)
            app.router.add_get("/api/status", self.status)
            app.router.add_get("/api/health", self.status)
            app.router.add_get("/api/auth/providers", self.providers)
            app.router.add_post("/auth/password-login", self.login)
            app.router.add_get("/api/auth/me", self.me)
            app.router.add_get("/api/profiles", self.profiles)
            app.router.add_get("/api/profiles/active", self.active_profile)
            app.router.add_get("/api/sessions", self.list_sessions)
            app.router.add_get("/api/profiles/projects/tree", self.projects)
            app.router.add_get("/api/chat/workspaces", self.workspaces)
            app.router.add_get("/api/skills", self.empty_catalog)
            app.router.add_get("/api/cron/jobs", self.empty_catalog)
            app.router.add_get("/api/dashboard/plugins/hub", self.plugins)
            app.router.add_get("/api/plugins/kanban/boards", self.boards)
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

    async def landing(self, request):
        return web.Response(text="JaegerAI phone beta is online. Use this address in Direct mode in the Hermes Agent app.",
                            headers={"Cache-Control": "no-store"})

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

    def _config_revision(self):
        if self.config is None:
            return None
        try:
            stat = self.config.stat()
            return stat.st_ino, stat.st_mtime_ns, stat.st_size
        except OSError:
            logging.getLogger(__name__).debug('Linked login configuration is unavailable')
            return None

    def _check_login(self, name, password):
        if self.config:
            revision = self._config_revision()
            config = _load_basic_auth_config(self.config) if revision else {}
            username, verifier = config.get("username"), config.get("password_hash")
            if username and verifier and secrets.compare_digest(name.encode(), username.encode()):
                binding = self.store.chat_binding(self.login_device)
                if binding and verify_scrypt_password(password, verifier) and revision == self._config_revision():
                    return self.login_device, binding, revision
                return None
        if name == self.login_device:
            return None
        binding = self.store.authenticate_chat(name, password)
        return (name, binding, None) if binding else None

    async def login(self, request):
        if request.content_type != "application/json":
            raise web.HTTPBadRequest()
        body = await request.json()
        if not isinstance(body, dict) or body.get("provider") != "basic":
            raise web.HTTPUnauthorized()
        name, password = body.get("username"), body.get("password")
        if not isinstance(name, str) or not isinstance(password, str) or not name or not password:
            raise web.HTTPUnauthorized()
        async with self.login_lock:
            now = time.monotonic()
            while self.attempts and self.attempts[0] <= now - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 20:
                raise web.HTTPTooManyRequests(headers={"Retry-After": "60"})
            login = await asyncio.to_thread(self._check_login, name, password)
            if not login:
                self.attempts.append(now)
                raise web.HTTPUnauthorized()
        did, binding, revision = login
        self.prune()
        token = secrets.token_urlsafe(32)
        expires = time.time() + 86400
        self.sessions[token] = (did, binding, expires, revision)
        result = web.json_response(dict(ok=True, next="/", access_token=token, token_type="Bearer", expires_at=expires),
                                   headers={"Cache-Control": "no-store"})
        result.set_cookie("jaeger_phone", token, secure=True, httponly=True, samesite="Strict", max_age=86400)
        return result

    def bearer(self, request):
        auth = request.headers.get("Authorization", "")
        return auth[7:] if auth.startswith("Bearer ") else request.cookies.get("jaeger_phone", "")

    async def authenticated(self, token):
        session = self.sessions.get(token)
        if session and session[3] and session[3] != self._config_revision():
            self.sessions.pop(token, None)
            raise web.HTTPUnauthorized()
        if session and session[2] > time.time() and await asyncio.to_thread(self.store.valid_chat, *session[:2]):
            return session[0]
        raise web.HTTPUnauthorized()

    async def me(self, request):
        token = self.bearer(request)
        did = await self.authenticated(token)
        return web.json_response(dict(user_id=did, display_name="Paired iPhone", provider="basic",
                                      email="", org_id="", expires_at=int(self.sessions[token][2])))

    async def empty_catalog(self, request):
        await self.authenticated(self.bearer(request))
        return web.json_response([])

    async def plugins(self, request):
        await self.authenticated(self.bearer(request))
        return web.json_response(dict(plugins=[], orphan_dashboard_plugins=[], providers=dict(
            memory_provider="", memory_options=[], context_engine="", context_options=[])))

    def request_profile(self, request):
        key = request.query.get("profile") or "default"
        if key != "default" and not getattr(self, "specialist_access", False):
            raise web.HTTPNotFound()
        if key != "default":
            try:
                self.session_list.directory.select({"profile": key})
            except ContractValidationError as exc:
                raise web.HTTPNotFound() from exc
        return key

    async def active_profile(self, request):
        await self.authenticated(self.bearer(request))
        key = self.request_profile(request)
        return web.json_response({"active": key, "current": key})

    async def list_sessions(self, request):
        did = await self.authenticated(self.bearer(request))
        if self.session_list is None:
            raise web.HTTPServiceUnavailable()
        try:
            limit = min(100, max(1, int(request.query.get("limit", "50"))))
            offset = max(0, min(1000000, int(request.query.get("offset", "0"))))
            min_messages = max(0, int(request.query.get("min_messages", "0")))
        except ValueError:
            raise web.HTTPBadRequest() from None
        try:
            profile = self.request_profile(request)
            listing = await asyncio.to_thread(self.session_list, did, "session.list", dict(
                limit=limit, offset=offset, profile=profile, search=request.query.get("search", "")))
        except ContractValidationError as exc:
            raise web.HTTPNotFound() from exc
        rows = [dict(id=s["session_id"], session_id=s["session_id"], title=s["title"],
                     created_at=self._as_epoch(s["created_at"]), started_at=self._as_epoch(s["created_at"]),
                     last_active=self._as_epoch(s["updated_at"]),
                     profile=profile, source="web", is_default_profile=profile == "default", preview="",
                     is_active=s["execution_state"] != "idle", archived=bool(s["archived"]),
                     pinned=bool(s["pinned"]), unread=bool(s.get("unread", False)),
                     message_count=s.get("message_count") or 0)
                for s in listing["sessions"]
                if (s.get("message_count") or 0) >= min_messages]
        rows = [with_session_usage(row) for row in rows]
        more = listing["next_offset"] is not None
        return web.json_response(dict(sessions=rows, storage={}, limit=limit, offset=offset,
                                      total=offset + len(rows) + int(more), has_more=more))

    async def snapshot(self, request):
        did = await self.authenticated(self.bearer(request))
        if self.session_list is None:
            raise web.HTTPServiceUnavailable()
        sid = request.match_info["session_id"]
        try:
            result = await asyncio.to_thread(self.session_list, did, "session.resume",
                                             dict(session_id=sid, profile=self.request_profile(request), subscribe=False, include_messages=False))
            row = result["handle"]
        except ContractValidationError as exc:
            if exc.code != 4004:
                raise web.HTTPBadRequest() from exc
            row = {}
        return web.json_response(dict(session_id=sid, exists=bool(row), project_id=None,
                                      runtime_revision=row.get("revision", 0),
                                      runtime_generation=row.get("execution_generation")),
                                 headers={"Cache-Control": "no-store"})

    async def messages(self, request):
        did = await self.authenticated(self.bearer(request))
        if self.session_list is None:
            raise web.HTTPServiceUnavailable()
        sid = request.match_info["session_id"]
        try:
            limit = min(500, max(1, int(request.query.get("limit", "200"))))
            offset = max(0, min(1000000, int(request.query.get("offset", "0"))))
            order = request.query.get("order", "latest" if not {"limit", "offset"}.intersection(request.query) else "oldest")
            if order not in ("latest", "oldest"):
                raise web.HTTPBadRequest()
            page = await asyncio.to_thread(self.session_list, did, "session.history",
                                           dict(session_id=sid, profile=self.request_profile(request), limit=limit, offset=offset, order=order))
        except ContractValidationError as exc:
            raise web.HTTPNotFound() from exc
        except ValueError:
            raise web.HTTPBadRequest() from None
        rows = [dict(row, session_id=sid, observed=0, active=1, compacted=0)
                for row in transcript(page["messages"])]
        return web.json_response(dict(session_id=sid, profile=page.get("profile", "default"), messages=rows,
                                      pagination=dict(limit=limit, order=order, offset=offset, returned=len(rows),
                                                      has_more=page["has_older"], total=page["total"])),
                                 headers={"Cache-Control": "no-store"})

    async def projects(self, request):
        await self.authenticated(self.bearer(request))
        # The paired chat scope does not share Mac folders or repository discovery.
        return web.json_response(dict(projects=[], active_id=None, scoped_session_ids=[], errors=[]))

    async def boards(self, request):
        await self.authenticated(self.bearer(request))
        # A chat pairing cannot browse the owner's Kanban boards.
        return web.json_response(dict(boards=[], current=""))

    async def workspaces(self, request):
        await self.authenticated(self.bearer(request))
        return web.json_response(dict(workspaces=[], projects=[], repos=[], default_cwd="", home="", scan_enabled=False))

    @staticmethod
    def _as_epoch(val):
        if isinstance(val, (int, float)):
            return float(val)
        if isinstance(val, str) and val.strip():
            from datetime import datetime
            try:
                return datetime.fromisoformat(val.replace("Z", "+00:00")).timestamp()
            except ValueError:
                _LOG.debug("Ignoring non-ISO timestamp value in profile listing: %r", val)
                return 0.0
        return 0.0

    async def profile_listing(self, device_id, *, include_sessions=True):
        """One paired Gateway profile. Never enumerate unrelated Hermes accounts or home paths."""
        profile = dict(name="default", display_name="JaegerAI", bot_title="Jaeger", is_default=True,
                       path="", model="", provider="", description="JaegerAI on this Mac",
                       has_env=True, gateway_running=True, ui_meta={},
                       skill_count=0, previous_names=[], has_avatar=False)
        if include_sessions and self.session_list:
            # The main chat is the stable target of the agent card, independent of recent chats.
            home = await asyncio.to_thread(self.session_list, device_id, "phone.home", {})
            profile.update(model=home["model"], provider=home["provider"])
            if home["chat"]:
                chat = home["chat"]
                profile["canonical_session"] = dict(
                    id=chat["session_id"], resolved_id=chat["session_id"], root_title=chat["title"],
                    title=chat["title"], started_at=self._as_epoch(chat["created_at"]),
                    last_active=self._as_epoch(chat["updated_at"]),
                    message_count=chat.get("message_count") or 0, preview="")
                profile["canonical_session"] = with_session_usage(profile["canonical_session"])
            listing = await asyncio.to_thread(self.session_list, device_id, "session.list", dict(limit=1))
            if listing["sessions"]:
                latest = listing["sessions"][0]
                profile["last_session"] = dict(id=latest["session_id"], title=latest["title"], preview="",
                                               message_count=latest["message_count"] or 0,
                                               started_at=self._as_epoch(latest["created_at"]),
                                               last_active=self._as_epoch(latest["updated_at"]))
                profile["last_session"] = with_session_usage(profile["last_session"])
        return dict(profiles=[profile], unfinished_deletes=[], bot_mode_protocol=True, install_id=self.install_id)

    async def profiles(self, request):
        device_id = await self.authenticated(self.bearer(request))
        return web.json_response(await self.profile_listing(device_id), headers={"Cache-Control": "no-store"})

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
