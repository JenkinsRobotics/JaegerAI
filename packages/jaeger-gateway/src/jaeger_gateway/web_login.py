"""Gateway-owned browser sign-in. Browser credentials never authorize phone clients."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import tempfile
import time
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from aiohttp import web

from .auth import GatewayAuthPolicy
from .diagnostics_token import is_diagnostics_read_request, verify_diagnostics_token
from .web_login_page import login_page

logger = logging.getLogger(__name__)

LEGACY_WEB_COOKIE = "jaeger_web_session"
_REFRESH_COOKIE = web.RequestKey("refresh_web_cookie", bool) if hasattr(web, "RequestKey") else "refresh_web_cookie"
_PASSWORD = "web-login.key"
_SESSIONS_FILE = "web_sessions.json"
_SESSION_TTL_S = 7 * 86400
_SESSION_REFRESH_AFTER_S = 3600
_PORTAL_LOGIN_FILE = "phone-login.yaml"
_PORTAL_ENV = "JAEGER_WEB_PORTAL_CONFIG"
LOCAL_KEY = Path("run/gateway-client.key")
_NO_STORE = {"Cache-Control": "no-store"}
WEB_USER = web.RequestKey("jaeger_web_user", str) if hasattr(web, "RequestKey") else "jaeger_web_user"


def _token_digest(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _private_write(path: Path, value: str) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
        temp = Path(out.name)
        out.write(value)
    try:
        os.chmod(temp, 0o600)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def issue_local_key(state: Path) -> str:
    """Rotate the local operator credential at startup, under the Gateway instance lock."""
    token = secrets.token_urlsafe(32)
    _private_write(state / LOCAL_KEY, token)
    return token


def local_client_headers(state: Path, port: int) -> dict[str, str]:
    """Use only for a direct loopback request to this profile's listening Gateway."""
    try:
        holder = json.loads((state / "run/gateway.lock").read_text())
        if holder["port"] != port or int(holder["pid"]) <= 0:
            return {}
        os.kill(int(holder["pid"]), 0)
        token = (state / LOCAL_KEY).read_text().strip()
    except (OSError, ValueError, OverflowError, KeyError, TypeError):
        logger.debug("Local Gateway client headers unavailable for port %s", port, exc_info=True)
        return {}
    return {"Authorization": f"Bearer {token}"} if token else {}


def _derive(password: str, salt: bytes) -> str:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1,
                          maxmem=192 * 1024 * 1024, dklen=32).hex()


def _verify_portal_scrypt(password: str, stored_hash: str) -> bool:
    """Verify a portal ``scrypt$N$r$p$salt_b64$dk_b64`` hash in constant time."""
    parts = (stored_hash or "").split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n_val, r_val, p_val = int(parts[1]), int(parts[2]), int(parts[3])
        salt = base64.b64decode(parts[4])
        expected = base64.b64decode(parts[5])
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n_val,
            r=r_val,
            p=p_val,
            dklen=len(expected),
            maxmem=max(64 * 1024 * 1024, 256 * n_val * r_val),
        )
        return hmac.compare_digest(derived, expected)
    except (ValueError, TypeError):
        logger.debug("Invalid portal scrypt hash format during web login", exc_info=True)
        return False


def _load_portal_basic_auth(cfg_path: Path) -> tuple[dict[str, str], bytes]:
    """Read only dashboard.basic_auth.username and password_hash from a YAML portal config."""
    if not cfg_path.is_file():
        return {}, b""
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        logger.debug("PyYAML unavailable for portal basic_auth web login")
        return {}, b""
    try:
        data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError, yaml.YAMLError):
        logger.debug("Could not read portal basic_auth YAML at %s", cfg_path)
        return {}, b""
    dash = data.get("dashboard") if isinstance(data, dict) else None
    basic = dash.get("basic_auth") if isinstance(dash, dict) else None
    if not isinstance(basic, dict):
        return {}, b""
    username = str(basic.get("username") or "").strip()
    pw_hash = str(basic.get("password_hash") or "").strip()
    if not username or not pw_hash.startswith("scrypt$"):
        return {}, b""
    rev = hashlib.sha256(f"portal\0{username}\0{pw_hash}".encode()).digest()
    return {"kind": "portal_scrypt", "username": username, "password_hash": pw_hash}, rev


