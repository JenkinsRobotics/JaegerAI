"""Text-only Hermes phone wire adapter for the isolated member service.

Only the pure Swift session-row projector is shared with the main gateway.
The injected auth and chat store own identity, persistence and model access.
One in-flight text turn per socket; no retries, attachments, editing, owner
RPCs or cross-device fanout. A completed reply is one delta plus completion.
Replay covers the last 32 socket events; reconnect via resume/history. Message
IDs are one-based positions in the visible transcript, not storage row IDs.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from collections import Counter, deque
from time import monotonic

from aiohttp import WSMsgType, web

from .compat.hermes.phone_session_usage import with_session_usage


def _json(data):
    return web.json_response(data, headers={"Cache-Control": "no-store"})


def _number(value, maximum=1_000_000):
    if type(value) not in (int, str):
        raise web.HTTPBadRequest()
    try:
        return max(0, min(int(value), maximum))
    except ValueError:
        raise web.HTTPBadRequest() from None


def _row(thread):
    sid, title = thread["id"], thread["title"] or ""
    return with_session_usage(
        {
            "id": sid,
            "session_id": sid,
            "resolved_id": sid,
            "_lineage_root_id": sid,
            "title": title,
            "root_title": title,
            "message_count": thread["count"],
            "created_at": thread["created_at"],
            "last_active": thread["updated_at"],
            "source": "mobile",
            "profile": "default",
            "running": False,
        }
    )


def _profiles(rows, install_id):
    profile = {
        "name": "default",
        "display_name": "JaegerAI",
        "bot_title": "Jaeger",
        "is_default": True,
        "path": "",
        "model": "",
        "provider": "",
        "description": "Private chat",
        "has_env": False,
        "gateway_running": True,
        "ui_meta": {},
        "skill_count": 0,
        "previous_names": [],
        "has_avatar": False,
    }
    if rows:
        # Without a separate home API the oldest surviving thread anchors the bot card.
        main = min(rows, key=lambda row: (row["created_at"], row["id"]))
        profile["canonical_session"] = dict(main, live_message_count=main["message_count"])
        profile["last_session"] = next((r for r in rows if r != main), main)
    return {"profiles": [profile], "unfinished_deletes": [], "bot_mode_protocol": True, "install_id": install_id}


def _listing(rows, params, *, sidebar=False):
    limit = _number(params.get("recents_limit" if sidebar else "limit", params.get("limit", 20)), 100)
    offset = _number(params.get("offset", 0))
    minimum = 1 if sidebar else _number(params.get("min_messages", 0))
    order, archived = params.get("order", "recent"), params.get("archived", "exclude")
    search = params.get("search") or ""
    if (
        not isinstance(search, str)
        or order not in ("recent", "created")
        or archived not in ("only", "exclude", "include")
    ):
        raise web.HTTPBadRequest()
    rows = [
        r
        for r in rows
        if archived != "only" and r["message_count"] >= minimum and search.casefold() in r["title"].casefold()
    ]
    if order == "created":
        rows.sort(key=lambda r: r["created_at"], reverse=True)
    page = rows[offset : offset + limit]
    more = offset + len(page) < len(rows)
    if sidebar:
        return {
            "recents": {"sessions": page, "profiles_truncated": {"default": more}, "profiles_usage": {}},
            "cron": {"sessions": []},
            "messaging": {"sessions": [], "total": 0},
            "errors": [],
            "storage": {},
        }
    return {
        "sessions": page,
        "limit": limit,
        "offset": offset,
        "total": len(rows),
        "has_more": more,
        "profile_totals": {"default": len(rows)},
        "errors": [],
        "storage": {},
    }


def _check_profile(params):
    if any(params.get(k) not in (None, "", "default", "all") for k in ("profile", "recents_profile")):
        raise web.HTTPNotFound()


def _find(rows, sid):
    for row in rows:
        if row["id"] == sid:
            return row
    raise web.HTTPNotFound()


# Public transcript shape from compat/hermes/phone_protocol; never pass through
# storage records, hidden reasoning, tool output, or display metadata.
_NULL_FIELDS = dict.fromkeys(
    [
        "tool_call_id",
        "tool_calls",
        "tool_name",
        "effect_disposition",
        "token_count",
        "finish_reason",
        "reasoning",
        "reasoning_content",
        "reasoning_details",
        "codex_reasoning_items",
        "codex_message_items",
        "platform_message_id",
        "api_content",
        "display_kind",
        "display_metadata",
        "message_uid",
        "absorbed_message_uids",
        "tool_call_uids",
        "tool_call_uid",
    ]
)


def _history(sid, history, params, default_order=None):
    limit = max(1, _number(params.get("limit", 50), 500))
    offset = _number(params.get("offset", 0))
    cursor = params.get("before_cursor") or params.get("before_id") or params.get("cursor")
    if isinstance(cursor, str) and cursor.startswith("o:"):
        offset, cursor = _number(cursor[2:]), None
    order = params.get("order", default_order or ("oldest" if offset else "latest"))
    if order not in ("oldest", "latest"):
        raise web.HTTPBadRequest()
    history = [r for r in history if r["role"] in ("user", "assistant") and isinstance(r["content"], str)]
    total = len(history)
    if cursor is not None:
        before = _number(str(cursor).removeprefix("b:"))
        if not before:
            raise web.HTTPBadRequest()
        order, offset = "latest", max(0, total - before + 1)
    if order == "latest":
        end = max(0, total - offset)
        start = max(0, end - limit)
        more = start > 0
    else:
        start, end = offset, offset + limit
        more = end < total
    messages = [
        dict(
            _NULL_FIELDS,
            session_id=sid,
            id=i,
            row_id=i,
            role=r["role"],
            text=r["content"],
            content=r["content"],
            created_at=r["created_at"],
            timestamp=r["created_at"],
            observed=0,
            active=1,
            compacted=0,
        )
        for i, r in enumerate(history[start:end], start + 1)
    ]
    next_cursor = f"b:{start + 1}" if order == "latest" else f"o:{end}"
    pagination = {
        "limit": limit,
        "order": order,
        "offset": offset,
        "returned": len(messages),
        "total": total,
        "has_more": more,
        "next_cursor": next_cursor if more else None,
    }
    return {"session_id": sid, "profile": "default", "messages": messages, "pagination": pagination}


def register(app, auth, chats, *, install_id=None, ticket_prefix=''):
    """Mount only authenticated, per-user chat routes on an aiohttp app."""
    install_id = install_id or secrets.token_hex(16)

    def rows(name):
        return sorted(map(_row, chats.threads(name)), key=lambda r: r["last_active"], reverse=True)

    async def read(request):
        name = auth(request)
        _check_profile(request.query)
        if request.path == "/api/chat/workspaces":
            return _json(
                {"workspaces": [], "projects": [], "repos": [], "default_cwd": "", "home": "", "scan_enabled": False}
            )
        if request.path == "/api/profiles/projects/tree":
            return _json({"projects": [], "active_id": None, "scoped_session_ids": [], "errors": []})
        if request.path == "/api/profiles/active":
            return _json({"active": "default", "current": "default"})
        sessions = rows(name)
        if request.path == "/api/profiles":
            return _json(_profiles(sessions, install_id))
        if "sid" in request.match_info:
            return _json(_find(sessions, request.match_info["sid"]))
        return _json(_listing(sessions, request.query, sidebar=request.path.endswith("/sidebar")))

    for path in (
        "/api/chat/workspaces",
        "/api/profiles/projects/tree",
        "/api/profiles",
        "/api/profiles/active",
        "/api/profiles/sessions",
        "/api/profiles/sessions/sidebar",
        "/api/sessions",
        "/api/sessions/{sid}",
    ):
        app.router.add_get(path, read)

    async def history(request):
        name = auth(request)
        _check_profile(request.query)
        sid = request.match_info["sid"]
        if request.path.endswith("/mutation-snapshot"):
            row = next((r for r in rows(name) if r["id"] == sid), None)
            return _json(
                {
                    "session_id": sid,
                    "exists": row is not None,
                    "project_id": None,
                    "runtime_revision": row["message_count"] if row else 0,
                    "runtime_generation": None,
                }
            )
        return _json(_history(sid, chats.history(name, sid), request.query))

    app.router.add_get("/api/sessions/{sid}/messages", history)
    app.router.add_get("/api/sessions/{sid}/mutation-snapshot", history)
    # Only retain the headers needed by auth, never the original HTTP transport.
    tickets = {}

    async def ticket(request):
        name = auth(request)
        if len(tickets) >= 256 or sum(entry[0] == name for entry in tickets.values()) >= 16:
            raise web.HTTPTooManyRequests()
        key = ticket_prefix + secrets.token_urlsafe(32)
        headers = {k: request.headers[k] for k in ("Authorization", "Cookie") if k in request.headers}
        timer = asyncio.get_running_loop().call_later(30, tickets.pop, key, None)
        tickets[key] = (name, headers, monotonic() + 30, timer)
        return _json({"ticket": key, "ttl_seconds": 30})

    async def upgrade(request):
        protocols = request.headers.get("Sec-WebSocket-Protocol", "").split(",")
        prefix = "hermes-gateway-ticket."
        key = next(
            (p.strip()[len(prefix) :] for p in protocols if p.strip().startswith(prefix)), request.query.get("ticket")
        )
        if key is not None:
            entry = tickets.pop(key, None)
            if not entry:
                raise web.HTTPUnauthorized()
            name, headers, expiry, timer = entry
            timer.cancel()
            if expiry <= monotonic():
                raise web.HTTPUnauthorized()
            if ticket_prefix and ('Authorization' in request.headers or '__Host-jaeger_standard_session' in request.cookies):
                if auth(request) != name:
                    raise web.HTTPUnauthorized()
            login = request.clone(headers=headers, rel_url="/api/auth/ws-ticket", method="POST")
        elif "Origin" not in request.headers and request.headers.get("Authorization", "").startswith("Bearer "):
            login = request.clone(headers={"Authorization": request.headers["Authorization"]})
            name = auth(login)
        else:
            raise web.HTTPUnauthorized()

        def verify():
            if auth(login) != name:
                raise web.HTTPUnauthorized()

        verify()
        _check_profile(request.query)
        ws = web.WebSocketResponse(protocols=("hermes-gateway-v1",), max_msg_size=65536, compress=False)
        await ws.prepare(request)
        phone = _Socket(ws, verify, install_id, name, chats, rows)
        await phone.run()
        return ws

    app.router.add_post("/api/auth/ws-ticket", ticket)
    app.router.add_get("/api/ws", upgrade, allow_head=False)


_METHODS = frozenset(
    {
        "client.capabilities",
        "client.hello",
        "gateway.capabilities",
        "runtime.describe",
        "ping",
        "profiles.list",
        "session.list",
        "session.active_list",
        "session.create",
        "session.resume",
        "session.activate",
        "session.close",
        "session.history",
        "session.transcript",
        "session.events.since",
        "prompt.submit",
    }
)


class _Socket:
    def __init__(self, ws, verify, install_id, name, chats, rows):
        self.install_id, self.name, self.chats, self.rows = install_id, name, chats, rows
        self.attached = set()
        self.ws, self.verify = ws, verify
        # Reconnect starts a new replay epoch; durable recovery is session.resume.
        self.epoch = secrets.randbits(48) or 1
        self.events = deque(maxlen=32)
        self.sequence = Counter()
        self.turn = None
        self.busy = None

    async def event(self, kind, payload, sid=None):
        self.verify()
        params = {
            "event": kind,
            "type": kind,
            "seq": 0,
            "authority_epoch": self.epoch,
            "timestamp_ms": int(time.time() * 1000),
            "payload": payload,
        }
        if sid:
            self.sequence[sid] += 1
            params.update(session_id=sid, seq=self.sequence[sid], execution_generation=0)
            self.events.append(params)
            if sid not in self.attached:
                return
        await self.ws.send_json({"jsonrpc": "2.0", "method": "event", "params": params})

    async def run(self):
        try:
            await self.event(
                "gateway.ready",
                {
                    "skin": {},
                    "change_events": False,
                    "heartbeat": False,
                    "resumed_handshake": False,
                    "session_authority": False,
                    "replay_epoch": str(self.epoch),
                },
            )
            while not self.ws.closed:
                try:
                    msg = await self.ws.receive(timeout=2)
                except TimeoutError:
                    self.verify()
                    continue
                if msg.type != WSMsgType.TEXT:
                    break
                self.verify()
                await self.respond(msg.data)
        except web.HTTPUnauthorized:
            await self.ws.close(code=1008)
        finally:
            if self.turn:
                self.turn.cancel()
                await asyncio.gather(self.turn, return_exceptions=True)

    async def respond(self, raw):
        reply = {"jsonrpc": "2.0", "id": None}
        try:
            frame = json.loads(raw)
            if (
                not isinstance(frame, dict)
                or frame.get("jsonrpc", "2.0") != "2.0"
                or not isinstance(frame.get("method"), str)
                or type(frame.get("id")) not in (str, int)
            ):
                reply["error"] = {"code": -32600, "message": "Invalid request"}
            else:
                reply["id"] = frame["id"]
                params = frame.get("params")
                reply["result"] = self.rpc(frame["method"], {} if params is None else params)
        except (ValueError, RecursionError):
            reply["error"] = {"code": -32700, "message": "Invalid JSON"}
        except web.HTTPBadRequest:
            reply["error"] = {"code": -32602, "message": "Invalid chat parameters"}
        except web.HTTPNotFound:
            reply["error"] = {"code": 4004, "message": "Chat or profile unavailable"}
        except web.HTTPConflict:
            reply["error"] = {"code": 4009, "message": "A turn is in progress"}
        except web.HTTPForbidden:
            reply["error"] = {"code": 4003, "message": "Not available on this phone"}
        except web.HTTPUnauthorized:
            raise
        except Exception:  # noqa: BLE001 - never expose store/provider exception text on the wire
            logging.getLogger(__name__).debug('Member RPC failed', exc_info=True)
            reply["error"] = {"code": -32603, "message": "Chat unavailable"}
        self.verify()
        await self.ws.send_json(reply)
        if "result" in reply and frame["method"] == "prompt.submit":
            self.busy = params["session_id"]
            self.attached.add(self.busy)
            text = params.get("text", params.get("prompt")).strip()
            await self.event("message.start", {}, self.busy)
            self.turn = asyncio.create_task(self.complete(self.busy, text))

    def rpc(self, method, p):
        if method not in _METHODS:
            raise web.HTTPForbidden()
        if not isinstance(p, dict):
            raise web.HTTPBadRequest()
        _check_profile(p)
        if method == "ping":
            return {"pong": True}
        if method == "client.capabilities":
            return {
                "server_requests": [],
                "declines_not_shown": False,
                "canonical_clarify_batch": False,
                "client_activity": False,
                "project_sessions_paging": False,
                "device_bridge": False,
            }
        if method == "gateway.capabilities":
            return {"per_session_exclusive_submit": False, "resumed_handshake": False}
        if method == "client.hello":
            return {
                "instance_id": self.install_id,
                "authority_epoch": self.epoch,
                "server_requests_enabled": False,
                "replays": [],
                "open_requests": [],
            }
        if method == "runtime.describe":
            return {
                "protocol": "jaeger-gateway-v1",
                "instance_id": self.install_id,
                "authority_epoch": self.epoch,
                "profile_id": "default",
                "gateway_version": "standard",
                "default_model": "",
                "extensions": [],
                "methods": sorted(_METHODS),
                "capabilities": sorted(_METHODS),
                "subsystems": [],
                "session_create": {"sources": ["mobile"], "parameters": ["profile"]},
            }

        sid = p.get("session_id")
        if method == "session.create":
            if any(
                p.get(k)
                for k in ("session_id", "messages", "parent_session_id", "cwd_explicit", "hidden", "room_plumbing")
            ):
                raise web.HTTPForbidden()
            _number(p.get("message_limit", 50), 500)  # validate before writing
            sid = self.chats.new(self.name)
        rows = self.rows(self.name)
        if method == "profiles.list":
            return _profiles(rows if p.get("include_sessions", True) else [], self.install_id)
        if method in ("session.list", "session.active_list"):
            live = method == "session.active_list" or p.get("scope") == "live"
            if live:
                rows = [
                    dict(
                        r,
                        current=r["id"] == p.get("current_session_id"),
                        running=r["id"] == self.busy,
                        status="working" if r["id"] == self.busy else "idle",
                    )
                    for r in rows
                    if r["id"] in self.attached
                ]
            if p.get("cursor"):
                p = dict(p, offset=str(p["cursor"]).removeprefix("off:"))
            page = _listing(rows, p)
            end = page["offset"] + len(page["sessions"])
            return {
                "scope": "live" if live else "stored",
                "sessions": page["sessions"],
                "next_cursor": f"off:{end}" if page["has_more"] and page["sessions"] else None,
            }
        if not isinstance(sid, str) or not sid:
            raise web.HTTPBadRequest()
        row = _find(rows, sid)
        if method == "session.close":
            closed = sid in self.attached
            self.attached.discard(sid)
            return {"closed": closed, "messages": []}
        if method in ("session.create", "session.resume", "session.activate"):
            return self.snapshot(row, p, method)
        if method in ("session.history", "session.transcript"):
            page = _history(
                sid, self.chats.history(self.name, sid), p, "oldest" if method == "session.transcript" else None
            )
            if method == "session.transcript":
                return {
                    "session_id": sid,
                    "rows": [dict(m, row_kind="message") for m in page["messages"]],
                    "next_cursor": page["pagination"]["next_cursor"],
                    "reset": not p.get("cursor"),
                }
            return {"messages": page["messages"], "count": len(page["messages"])}
        if method == "session.events.since":
            after = _number(p.get("last_seen", p.get("after_seq", 0)))
            events = [e for e in self.events if e["session_id"] == sid and e["seq"] > after]
            latest = self.sequence[sid]
            epoch = str(self.epoch)
            gap = str(p.get("replay_epoch", epoch)) != epoch or after + len(events) != latest
            if gap:
                events = []
            return {
                "events": events,
                "count": len(events),
                "latest_seq": latest,
                "last_sequence": latest,
                "epoch": epoch,
                "replay_epoch": epoch,
                "truncated": gap,
                "snapshot_required": gap,
                "open_requests": [],
            }
        if method == "prompt.submit":
            text = p.get("text", p.get("prompt"))
            if not isinstance(text, str) or not text.strip() or len(text) > 4000:
                raise web.HTTPBadRequest()
            if any(p.get(k) for k in ("images", "hosted_images", "attachments", "files")) or any(
                "truncate" in k for k in p
            ):
                raise web.HTTPForbidden()
            if self.busy:
                raise web.HTTPConflict()
            return {"status": "streaming"}
        raise web.HTTPForbidden()

    async def complete(self, sid, text):
        try:
            self.verify()
            try:
                async with asyncio.timeout(180):
                    history = await self.chats.send(self.name, sid, text)
                last = history[-1]
                answer = last["content"] if last["role"] == "assistant" else None
                if not isinstance(answer, str) or not answer:
                    raise ValueError("Missing reply")
            except web.HTTPUnauthorized:
                raise
            except Exception:  # noqa: BLE001 - always terminate an admitted turn with a public error
                logging.getLogger(__name__).debug('Member turn failed', exc_info=True)
                await self.event("message.complete", {"text": "", "status": "error", "error": "Chat failed"}, sid)
                return
            await self.event("message.delta", {"text": answer}, sid)
            await self.event("message.complete", {"text": answer, "status": "complete"}, sid)
        except web.HTTPUnauthorized:
            await self.ws.close(code=1008)
        except ConnectionError:
            logging.getLogger(__name__).debug('Member socket disconnected')
        finally:
            self.busy = None

    def snapshot(self, row, p, method):
        sid = row["id"]
        omit = (
            method == "session.activate"
            or p.get("include_messages") is False
            or any(p.get(k) for k in ("lazy", "omit_messages", "defer_history"))
        )
        messages = (
            []
            if omit
            else _history(sid, self.chats.history(self.name, sid), {"limit": p.get("message_limit", 50)})["messages"]
        )
        self.attached.add(sid)
        running = self.busy == sid
        info = {
            "model": "",
            "provider": "",
            "profile": "default",
            "profile_id": "default",
            "profile_name": "default",
            "desktop_protocol": "2",
            "stored_session_id": sid,
            "title": row["title"],
            "running": running,
            "archived": False,
            "started_at": row["started_at"],
            "last_active_at": row["last_active"],
        }
        return {
            "session_id": sid,
            "stored_session_id": sid,
            "session_key": sid,
            "messages": messages,
            "info": info,
            "message_count": row["message_count"],
            "running": running,
            "authority_epoch": self.epoch,
            "replay_epoch": str(self.epoch),
            "last_sequence": self.sequence[sid],
            "subscription_id": f"sub_{sid}",
            "revision": max(1, row["message_count"]),
            "execution_generation": 0,
            "pending": [],
            "prompts": [],
            "status": "working" if running else "idle",
            "started_at": row["started_at"],
            "resumed": sid,
            "messages_omitted": omit,
        }
