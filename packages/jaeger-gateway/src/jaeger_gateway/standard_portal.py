"""Private account store and chat handlers. Never initialize the owner runtime here."""

import asyncio
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from collections import deque
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from aiohttp import ClientSession, ClientTimeout, web

ROLES = frozenset({'admin', 'standard', 'guest'})
MEMBER_PREFIX = 'jm.'


def database(root):
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.stat().st_mode & 0o077:
        raise PermissionError("Private directory required")
    db = sqlite3.connect(root / "members.db", timeout=15.0, isolation_level=None)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA busy_timeout=5000")
    db.execute(
        "CREATE TABLE IF NOT EXISTS members(name TEXT PRIMARY KEY, verifier BLOB NOT NULL, memory TEXT DEFAULT '', history TEXT DEFAULT '[]')"
    )
    columns = {row[1] for row in db.execute('PRAGMA table_info(members)')}
    if 'role' not in columns:
        db.execute("ALTER TABLE members ADD COLUMN role TEXT NOT NULL DEFAULT 'standard'")
    if 'enabled' not in columns:
        db.execute('ALTER TABLE members ADD COLUMN enabled INTEGER NOT NULL DEFAULT 1')
    if 'generation' not in columns:
        db.execute('ALTER TABLE members ADD COLUMN generation INTEGER NOT NULL DEFAULT 0')
    db.execute('''CREATE TRIGGER IF NOT EXISTS invalidate_member_sessions
                  AFTER UPDATE OF role, enabled, verifier ON members BEGIN
                  UPDATE members SET generation=OLD.generation+1 WHERE name=OLD.name; END''')
    return db


def derive(password, salt):
    return salt + hashlib.scrypt(
        password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=192 << 20
    )


def validate_account(name, password):
    if (
        not re.fullmatch(r"[a-z][a-z0-9_-]{1,31}", name)
        or not 14 <= len(password) <= 128 or not password.strip()
    ):
        raise ValueError("Invalid account details")


def add(root, name, password, *, role='standard'):
    validate_account(name, password)
    if role not in ROLES:
        raise ValueError('Invalid member role')
    with closing(database(root)) as db:
        db.execute(
            "INSERT INTO members(name,verifier,role) VALUES (?,?,?)",
            (name, derive(password, os.urandom(16)), role),
        )


@dataclass(frozen=True)
class MemberService:
    db: sqlite3.Connection
    login: Callable
    resolve: Callable
    revoke: Callable
    api: Callable
    chats: object
    lock: asyncio.Lock
    browser_origins: dict

    def configured(self):
        return bool(self.db.execute('SELECT 1 FROM members LIMIT 1').fetchone())

    def contains(self, name):
        return bool(self.db.execute('SELECT 1 FROM members WHERE name=?', (name,)).fetchone())

    def role(self, name):
        row = self.db.execute('SELECT role FROM members WHERE name=? AND enabled=1', (name,)).fetchone()
        if not row or row[0] not in ROLES:
            raise web.HTTPUnauthorized()
        return row[0]


def service(root, origin=None):
    db = database(root)
    sessions = {}
    browser_origins = {}
    attempts = deque()
    lock = asyncio.Lock()
    from .standard_chats import Chats

    chats = Chats(db, complete)
    dummy = os.urandom(80)

    async def login(username, password):
        if (
            not isinstance(username, str)
            or not isinstance(password, str)
            or len(password) > 128
        ):
            raise web.HTTPBadRequest()
        now = time.monotonic()
        for key, (_, expiry, _) in list(sessions.items()):
            if expiry <= now:
                revoke(key)
        while attempts and attempts[0] < now - 900:
            attempts.popleft()
        if len(attempts) >= 10 or len(sessions) >= 512:
            raise web.HTTPTooManyRequests()
        attempts.append(now)
        async with lock:
            row = db.execute(
                "SELECT verifier, role, generation FROM members WHERE name=? AND enabled=1", (username,)
            ).fetchone()
            expected = row[0] if row else dummy
            value = await asyncio.to_thread(derive, password, expected[:16])
            if not hmac.compare_digest(value, expected) or not row or row[1] not in ROLES:
                raise web.HTTPUnauthorized()
            if now in attempts:
                attempts.remove(now)
            token = (MEMBER_PREFIX if origin is None else '') + secrets.token_urlsafe(32)
            sessions[token] = (username, now + 43200, row)
            resolve(token)
            return token

    def revoke(token):
        sessions.pop(token, None)
        browser_origins.pop(token, None)

    def resolve(token):
        if not isinstance(token, str) or token not in sessions:
            raise web.HTTPUnauthorized()
        name, expiry, snapshot = sessions[token]
        if (
            expiry <= time.monotonic()
            or db.execute(
                "SELECT verifier, role, generation FROM members WHERE name=? AND enabled=1", (name,)
            ).fetchone() != snapshot
        ):
            revoke(token)
            raise web.HTTPUnauthorized()
        return name

    async def api(request, token=None):
        if (
            (origin is not None and request.headers.get("Origin") != origin)
            or request.content_type != "application/json"
        ):
            raise web.HTTPForbidden()
        try:
            data = await request.json()
        except ValueError:
            raise web.HTTPBadRequest() from None
        if not isinstance(data, dict) or not all(
            isinstance(v, str) for v in data.values()
        ):
            raise web.HTTPBadRequest()
        path = request.path
        if path == "/login":
            if set(data) != {"username", "password"}:
                raise web.HTTPBadRequest()
            token = await login(data["username"], data["password"])
            return web.json_response({"token": token, "role": members.role(resolve(token))})
        if token is None:
            auth = request.headers.get("Authorization", "")
            token = auth[7:] if auth.startswith("Bearer ") else ""
        name = resolve(token)
        role = members.role(name)
        fields = {
            "/password": {"password"},
            "/memory": {"memory"},
            "/chat": {"message"},
        }
        required = fields.get(path, set())
        if set(data) != required and not (
            path in ("/state", "/chat") and set(data) == required | {"id"}
        ):
            raise web.HTTPBadRequest()
        if path == "/logout":
            revoke(token)
        elif path == "/password":
            if not 14 <= len(data["password"]) <= 128:
                raise web.HTTPBadRequest()
            async with lock:
                value = await asyncio.to_thread(
                    derive, data["password"], os.urandom(16)
                )
                resolve(token)
                db.execute("UPDATE members SET verifier=? WHERE name=?", (value, name))
                for other in [key for key, session in sessions.items() if session[0] == name]:
                    revoke(other)
        elif path == "/memory":
            if role == 'guest':
                raise web.HTTPForbidden()
            memory = data["memory"]
            if len(memory) > 1600:
                raise web.HTTPBadRequest()
            db.execute("UPDATE members SET memory=? WHERE name=?", (memory, name))
        if path == "/threads":
            return web.json_response({"threads": chats.threads(name)})
        if path == "/new":
            return web.json_response({"id": chats.new(name)})
        if path in ("/state", "/chat"):
            key = data.get("id")
            if key is None:
                rows = chats.threads(name)
                key = rows[0]["id"] if rows else chats.new(name)
            if path == "/chat":
                history = await chats.send(name, key, data["message"])
                resolve(token)
                return web.json_response({"history": history})
            memory = db.execute(
                "SELECT memory FROM members WHERE name=?", (name,)
            ).fetchone()[0]
            return web.json_response(
                {
                    "username": name,
                    "role": role,
                    "memory": '' if role == 'guest' else memory,
                    "history": chats.history(name, key),
                }
            )
        return web.json_response({"ok": True})

    members = MemberService(db, login, resolve, revoke, api, chats, lock, browser_origins)
    return members