def _verify_stored_password(credentials: dict[str, str], password: str) -> bool:
    if credentials.get("kind") == "portal_scrypt":
        return _verify_portal_scrypt(password, credentials.get("password_hash", ""))
    salt_hex = credentials.get("salt", "")
    expected_hex = credentials.get("scrypt", "")
    if not salt_hex or not expected_hex:
        return False
    digest = _derive(password, bytes.fromhex(salt_hex))
    return hmac.compare_digest(digest, expected_hex)


def set_web_password(state: Path, username: str, password: str) -> None:
    username = username.strip()
    if not username or len(username) > 100 or not username.isprintable():
        raise ValueError("Enter a username of 1 to 100 characters.")
    if not 15 <= len(password) <= 256 or not password.strip():
        raise ValueError("Use a passphrase of 15 to 256 characters.")
    salt = secrets.token_bytes(16)
    _private_write(state / _PASSWORD, json.dumps({
        "username": username, "salt": salt.hex(), "scrypt": _derive(password, salt)
    }))


def configure(state: Path) -> int:
    import getpass
    import sys

    if not sys.stdin.isatty():
        print("Set the Jaeger web password in an interactive terminal.", file=sys.stderr)
        return 2
    try:
        username = input("Jaeger web username: ")
        password = getpass.getpass("New Jaeger web passphrase (15 or more characters): ")
        if password != getpass.getpass("Repeat the passphrase: "):
            raise ValueError("Passphrases did not match.")
        set_web_password(state, username, password)
    except (OSError, EOFError, ValueError) as exc:
        print(f"Could not save web login. {exc}", file=sys.stderr)
        return 2
    print("Jaeger web login saved. Sign in to reopen your workspace.")
    return 0


def _return_path(value: str) -> str:
    if not value.startswith("/") or value.startswith("//") or "\\" in value or any(ord(c) < 32 for c in value):
        return "/"
    if urlsplit(value).path.startswith(("/web/", "/auth/", "/v1/", "/api/")):
        return "/"
    return value


@dataclass
class _Session:
    username: str
    revision: bytes
    origin: str
    expires: float
    expiry: asyncio.TimerHandle | None = None
    streams: set[asyncio.Transport] = field(default_factory=set)
    label: str = "Browser"
    handle: str = field(default_factory=lambda: secrets.token_hex(16))


def _device_label(agent: str) -> str:
    match = re.search(r"JaegerIOS/((?:iPhone|iPad)-[0-9A-F]{8})(?:$| )", agent)
    return match[1] if match else "Browser"


