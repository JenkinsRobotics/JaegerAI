"""Hermes phone sign-in for standard accounts. No owner credentials or routes."""
import base64
import hashlib
import json
import logging
import re
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import time
from urllib.parse import parse_qsl, urlencode, urlsplit

from aiohttp import web

_TTL = 43200
_LIMIT = 256
_COOKIE = "__Host-jaeger_standard_session"
_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; "
            "style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"}


def _json(data: dict, status: int = 200) -> web.Response:
    return web.json_response(data, status=status, headers=_HEADERS)


@dataclass(frozen=True)
class _Session:
    key: str
    expires: float
    refresh: str = ""


@dataclass(frozen=True)
class _Pending:
    challenge: str
    redirect: str
    state: str
    expires: float


@dataclass(frozen=True)
class _Code:
    challenge: str
    session: _Session
    expires: float


def _matches_pkce(verifier: object, expected: str) -> bool:
    if not isinstance(verifier, str) or not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier):
        return False
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return secrets.compare_digest(challenge, expected)


def _loopback(uri: str) -> str | None:
    if (not uri.isascii() or not uri.isprintable() or any(c in uri for c in " #\\")):
        return None
    try:
        url = urlsplit(uri)
        port = url.port
    except ValueError:
        logging.getLogger(__name__).debug('Invalid loopback redirect')
        return None
    if url.scheme != "http" or url.hostname not in ("127.0.0.1", "::1"):
        return None
    host = "[::1]" if url.hostname == "::1" else "127.0.0.1"
    if url.netloc != host + (f":{port}" if port is not None else ""):
        return None
    if any(k in ("code", "state") for k, _ in parse_qsl(url.query, keep_blank_values=True)):
        return None
    return url._replace(path=url.path or "/").geturl()


def _credential(request: web.Request) -> str:
    header = request.headers.get("Authorization")
    if header is None:
        return request.cookies.get(_COOKIE, "")
    scheme, _, value = header.partition(" ")
    return value.strip() if scheme.lower() == "bearer" else ""


def _redirect(target: str) -> web.Response:
    return web.Response(status=302, headers={**_HEADERS, "Location": target})


def _page(broker: str = "") -> web.Response:
    action = "/auth/native/finish" if broker else "/auth/password-login"
    # Only a server-generated URL-safe nonce is interpolated. No JavaScript required.
    hidden = f'<input type=hidden name=broker value="{broker}">' if broker else ""
    return web.Response(content_type="text/html", headers=_HEADERS, text=f"""<!doctype html>
<html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Sign in to Jaeger</title><style>body{{font:16px system-ui;max-width:22rem;margin:8vh auto;padding:1rem}}
input,button{{display:block;width:100%;box-sizing:border-box;padding:.7rem;margin:.4rem 0 1rem}}</style>
<h1>Sign in to Jaeger</h1><form method=post action={action}>{hidden}
<label>Username <input name=username autocomplete=username required></label>
<label>Password <input name=password type=password autocomplete=current-password required></label>
<button type=submit>Sign in</button></form></html>""")


def _missing(*location: str) -> web.Response:
    return _json({"detail": [{"type": "missing", "loc": location, "msg": "Field required",
                              "input": None}]}, 422)


LOGIN_BODY = web.RequestKey('member_login_body', dict) if hasattr(web, 'RequestKey') else 'member_login_body'


async def _body(request: web.Request) -> dict:
    if LOGIN_BODY in request:
        return request[LOGIN_BODY]
    limit = 16384
    raw = bytearray()
    async for part in request.content.iter_chunked(limit):
        raw.extend(part)
        if len(raw) > limit:
            raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=len(raw))
    if not raw.strip() and request.path in ("/auth/native/token", "/auth/native/refresh"):
        raise web.HTTPUnprocessableEntity(text=_missing("body").text, content_type="application/json",
                                          headers=_HEADERS)
    try:
        text = raw.decode("utf-8")
        if request.content_type == "application/x-www-form-urlencoded":
            return dict(parse_qsl(text, keep_blank_values=True, max_num_fields=16, errors="strict"))
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except (ValueError, RecursionError):
        logging.getLogger(__name__).debug('Malformed login JSON')
    raise web.HTTPBadRequest(text='{"detail":"Invalid JSON"}', content_type="application/json",
                             headers=_HEADERS)


def _field(data: dict, name: str) -> str:
    value = data.get(name, "")
    if not isinstance(value, str):
        raise web.HTTPBadRequest()
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise web.HTTPBadRequest() from None
    return value