def app(root, origin):
    """Legacy standalone application factory for compatibility tests; no listener."""
    members = service(root, origin)
    db = members.db

    @web.middleware
    async def boundary(request, handler):
        if request.headers.get("Origin", origin) != origin:
            raise web.HTTPForbidden()
        return await handler(request)

    server = web.Application(client_max_size=32768, middlewares=[boundary])

    async def cleanup(_):
        db.close()

    server.on_cleanup.append(cleanup)

    async def headers(request, response):
        response.headers.update(
            {
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": "default-src 'none'; connect-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
            }
        )

    server.on_response_prepare.append(headers)
    for path in (
        "/login",
        "/state",
        "/logout",
        "/memory",
        "/chat",
        "/password",
        "/new",
        "/threads",
    ):
        server.router.add_post(path, members.api)
    from . import standard_auth, standard_phone

    db.execute("CREATE TABLE IF NOT EXISTS standard_install(id INTEGER PRIMARY KEY, value TEXT NOT NULL)")
    db.execute("INSERT OR IGNORE INTO standard_install VALUES(1, ?)", (secrets.token_hex(16),))
    install_id = db.execute("SELECT value FROM standard_install WHERE id=1").fetchone()[0]
    authenticate = standard_auth.register(server, origin, members.login, members.resolve, members.revoke, install_id=install_id)
    standard_phone.register(server, authenticate, members.chats, install_id=install_id)
    build = Path(os.environ.get("STANDARD_NEXUS_DIR", Path.home() / ".cache/jaeger/standard-nexus-v2"))
    assets = {"/": build / "standard.html", "/jaeger-mark.svg": build / "jaeger-mark.svg"}
    for folder in ("assets", "fonts"):
        for asset in (build / folder).glob("*"):
            if asset.is_file() and not asset.is_symlink() and asset.suffix in {".js", ".css", ".woff2", ".ttf"}:
                assets[f"/{folder}/{asset.name}"] = asset

    async def page(request):
        if not assets["/"].exists() and request.path == "/":
            raise web.HTTPServiceUnavailable(text="Nexus standard build missing")
        return web.FileResponse(assets[request.path])

    for path in assets:
        server.router.add_get(path, page)
    return server


async def complete(memory, history, turn):
    settings = json.loads(await asyncio.to_thread((Path.home() / ".omlx/settings.json").read_text))
    key = settings["auth"]["api_key"]
    system = (
        "You are Jaeger, a local chat assistant without tools, files or system access. User preferences: "
        + memory
    )
    messages = [{"role": "system", "content": system}]
    recent = []
    size = 0
    for item in reversed(history):
        size += len(item["content"])
        if size > 12000:
            break
        recent.append(item)
    messages.extend(reversed(recent[: len(recent) // 2 * 2]))
    messages.append(turn)
    body = {
        "model": os.environ["STANDARD_MODEL"],
        "messages": messages,
        "max_tokens": 1024,
        "stream": False,
    }
    async with (
        ClientSession(timeout=ClientTimeout(total=150)) as client,
        client.post(
            "http://127.0.0.1:8000/v1/chat/completions",
            json=body,
            headers={"Authorization": "Bearer " + key},
            allow_redirects=False,
        ) as response,
    ):
        if response.status != 200:
            raise ValueError("Model unavailable")
        answer = (await response.json())["choices"][0]["message"]["content"]
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("No answer")
        return answer
