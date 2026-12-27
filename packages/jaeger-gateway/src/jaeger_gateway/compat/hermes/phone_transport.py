"""Restricted phone listener sharing the Gateway's existing canonical chat handler."""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from pathlib import Path
import secrets
import time
from typing import Any

from aiohttp import web

from .routes_hermes_iphone_bridge import _load_basic_auth_config, revision, verify_scrypt_password
from ...contracts import ContractValidationError
from .phone_protocol import CHAT_READS, transcript
from .phone_session_usage import with_session_usage
from .phone_ws_rpc_dispatch import EXTENDED_PHONE_WS_METHODS
from ...routes_helpers import ACTOR_KEY, SCOPES_KEY

_LOG = logging.getLogger(__name__)

CHAT_WS = web.AppKey("jaeger_chat_socket", object)
PHONE_SESSIONS = web.AppKey("phone_session_list", object)
PHONE: Any = web.RequestKey("phone_session", object) if hasattr(web, "RequestKey") else "phone_session"
PHONE_METHODS = CHAT_READS | frozenset({
    "connectors.accounts", "mcp.servers.list", "delegation.status",
    "session.close", "session.active_list", "model.options", "models.list", "projects.list", "projects.tree", "display.status", "groups.capabilities", "groups.list",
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
            app.router.add_get("/api/cron/jobs", self.cron_jobs)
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
        return revision(self.config)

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

    async def cron_jobs(self, request):
        await self.authenticated(self.bearer(request))
        if self.store is None or not callable(getattr(self.store, "list_scheduled_jobs", None)):
            return web.json_response([])
        import json as _json
        from .phone_api_cron import _collapse_series_rows, _format_job

        try:
            rows = await asyncio.to_thread(self.store.list_scheduled_jobs)
        except Exception:
            _LOG.debug("Failed to list scheduled jobs for /api/cron/jobs", exc_info=True)
            return web.json_response([])
        if not rows:
            return web.json_response([])
        norm_rows = []
        for r in rows:
            if not isinstance(r, dict):
                continue
            item = dict(r)
            if not isinstance(item.get("metadata"), dict) and isinstance(item.get("metadata_json"), str):
                try:
                    parsed = _json.loads(item["metadata_json"])
                    if isinstance(parsed, dict):
                        item["metadata"] = parsed
                except ValueError:
                    _LOG.debug("Ignoring malformed metadata_json on scheduled job %s", item.get("job_id"))
            norm_rows.append(item)
        formatted = [_format_job(row, completed_runs=cnt) for row, cnt in _collapse_series_rows(norm_rows, {})]
        return web.json_response(formatted, headers={"Cache-Control": "no-store"})

    async def plugins(self, request):
        await self.authenticated(self.bearer(request))
        return web.json_response(dict(plugins=[], orphan_dashboard_plugins=[], providers=dict(
            memory_provider="", memory_options=[], context_engine="", context_options=[])))

    def request_profile(self, request):
        key = (request.query.get("profile") or "default").strip() or "default"
        if key == "all":
            return "default"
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
            limit = min(100, max(0, int(request.query.get("limit", "20"))))
            offset = max(0, min(1000000, int(request.query.get("offset", "0"))))
            min_messages = max(0, int(request.query.get("min_messages", "0")))
        except ValueError:
            raise web.HTTPBadRequest() from None
        archived_mode = (request.query.get("archived") or "exclude").strip().lower()
        if archived_mode not in ("exclude", "only", "include"):
            raise web.HTTPBadRequest()
        order = (request.query.get("order") or "recent").strip().lower()
        if order not in ("recent", "created"):
            raise web.HTTPBadRequest()
        source_filter = (request.query.get("source") or "").strip()
        sources_filter = {s.strip() for s in (request.query.get("sources") or "").split(",") if s.strip()}
        if source_filter:
            sources_filter.add(source_filter)
        exclude_sources = {s.strip() for s in (request.query.get("exclude_sources") or "").split(",") if s.strip()}
        include_hidden = (request.query.get("include_hidden") or "").strip().lower() in ("1", "true", "yes")
        try:
            profile = self.request_profile(request)
            listing = await asyncio.to_thread(self.session_list, did, "session.list", dict(
                limit=500, offset=0, profile=profile, archived=archived_mode,
                include_hidden=include_hidden, search=request.query.get("search", "")))
        except ContractValidationError as exc:
            raise web.HTTPNotFound() from exc
        now = time.time()
        all_rows = []
        for s in listing["sessions"]:
            archived = bool(s.get("archived"))
            if archived_mode == "exclude" and archived:
                continue
            if archived_mode == "only" and not archived:
                continue
            msg_count = int(s.get("message_count") or 0)
            if msg_count < min_messages:
                continue
            src = str(s.get("source") or "local")
            if sources_filter and src not in sources_filter:
                continue
            if exclude_sources and src in exclude_sources:
                continue
            started = self._as_epoch(s.get("created_at"))
            last_active = self._as_epoch(s.get("updated_at") or s.get("created_at"))
            is_active = s.get("execution_state", "idle") != "idle" or (not archived and last_active > 0 and (now - last_active) < 300)
            sid = s["session_id"]
            row = dict(
                id=sid, session_id=sid, resolved_id=sid, _lineage_root_id=sid,
                title=s.get("title") or "", root_title=s.get("title") or "",
                created_at=started, started_at=started, last_active=last_active, last_active_at=last_active,
                ended_at=None, profile=profile, source=src,
                is_default_profile=profile == "default", model=str(s.get("model") or ""),
                preview=str(s.get("preview") or ""),
                is_active=is_active, archived=archived,
                is_home=bool(s.get("is_home")), is_dispatch=bool(s.get("is_dispatch")),
                hidden=bool(s.get("hidden") or s.get("is_home")),
                pinned=bool(s.get("pinned")), unread=bool(s.get("unread", False)),
                message_count=msg_count,
            )
            all_rows.append(with_session_usage(row))
        sort_key = "started_at" if order == "created" else "last_active"
        all_rows.sort(key=lambda r: float(r.get(sort_key) or 0.0), reverse=True)
        total = len(all_rows)
        rows = all_rows[offset:offset + limit] if limit > 0 else []
        more = (offset + len(rows)) < total
        _LOG.warning("[phone-http] GET /api/sessions profile=%s qkeys=%s -> %d/%d",
                     profile, sorted(request.query.keys()), len(rows), total)
        return web.json_response(dict(sessions=rows, storage={}, limit=limit, offset=offset,
                                      total=total, has_more=more))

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

    @staticmethod
    def _parse_before_cursor(raw: str | None) -> int | None:
        if not raw:
            return None
        text = raw.strip()
        if text.startswith("b:"):
            text = text[2:]
        try:
            val = int(text)
        except ValueError as exc:
            raise web.HTTPBadRequest() from exc
        if val <= 0:
            raise web.HTTPBadRequest()
        return val

    async def messages(self, request):
        did = await self.authenticated(self.bearer(request))
        if self.session_list is None:
            raise web.HTTPServiceUnavailable()
        sid = request.match_info["session_id"]
        try:
            raw_limit = request.query.get("limit")
            limit = min(500, max(1, int(raw_limit if raw_limit is not None else "50")))
            offset = max(0, min(1000000, int(request.query.get("offset", "0"))))
            before_cursor = self._parse_before_cursor(request.query.get("before_cursor") or request.query.get("before_id"))
            raw_order = request.query.get("order")
            if raw_order is not None and raw_order not in ("latest", "oldest"):
                raise web.HTTPBadRequest()
            latest_page = (
                raw_order == "latest"
                or before_cursor is not None
                or (raw_order is None and offset == 0)
            )
            order = raw_order or ("latest" if latest_page else "oldest")
            raw_preview = request.query.get("tool_preview_chars")
            tool_preview_chars = max(0, min(100_000, int(raw_preview))) if raw_preview not in (None, "") else None
            hist_params: dict = dict(
                session_id=sid, profile=self.request_profile(request),
                limit=limit, offset=0 if before_cursor is not None else offset, order=order,
            )
            if before_cursor is not None:
                hist_params["before_id"] = before_cursor
            page = await asyncio.to_thread(self.session_list, did, "session.history", hist_params)
        except ContractValidationError as exc:
            raise web.HTTPNotFound() from exc
        except ValueError:
            raise web.HTTPBadRequest() from None
        rows = [dict(row, session_id=sid, observed=0, active=1, compacted=0)
                for row in transcript(page["messages"])]
        if tool_preview_chars is not None and tool_preview_chars > 0:
            for row in rows:
                if row.get("role") == "tool" and isinstance(row.get("content"), str) and len(row["content"]) > tool_preview_chars:
                    truncated = row["content"][:tool_preview_chars] + "…"
                    row["content"] = truncated
                    row["text"] = truncated
        pagination: dict = dict(
            limit=limit, order=order, offset=page.get("offset", offset), returned=len(rows), total=page["total"],
        )
        if latest_page:
            has_more = bool(page.get("has_older"))
            first_id = rows[0].get("id") if rows else None
            pagination["has_more"] = has_more
            pagination["next_cursor"] = f"b:{first_id}" if (has_more and first_id is not None) else None
        else:
            pagination["has_more"] = bool(page.get("has_newer"))
        return web.json_response(dict(session_id=sid, profile=page.get("profile", "default"), messages=rows,
                                      pagination=pagination),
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
            canon_id = None
            if home["chat"]:
                chat = home["chat"]
                canon_id = chat["session_id"]
                msg_count = chat.get("message_count") or 0
                profile["canonical_session"] = dict(
                    id=canon_id, resolved_id=canon_id, is_home=True, is_dispatch=True, hidden=True,
                    root_title=chat["title"],
                    title=chat["title"], started_at=self._as_epoch(chat["created_at"]),
                    last_active=self._as_epoch(chat["updated_at"]),
                    message_count=msg_count, live_message_count=msg_count, preview=str(chat.get("preview") or ""))
                profile["canonical_session"] = with_session_usage(profile["canonical_session"])
            listing = await asyncio.to_thread(self.session_list, device_id, "session.list", dict(limit=10, min_messages=1))
            cands = listing.get("sessions") or []
            if not cands:
                fallback_listing = await asyncio.to_thread(self.session_list, device_id, "session.list", dict(limit=10))
                cands = fallback_listing.get("sessions") or []
            latest = next((s for s in cands if s.get("session_id") != canon_id), None)
            if latest:
                profile["last_session"] = dict(id=latest["session_id"], title=latest["title"],
                                               preview=str(latest.get("preview") or ""),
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