class WebLogin:
    """A signed-in browser still has to pass the existing Gateway scope and origin checks."""

    def __init__(self, state: Path, policy: GatewayAuthPolicy):
        self.state_dir = Path(state)
        self.password_file = self.state_dir / _PASSWORD
        self.sessions_file = self.state_dir / _SESSIONS_FILE
        self.policy = policy
        self.serves_ui = bool(policy.local_client_token or os.environ.get("JAEGER_WEBUI_DIR"))
        self.sessions: dict[str, _Session] = {}
        self.attempts: list[float] = []
        self.verifier = asyncio.Lock()
        self._load_sessions()

    def _portal_config_candidates(self) -> list[Path]:
        candidates: list[Path] = []
        explicit = os.environ.get(_PORTAL_ENV, "").strip()
        if explicit:
            candidates.append(Path(explicit).expanduser())
        candidates.append(self.state_dir / _PORTAL_LOGIN_FILE)
        # Reuse the user's already-configured Hermes Agent Portal basic_auth hash on the live
        # ~/.jaeger profile so the browser & Mac app share one login without asking for a new password.
        if (
            not os.environ.get("PYTEST_CURRENT_TEST")
            and os.environ.get("JAEGER_DISABLE_HERMES_PORTAL_LOGIN") != "1"
        ):
            try:
                if self.state_dir.resolve() == (Path.home() / ".jaeger").resolve():
                    candidates.append(Path.home() / ".hermes" / "config.yaml")
            except OSError:
                logger.debug("Could not resolve state_dir for portal fallback", exc_info=True)
        return candidates

    def _credentials(self) -> tuple[dict[str, str], bytes]:
        try:
            raw = self.password_file.read_bytes()
            data = json.loads(raw)
            if (isinstance(data, dict) and all(isinstance(data.get(k), str) and data[k]
                    for k in ("username", "salt", "scrypt")) and len(bytes.fromhex(data["salt"])) == 16
                    and len(bytes.fromhex(data["scrypt"])) == 32):
                return {"kind": "web_scrypt", **data}, hashlib.sha256(raw).digest()
        except (OSError, ValueError):
            logger.debug("No standalone web-login.key in %s; checking portal credentials", self.state_dir)
        for cfg_path in self._portal_config_candidates():
            creds, rev = _load_portal_basic_auth(cfg_path)
            if creds:
                return creds, rev
        return {}, b""

    def _load_sessions(self) -> None:
        if not self.sessions_file.is_file():
            return
        try:
            raw = json.loads(self.sessions_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.debug("Could not read persisted web_sessions.json", exc_info=True)
            return
        if not isinstance(raw, dict):
            return
        now = time.time()
        current_rev = self._credentials()[1]
        for digest, rec in raw.items():
            if not isinstance(digest, str) or len(digest) != 64 or not isinstance(rec, dict):
                continue
            username = rec.get("username")
            rev_hex = rec.get("revision")
            origin = rec.get("origin")
            expires_at = rec.get("expires_at")
            if not (isinstance(username, str) and isinstance(rev_hex, str) and isinstance(origin, str) and isinstance(expires_at, (int, float))):
                continue
            try:
                rev_bytes = bytes.fromhex(rev_hex)
            except ValueError:
                logger.debug("Skipping malformed revision hex in web_sessions.json", exc_info=True)
                continue
            if float(expires_at) <= now or (current_rev and rev_bytes != current_rev):
                continue
            self.sessions[digest] = _Session(username, rev_bytes, origin, float(expires_at),
                                             label=str(rec.get("label") or "Browser")[:32])

    def _save_sessions(self) -> None:
        now = time.time()
        payload = {
            digest: {
                "username": sess.username,
                "label": sess.label,
                "revision": sess.revision.hex(),
                "origin": sess.origin,
                "expires_at": sess.expires,
            }
            for digest, sess in self.sessions.items()
            if sess.expires > now
        }
        try:
            _private_write(self.sessions_file, json.dumps(payload, indent=2) + "\n")
        except OSError:
            logger.debug("Failed persisting web_sessions.json", exc_info=True)

    @staticmethod
    def _close_runtime_session(session: _Session) -> None:
        if session.expiry:
            session.expiry.cancel()
            session.expiry = None
        for stream in list(session.streams):
            stream.close()
        session.streams.clear()

    def _revoke_digest(self, digest: str, *, persist: bool = True) -> None:
        if not digest:
            return
        session = self.sessions.pop(digest, None)
        if session:
            self._close_runtime_session(session)
            if persist:
                self._save_sessions()

    def _revoke(self, token: str, *, persist: bool = True) -> None:
        if not token:
            return
        self._revoke_digest(_token_digest(token), persist=persist)

    def _prune(self) -> None:
        if not self.sessions:
            return
        now = time.time()
        revision = self._credentials()[1]
        changed = False
        for digest, session in list(self.sessions.items()):
            if now >= session.expires or session.revision != revision:
                self._revoke_digest(digest, persist=False)
                changed = True
        if changed:
            self._save_sessions()

    @staticmethod
    def _is_local_https_proxy(request: web.Request) -> bool:
        """Trust a local loopback TLS reverse proxy (e.g. Tailscale Serve) for `*.ts.net` or loopback hosts."""
        if not GatewayAuthPolicy._is_loopback(request.remote or ""):
            return False
        if (request.headers.get("X-Forwarded-Proto") or "").strip().lower() != "https":
            return False
        host = (request.url.host or "").strip().lower()
        return host.endswith(".ts.net") or GatewayAuthPolicy._is_loopback(host)

    @classmethod
    def _is_https(cls, request: web.Request) -> bool:
        return bool(request.secure or cls._is_local_https_proxy(request))

    @classmethod
    def _origin(cls, request: web.Request) -> str:
        scheme = "https" if cls._is_https(request) else request.scheme
        return f"{scheme}://{request.host}"

    @classmethod
    def cookie_name(cls, request: web.Request) -> str:
        # Browsers key cookies by host and path, ignoring ports. Keep concurrent
        # previews distinct. The full stored origin still authorizes each request.
        scheme = "https" if cls._is_https(request) else "http"
        port = request.url.explicit_port or (443 if scheme == "https" else 80)
        return f"{LEGACY_WEB_COOKIE}_{scheme}_{port}"

    @classmethod
    def browser_cookie(cls, request: web.Request) -> str:
        name = cls.cookie_name(request)
        return name if name in request.cookies else LEGACY_WEB_COOKIE

    def _session(self, request: web.Request) -> _Session | None:
        name = self.browser_cookie(request)
        token = request.cookies.get(name, "")
        if not token:
            return None
        self._prune()
        digest = _token_digest(token)
        session = self.sessions.get(digest)
        if session and session.origin == self._origin(request):
            now = time.time()
            trusted = self._trusted_transport(request) and self._same_origin(request)
            if trusted and session.expires - now < _SESSION_TTL_S - _SESSION_REFRESH_AFTER_S:
                session.expires = now + _SESSION_TTL_S
                if session.expiry:
                    session.expiry.cancel()
                    session.expiry = None
                self._save_sessions()
                request[_REFRESH_COOKIE] = True
            if trusted and name == LEGACY_WEB_COOKIE:
                request[_REFRESH_COOKIE] = True
            if session.expiry is None:
                session.expiry = asyncio.get_running_loop().call_later(
                    max(0, session.expires - now), self._revoke_digest, digest
                )
            return session
        return None

    @classmethod
    def _trusted_transport(cls, request: web.Request) -> bool:
        return cls._is_https(request) or (
            GatewayAuthPolicy._is_loopback(request.remote or "")
            and GatewayAuthPolicy._is_loopback(request.url.host or "")
            and not any(h in request.headers for h in ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host"))
        )

    def _same_origin(self, request: web.Request) -> bool:
        origin = request.headers.get("Origin")
        if request.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            return False
        if origin is not None:
            return origin == self._origin(request)
        return request.method in ("GET", "HEAD") and "websocket" not in request.headers.get("Upgrade", "").lower()

    def is_machine(self, request: web.Request) -> bool:
        return bool(self.policy._extract_token(request.headers)) and self.policy.verify_http(
            request.headers, remote_addr=request.remote or "").allowed

    def is_diagnostics_reader(self, request: web.Request) -> bool:
        if not is_diagnostics_read_request(request.method, request.path):
            return False
        token = self.policy._extract_token(request.headers)
        if not token:
            return False
        return verify_diagnostics_token(self.state_dir, token)

    def require_document(self, request: web.Request) -> None:
        if self.is_machine(request):
            return
        if self.is_diagnostics_reader(request):
            return
        if self._trusted_transport(request) and self._session(request):
            return
        target = urlencode({"next": _return_path(request.path_qs)})
        raise web.HTTPFound("/web/login?" + target, headers=_NO_STORE)

    def revoke_browser(self, token: str) -> None:
        self._revoke(token)

    async def login(self, request: web.Request) -> web.Response:
        from .unified_access import ACCESS
        access = request.app.get(ACCESS)
        members = access.members if access else None
        if not self._trusted_transport(request):
            raise web.HTTPForbidden(text="Use HTTPS or open Jaeger on this computer.", headers=_NO_STORE)
        credentials, revision = self._credentials()
        target = _return_path(request.query.get("next", "/"))
        error = ""
        status = 200
        if request.method == "POST":
            if not self._same_origin(request):
                raise web.HTTPForbidden(headers=_NO_STORE)
            if request.content_type != "application/x-www-form-urlencoded" or not 0 < (request.content_length or 0) <= 8192:
                raise web.HTTPBadRequest()
            now = time.monotonic()
            self.attempts[:] = [t for t in self.attempts if now - t < 60]
            if len(self.attempts) >= 10:
                raise web.HTTPTooManyRequests(text="Try again in a minute.", headers={**_NO_STORE, "Retry-After": "60"})
            self.attempts.append(now)
            form = await request.post()
            target = _return_path(str(form.get("next", "/")))
            username = str(form.get("username", "")).strip()
            password = str(form.get("password", ""))
            if access and members and members.contains(username):
                try:
                    await access.browser_login(request, username, password)
                except web.HTTPUnauthorized:
                    error = "Check your username and password and try again."
            elif credentials and len(password) <= 256:
                async with self.verifier:
                    pw_ok = await asyncio.to_thread(_verify_stored_password, credentials, password)
                if (pw_ok
                        and hmac.compare_digest(username.encode(), credentials["username"].encode())
                        and revision == self._credentials()[1]):
                    self._prune()
                    previous = request.cookies.get(self.browser_cookie(request), "")
                    if members:
                        members.revoke(previous)
                    self._revoke(previous, persist=False)
                    if len(self.sessions) >= 64:
                        self._revoke_digest(next(iter(self.sessions)), persist=False)
                    token = secrets.token_urlsafe(32)
                    digest = _token_digest(token)
                    self.sessions[digest] = _Session(
                        username, revision, self._origin(request), time.time() + _SESSION_TTL_S,
                        label=_device_label(request.headers.get("User-Agent", "")),
                    )
                    self.sessions[digest].expiry = asyncio.get_running_loop().call_later(_SESSION_TTL_S, self._revoke_digest, digest)
                    await asyncio.to_thread(self._save_sessions)
                    response = web.HTTPSeeOther(target, headers=_NO_STORE)
                    response.set_cookie(
                        self.cookie_name(request),
                        token,
                        httponly=True,
                        samesite="Strict",
                        secure=self._is_https(request),
                        path="/",
                        max_age=_SESSION_TTL_S,
                    )
                    raise response
            error, status = "Check your username and password and try again.", 401
        configured = bool(credentials or (members and members.configured()))
        return web.Response(text=login_page(html.escape(target, quote=True), configured, error),
                            content_type="text/html", status=status, headers={
                                **_NO_STORE, "Referrer-Policy": "same-origin",
                                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
                                "X-Frame-Options": "DENY",
                            })

    async def devices(self, request: web.Request) -> web.Response:
        """Owner sessions only. Labels aid recognition and never establish trust."""
        if not self._trusted_transport(request) or not self._same_origin(request):
            raise web.HTTPForbidden(headers=_NO_STORE)
        current = self._session(request)
        if not current:
            raise web.HTTPUnauthorized(headers=_NO_STORE)
        if request.method == "POST":
            target = (await request.post()).get("revoke")
            # Check again after reading the form, including concurrent logout.
            if not isinstance(target, str) or self._session(request) is not current:
                raise web.HTTPForbidden(headers=_NO_STORE)
            for digest, item in list(self.sessions.items()):
                if item is not current and item.username == current.username and item.handle == target:
                    self._revoke_digest(digest)
                    raise web.HTTPSeeOther("/web/devices", headers=_NO_STORE)
            raise web.HTTPNotFound(headers=_NO_STORE)
        rows = []
        for item in self.sessions.values():
            if item.username != current.username:
                continue
            action = ("This device" if item is current else
                      f'<button name="revoke" value="{item.handle}">Sign out</button>')
            date = time.strftime("%b %d, %H:%M UTC", time.gmtime(item.expires))
            rows.append(f"<li><strong>{html.escape(item.label)}</strong> · expires {date} {action}</li>")
        body = ('<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">'
                '<title>Signed-in devices</title><style>body{font:17px system-ui;color-scheme:light dark;'
                'max-width:42rem;margin:2rem auto;padding:1rem}li{padding:1rem 0}button{padding:.7rem}</style>'
                '<a href="/">Back to Jaeger</a><h1>Signed-in devices</h1>'
                '<p>Match the code in the Jaeger app. Each sign-out ends one session.</p>'
                '<form method="post"><ul>' + "".join(rows) + '</ul></form>')
        return web.Response(text=body, content_type="text/html", headers={
            **_NO_STORE, "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
                                       "frame-ancestors 'none'; base-uri 'none'",
        })

    async def logout(self, request: web.Request) -> web.Response:
        if not self._same_origin(request):
            raise web.HTTPForbidden(headers=_NO_STORE)
        name = self.browser_cookie(request)
        response = web.HTTPSeeOther("/web/login", headers=_NO_STORE)
        if self._session(request):
            self._revoke(request.cookies[name], persist=False)
            await asyncio.to_thread(self._save_sessions)
            response.del_cookie(name, path="/", secure=self._is_https(request))
        raise response

    def guard_api(self, request: web.Request) -> None:
        """All clients on a WebUI listener need a session or a Gateway credential."""
        # An API-only embedder may discover static files in a developer checkout.
        # Only its existing non-browser clients retain its supplied access policy.
        if not self.serves_ui and not self.password_file.exists() and not (
            request.cookies.get(self.browser_cookie(request)) or "Sec-Fetch-Mode" in request.headers
            or "text/html" in request.headers.get("Accept", "")
        ):
            return
        if self.is_machine(request):
            return
        if self.is_diagnostics_reader(request):
            return
        if request.path.startswith("/api/audio/") and request.headers.get("Authorization"):
            return  # audio routes independently validate paired phone bearers
        session = self._session(request)
        if not session or not self._trusted_transport(request):
            raise web.HTTPUnauthorized(text='{"ok":false,"error":"sign_in_required"}',
                                       content_type="application/json", headers=_NO_STORE)
        if not self._same_origin(request):
            raise web.HTTPForbidden(headers=_NO_STORE)
        request[WEB_USER] = session.username

    def _renew_cookie(self, request: web.Request, response: web.StreamResponse) -> None:
        # aiohttp has already serialized response.cookies at on_response_prepare.
        # Only renew a validated session, never a logout or failed response.
        if not request.get(_REFRESH_COOKIE) or response.status >= 300:
            return
        old = self.browser_cookie(request)
        token = request.cookies.get(old, "")
        session = self.sessions.get(_token_digest(token))
        if not session or session.origin != self._origin(request) or session.expires <= time.time():
            return
        name = self.cookie_name(request)
        cookies = SimpleCookie()
        cookies[name] = token
        cookies[name].update({"httponly": "True", "secure": "True" if self._is_https(request) else "", "path": "/",
                              "samesite": "Strict", "max-age": str(max(1, int(session.expires - time.time())))})
        if old == LEGACY_WEB_COOKIE:
            cookies[old] = ""
            cookies[old].update({"path": "/", "max-age": "0", "secure": "True" if self._is_https(request) else ""})
        for cookie in cookies.values():
            response.headers.add("Set-Cookie", cookie.OutputString())

    async def track_stream(self, request: web.Request, response: web.StreamResponse) -> None:
        self._renew_cookie(request, response)
        if WEB_USER not in request or not (response.status == 101 or response.content_type == "text/event-stream"):
            return
        session = self._session(request)
        stream = request.transport
        if not stream:
            return
        if not session:
            stream.close()
            return
        session.streams.add(stream)
        if request.task:
            request.task.add_done_callback(lambda _: session.streams.discard(stream))

    def for_health(self, request: web.Request) -> str:
        session = self._session(request)
        if session and self._same_origin(request) and self._trusted_transport(request):
            return session.username
        return ""

    def register(self, app: web.Application) -> None:
        app[WEB_LOGIN] = self
        app.router.add_get("/web/login", self.login)
        app.router.add_post("/web/login", self.login)
        app.router.add_get("/web/devices", self.devices)
        app.router.add_post("/web/devices", self.devices)
        app.router.add_post("/web/logout", self.logout)
        app.on_response_prepare.append(self.track_stream)
        app.on_shutdown.append(self.shutdown)

    async def shutdown(self, _app: web.Application) -> None:
        # Close live socket/SSE transports cleanly while preserving persisted sessions on disk across restarts.
        for session in list(self.sessions.values()):
            self._close_runtime_session(session)


WEB_LOGIN = web.AppKey("jaeger_web_login", WebLogin)