def register(app: web.Application, origin: str | Callable[[web.Request], str], login: Callable[[str, str], Awaitable[str]],
             resolve: Callable[[str], str], revoke: Callable[[str], None], *, install_id=None,
             prefix='', role=None, brokers=None) -> Callable[[web.Request], str]:
    """Install only standard-account routes; the caller owns session validation and revocation."""
    install_id = install_id or secrets.token_hex(16)
    health = {"ok": True, "version": "0.0.9", "auth_required": True, "backend": "jaeger"}

    async def discovery(request):
        if request.path == "/api/health":
            return _json({**health, "displayVersion": "Jaeger AI 0.0.9"})
        if request.path == "/api/auth/providers":
            return _json({"providers": [{"name": "basic", "display_name": "Username & Password",
                                         "supports_password": True}]})
        return _json({
            **health, "install_id": install_id, "release_date": "2026.12.19",
            "gateway_running": True, "gateway_state": "running", "overall": "ok",
            "auth_providers": ["basic"], "auth_flows": ["cookie", "native_pkce"],
            "bound_host": "127.0.0.1", "auth_provider_issuers": {"basic": None},
            "components": {
                "gateway": {"status": "ok", "state": "running"},
                "dashboard": {"status": "ok", "recent_unhandled_errors": 0,
                              "last_error_at": None, "selftest": "ok"},
                "storage": {"status": "ok"},
                "platforms": {"status": "ok", "configured": 1, "connected": 1},
            },
        })

    sessions: dict[str, _Session] = {}

    def valid_origin(request: web.Request) -> bool:
        origins = request.headers.getall("Origin", [])
        return not origins or origins == [(origin(request) if callable(origin) else origin).rstrip("/")]

    def identify(request: web.Request) -> tuple[str, _Session]:
        token = _credential(request)
        if not token or not valid_origin(request):
            raise web.HTTPUnauthorized()
        # Also accept tokens issued by the caller's POST /login.
        session = sessions.get(token) or _Session(token, time() + _TTL)
        if session.expires <= time():
            sessions.pop(token, None)
            revoke(session.key)
            raise web.HTTPUnauthorized()
        return resolve(session.key), session

    def auth(request: web.Request) -> str:
        return identify(request)[0]

    async def identity(request):
        try:
            name, session = identify(request)
        except web.HTTPUnauthorized:
            if request.path == "/auth/status":
                return _redirect("/login")
            return _json({"detail": "Unauthorized"}, 401)
        user = {"user_id": f"basic:{name}", "display_name": name, "provider": "basic",
                "email": "", "org_id": "", "expires_at": session.expires}
        if role:
            user['role'] = role(name)
        return _json(user if request.path == "/api/auth/me" else {"authenticated": True, "user": user})

    def remember(token: str, session: _Session):
        if len(sessions) >= _LIMIT:
            revoke(sessions.pop(next(iter(sessions))).key)
        sessions[token] = session

    def check_origin(request):
        if not valid_origin(request):
            raise web.HTTPForbidden()

    async def sign_in(data):
        try:
            return await login(_field(data, "username").strip(), _field(data, "password"))
        except web.HTTPUnauthorized:
            raise web.HTTPUnauthorized(text='{"detail":"Invalid credentials"}',
                                       content_type="application/json", headers=_HEADERS) from None

    async def password_login(request):
        check_origin(request)
        data = await _body(request)
        target = _field(data, "next")
        if not target.startswith("/") or target.startswith("//") or "\\" in target or not target.isprintable():
            target = "/"
        key = await sign_in(data)
        session = _Session(key, time() + _TTL)
        remember(key, session)
        if request.content_type == "application/x-www-form-urlencoded":
            response = _redirect("/")
        else:
            response = _json({"ok": True, "next": target, "access_token": key,
                              "token_type": "Bearer", "expires_at": session.expires})
        response.set_cookie(_COOKIE, key, secure=True, httponly=True, samesite="Lax",
                            path="/", max_age=_TTL)
        return response

    async def logout(request):
        check_origin(request)
        token = _credential(request)
        if token:
            session = sessions.pop(token, None)
            revoke(session.key if session else token)
        response = _redirect("/login")
        response.set_cookie(_COOKIE, "", secure=True, httponly=True, samesite="Lax", path="/", max_age=0)
        return response

    async def browser(request):
        if request.path == "/login":
            return _page()
        if request.path == "/auth/callback":
            prune()
            if request.query.get("code", "") in codes:
                return _redirect("/")
            try:
                auth(request)
            except web.HTTPUnauthorized:
                return _redirect("/login")
            return _redirect("/")
        provider = request.query.get("provider", "").strip()
        if not provider:
            return _missing("query", "provider")
        if provider != "basic":
            return _json({"detail": f"Unknown provider: {provider!r}"}, 404)
        return _redirect("/login")

    pending: dict[str, _Pending] = {} if brokers is None else brokers
    codes: dict[str, _Code] = {}

    def prune():
        now = time()
        for key, item in list(pending.items()):
            if item.expires <= now:
                del pending[key]
        for key, code in list(codes.items()):
            if code.expires <= now:
                revoke(codes.pop(key).session.key)

    async def authorize(request):
        prune()
        if len(pending) >= _LIMIT:
            raise web.HTTPTooManyRequests()
        query = request.query
        challenge = query.get("code_challenge", "")
        redirect = _loopback(query.get("redirect_uri", ""))
        state = query.get("state", "")
        if (query.get("code_challenge_method", "").upper() != "S256" or not redirect
                or not re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge) or len(state) > 1024):
            return _json({"detail": "code_challenge_method must be S256 and redirect_uri must be loopback"}, 400)
        broker = secrets.token_urlsafe(24)
        pending[broker] = _Pending(challenge, redirect, state, time() + 600)
        return _page(broker)

    async def finish(request):
        check_origin(request)
        data = await _body(request)
        prune()
        broker = _field(data, "broker")
        # Claim before awaiting the password check; two concurrent submissions must not win.
        item = pending.pop(broker, None)
        if item is None:
            return _json({"detail": "Sign-in expired"}, 400)
        try:
            key = await sign_in(data)
        except web.HTTPException:
            if len(pending) < _LIMIT and item.expires > time():
                pending[broker] = item
            raise
        now = time()
        if item.expires <= now or len(codes) >= _LIMIT:
            revoke(key)
            if item.expires <= now:
                return _json({"detail": "Sign-in expired"}, 400)
            raise web.HTTPTooManyRequests()
        code = prefix + secrets.token_urlsafe(32)
        codes[code] = _Code(item.challenge, _Session(key, now + _TTL), now + 120)
        suffix = urlencode({"code": code, "state": item.state})
        return _redirect(item.redirect + ("&" if "?" in item.redirect else "?") + suffix)

    def issue(session: _Session, name: str) -> web.Response:
        # Rotate public credentials, never the underlying login or its absolute expiry.
        access = prefix + secrets.token_urlsafe(32)
        refresh = prefix + secrets.token_urlsafe(32)
        remember(access, _Session(session.key, session.expires, refresh))
        return _json({"access_token": access, "refresh_token": refresh, "token_type": "Bearer",
                      "expires_at": session.expires, "provider": "basic", "user_id": f"basic:{name}"})

    async def exchange(request):
        check_origin(request)
        data = await _body(request)
        prune()
        code = codes.pop(_field(data, "code"), None)
        if code is not None:
            if _matches_pkce(data.get("code_verifier"), code.challenge):
                try:
                    return issue(code.session, resolve(code.session.key))
                except web.HTTPUnauthorized:
                    logging.getLogger(__name__).debug('Authorization code session expired')
            revoke(code.session.key)
        return _json({"detail": "Invalid or expired authorization code."}, 400)

    async def refresh(request):
        check_origin(request)
        token = _field(await _body(request), "refresh_token")
        if len(token) == 43 + len(prefix) and token.isascii():
            for access, session in sessions.items():
                if not secrets.compare_digest(session.refresh, token):
                    continue
                # No await between consuming the pair and issuing its successor.
                del sessions[access]
                if session.expires <= time():
                    revoke(session.key)
                    break
                try:
                    name = resolve(session.key)
                except web.HTTPUnauthorized:
                    break
                return issue(session, name)
        return _json({"error": "session_expired",
                      "detail": "Refresh token expired or invalid; start a new sign-in."}, 401)

    app.add_routes([
        web.post("/auth/native/refresh", refresh),
        web.post("/auth/native/token", exchange),
        web.get("/auth/native/authorize", authorize, allow_head=False),
        web.post("/auth/native/finish", finish),
        web.get("/login", browser, allow_head=False), web.get("/auth/login", browser),
        web.get("/auth/callback", browser),
        web.post("/auth/password-login", password_login), web.post("/auth/logout", logout),
        web.get("/api/auth/me", identity), web.get("/auth/status", identity),
        web.get("/api/status", discovery), web.get("/api/health", discovery),
        web.get("/api/auth/providers", discovery),
    ])
    return auth