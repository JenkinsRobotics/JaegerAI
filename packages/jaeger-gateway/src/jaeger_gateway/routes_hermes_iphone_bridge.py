"""Jaeger-owned Hermes iPhone HTTP + WebSocket routes.

The phone paths below are served by Jaeger even when a Hermes upstream URL is
configured. Remaining Hermes dashboard routes are never stubbed as HTTP 200:
they proxy only if an upstream is reachable, otherwise 404.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import html
import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse, urlunparse

import aiohttp
from aiohttp import WSMsgType, web

_log = logging.getLogger(__name__)

DEFAULT_HERMES_UPSTREAM = "http://127.0.0.1:9120"

_HOP_BY_HOP_HEADERS = frozenset({
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailers", "transfer-encoding", "upgrade", "content-length",
    "content-encoding",
})

# First-slice phone contract. Jaeger answers these with Hermes forced off.
OWNED_HTTP_PATHS = frozenset({
    "/api/status",
    "/api/health",
    "/api/auth/providers",
    "/api/auth/me",
    "/api/auth/ws-ticket",
    "/auth/password-login",
    "/auth/native/authorize",
    "/auth/native/finish",
    "/auth/native/token",
    "/auth/native/refresh",
    "/api/sessions",
    "/login",
})
OWNED_WS_PATHS = frozenset({"/api/ws"})
_TICKET_TTL = 30.0

LOGIN_PAGE = """<!DOCTYPE html>
<html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Jaeger</title>
<style>
body{font:16px system-ui;margin:1.5rem;max-width:18rem}
label,input,button{display:block;width:100%;box-sizing:border-box}
input{margin:.3rem 0 1rem;padding:.5rem}button{padding:.6rem}
</style>
<body>
<h1>Jaeger</h1><p id="status" role="status"></p>
<label>Username <input id="u" type="text" autocomplete="username"></label>
<label>Password <input id="p" type="password" autocomplete="current-password"></label>
<button type="button" id="b">Sign in</button>
<script>
document.getElementById("b").onclick=async function(){
var u=document.getElementById("u"),p=document.getElementById("p");
var body=JSON.stringify({provider:"basic",username:u.value,password:p.value});
p.value="";
try{
var r=await fetch("/auth/password-login",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/json"},body:body});
u.value="";
if(!r.ok){document.getElementById("status").textContent="Sign-in failed.";return;}
document.body.textContent="Signed in to Jaeger";
}catch(e){u.value="";}
};
</script>
</body></html>
"""


def _upstream_base(override: str | None = None) -> str:
    raw = (override if override is not None else os.environ.get("JAEGER_HERMES_BRIDGE_UPSTREAM", DEFAULT_HERMES_UPSTREAM))
    return (raw or "").strip().rstrip("/")


def _load_basic_auth_config(hermes_config_path: Path | None = None) -> dict[str, str]:
    """Read dashboard.basic_auth username + password_hash. Never reads Nous OAuth secrets."""
    cfg_path = hermes_config_path or (Path.home() / ".hermes" / "config.yaml")
    if not cfg_path.is_file():
        return {}
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        return {}
    try:
        data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError, yaml.YAMLError):
        return {}
    dash = data.get("dashboard") if isinstance(data, dict) else None
    basic = dash.get("basic_auth") if isinstance(dash, dict) else None
    if not isinstance(basic, dict):
        return {}
    return {
        "username": str(basic.get("username") or "").strip(),
        "password_hash": str(basic.get("password_hash") or "").strip(),
    }


def verify_scrypt_password(password: str, stored_hash: str) -> bool:
    """Verify a Hermes ``scrypt$N$r$p$salt_b64$dk_b64`` password hash in constant time."""
    parts = (stored_hash or "").split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n_val = int(parts[1])
        r_val = int(parts[2])
        p_val = int(parts[3])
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
    except (ValueError, TypeError, OSError):
        return False


def _pkce_s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _loopback_redirect(raw: str) -> str | None:
    if not raw or not raw.isascii() or "\\" in raw or "#" in raw:
        return None
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in raw):
        return None
    try:
        parsed = urlparse(raw)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    if parsed.scheme != "http" or parsed.username or parsed.password:
        return None
    if host not in {"127.0.0.1", "::1"}:
        return None
    netloc = ("[::1]" if host == "::1" else host) + (f":{port}" if port is not None else "")
    if parsed.netloc != netloc:
        return None
    return urlunparse(parsed._replace(path=parsed.path or "/"))


def _forward_request_headers(request: web.Request, *, include_ws: bool = False) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in request.headers.items():
        kl = k.lower()
        if kl in _HOP_BY_HOP_HEADERS:
            continue
        if not include_ws and kl.startswith("sec-websocket-"):
            continue
        out[k] = v
    host_hdr = request.headers.get("X-Forwarded-Host") or request.headers.get("Host") or ""
    if host_hdr:
        out["X-Forwarded-Host"] = host_hdr
        out["Host"] = host_hdr
    proto = request.headers.get("X-Forwarded-Proto")
    if not proto:
        proto = "https" if (".ts.net" in host_hdr.lower() or request.scheme == "https") else request.scheme
    out["X-Forwarded-Proto"] = proto
    if request.remote:
        prior_xff = request.headers.get("X-Forwarded-For", "").strip()
        out["X-Forwarded-For"] = f"{prior_xff}, {request.remote}" if prior_xff else request.remote
    return out


def _build_upstream_url(base: str, request: web.Request) -> str:
    raw_pq = request.raw_path
    if not raw_pq.startswith("/"):
        raw_pq = "/" + raw_pq
    return f"{base}{raw_pq}"


def _is_ws_upgrade(request: web.Request) -> bool:
    return (request.headers.get("Upgrade") or "").strip().lower() == "websocket"


def _is_owned(request: web.Request) -> bool:
    if request.path in OWNED_WS_PATHS and _is_ws_upgrade(request):
        return True
    return request.path in OWNED_HTTP_PATHS


def register_hermes_iphone_bridge_routes(
    app: web.Application,
    *,
    store: Any = None,
    upstream_url: str | None = None,
    hermes_config_path: Path | None = None,
) -> None:
    """Register Jaeger-owned phone routes; remaining Hermes paths are not fake-200."""

    session_holder: dict[str, aiohttp.ClientSession | None] = {"session": None}
    tokens: dict[str, dict[str, Any]] = {}
    pending: dict[str, dict[str, Any]] = {}
    codes: dict[str, dict[str, Any]] = {}
    tickets: dict[str, dict[str, Any]] = {}

    async def _ensure_session() -> aiohttp.ClientSession:
        sess = session_holder["session"]
        if sess is None or sess.closed:
            timeout = aiohttp.ClientTimeout(total=None, connect=5.0, sock_connect=5.0, sock_read=None)
            sess = aiohttp.ClientSession(timeout=timeout, auto_decompress=False)
            session_holder["session"] = sess
        return sess

    async def _close_session(_app: web.Application) -> None:
        sess = session_holder["session"]
        if sess is not None and not sess.closed:
            await sess.close()
            session_holder["session"] = None

    app.on_cleanup.append(_close_session)

    def _auth_user(request: web.Request) -> dict[str, Any] | None:
        auth = request.headers.get("Authorization", "")
        token = ""
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
        elif request.cookies.get("jaeger_hermes_session"):
            token = request.cookies["jaeger_hermes_session"]
        elif request.query.get("token"):
            token = str(request.query.get("token") or "")
        if not token:
            return None
        info = tokens.get(token)
        if not info or "refresh_for" in info or info["expires_at"] < time.time():
            tokens.pop(token, None)
            return None
        return info

    def _issue_session(username: str) -> tuple[str, str, float]:
        access = secrets.token_urlsafe(32)
        refresh = secrets.token_urlsafe(32)
        exp = time.time() + 86400 * 7
        user = {
            "user_id": f"basic:{username}",
            "display_name": username,
            "email": "",
            "org_id": "",
            "provider": "basic",
            "expires_at": exp,
        }
        tokens[access] = dict(user)
        tokens[refresh] = {**user, "refresh_for": access}
        return access, refresh, exp

    def _same_user(username: str, expected: str) -> bool:
        left, right = username.encode("utf-8"), expected.encode("utf-8")
        return len(left) == len(right) and hmac.compare_digest(left, right)

    def _ws_identity(request: web.Request) -> dict[str, Any] | None:
        raw = request.headers.get("Sec-WebSocket-Protocol", "")
        now = time.time()
        for proto in (p.strip() for p in raw.split(",") if p.strip()):
            if proto.startswith("hermes-gateway-ticket."):
                ticket = proto.split(".", 1)[1]
                info = tickets.pop(ticket, None)
                if info and info["expires_at"] > now:
                    return info["user"]
        query_ticket = str(request.query.get("ticket") or "")
        if query_ticket:
            info = tickets.pop(query_ticket, None)
            if info and info["expires_at"] > now:
                return info["user"]
        return _auth_user(request)

    async def _list_session_rows() -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        if store is None or not hasattr(store, "list_sessions"):
            return rows
        try:
            listed = await asyncio.to_thread(store.list_sessions, limit=50)
        except (OSError, RuntimeError, TypeError, ValueError):
            _log.debug("Could not list Jaeger sessions", exc_info=True)
            return rows
        for item in listed or []:
            if isinstance(item, dict):
                rows.append({
                    "id": item.get("session_id") or item.get("id") or "",
                    "title": item.get("title") or "Untitled",
                    "last_active": item.get("updated_at") or item.get("created_at"),
                    "source": "jaeger",
                })
        return rows

    async def _handle_owned(request: web.Request) -> web.StreamResponse:
        path = request.path
        method = request.method.upper()
        basic = await asyncio.to_thread(_load_basic_auth_config, hermes_config_path)
        has_basic = bool(basic.get("username") and basic.get("password_hash"))

        if path in OWNED_WS_PATHS and _is_ws_upgrade(request):
            user = _ws_identity(request)
            if has_basic and user is None:
                return web.json_response({"detail": "Unauthorized"}, status=401)
            raw_protos = request.headers.get("Sec-WebSocket-Protocol", "")
            protocols = [
                p.strip() for p in raw_protos.split(",")
                if p.strip() and not p.strip().startswith("hermes-gateway-ticket.")
            ]
            chosen = "hermes-gateway-v1" if "hermes-gateway-v1" in protocols else (protocols[0] if protocols else None)
            ws = web.WebSocketResponse(protocols=[chosen] if chosen else (), autoping=True, heartbeat=25.0)
            await ws.prepare(request)
            await ws.send_str(json.dumps({
                "jsonrpc": "2.0",
                "method": "event",
                "event": "gateway.ready",
                "backend": "jaeger",
                "protocol": chosen,
                "params": {
                    "type": "gateway.ready",
                    "payload": {"heartbeat": True, "backend": "jaeger", "protocol": chosen},
                },
            }))
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    if msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                        break
                    continue
                try:
                    data = json.loads(msg.data)
                except json.JSONDecodeError:
                    await ws.send_str(json.dumps({"jsonrpc": "2.0", "error": {"code": -32700, "message": "Parse error"}}))
                    continue
                req_id = data.get("id")
                rpc = data.get("method") or ""
                if rpc in {"ping", "client.hello", "client.capabilities"}:
                    await ws.send_str(json.dumps({
                        "jsonrpc": "2.0", "id": req_id, "result": {"ok": True, "backend": "jaeger"},
                    }))
                    continue
                if rpc == "session.list":
                    rows = await _list_session_rows()
                    await ws.send_str(json.dumps({
                        "jsonrpc": "2.0", "id": req_id, "result": {"sessions": rows},
                    }))
                    continue
                await ws.send_str(json.dumps({
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not implemented: {rpc}"},
                }))
            return ws

        if path == "/login" and method == "GET":
            return web.Response(
                text=LOGIN_PAGE,
                content_type="text/html",
                headers={"Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"},
            )

        if path == "/auth/native/authorize" and method == "GET":
            if not has_basic:
                return web.json_response({"detail": "Password login is not configured"}, status=404)
            challenge = request.query.get("code_challenge") or ""
            method_name = (request.query.get("code_challenge_method") or "").upper()
            redirect = _loopback_redirect(request.query.get("redirect_uri") or "")
            client_state = request.query.get("state") or ""
            if method_name != "S256" or not challenge or not challenge.isascii() or redirect is None:
                return web.json_response(
                    {"detail": "code_challenge_method must be S256 and redirect_uri must be loopback"},
                    status=400,
                )
            broker = secrets.token_urlsafe(24)
            pending[broker] = {
                "challenge": challenge,
                "redirect": redirect,
                "state": client_state,
                "expires": time.time() + 600,
            }
            page = (
                "<!doctype html><meta charset=utf-8><title>Jaeger</title>"
                "<form method=post action=/auth/native/finish>"
                f"<input type=hidden name=broker value=\"{html.escape(broker)}\">"
                "<label>Username <input name=username autocomplete=username></label>"
                "<label>Password <input name=password type=password autocomplete=current-password></label>"
                "<button type=submit>Sign in</button></form>"
            )
            return web.Response(text=page, content_type="text/html", headers={"Cache-Control": "no-store"})

        if path == "/auth/native/finish" and method == "POST":
            form = await request.post()
            broker = str(form.get("broker") or "")
            job = pending.get(broker)
            username = str(form.get("username") or "").strip()
            password = str(form.get("password") or "")
            if not job or job["expires"] < time.time():
                pending.pop(broker, None)
                return web.json_response({"detail": "Sign-in expired"}, status=400)
            if (
                not has_basic
                or not _same_user(username, basic["username"])
                or not verify_scrypt_password(password, basic["password_hash"])
            ):
                return web.json_response({"detail": "Invalid credentials"}, status=401)
            pending.pop(broker, None)
            code = secrets.token_urlsafe(32)
            access, refresh, exp = _issue_session(username)
            codes[code] = {
                "challenge": job["challenge"],
                "expires": time.time() + 120,
                "access": access,
                "refresh": refresh,
                "expires_at": exp,
                "user_id": f"basic:{username}",
            }
            target = job["redirect"] + ("&" if "?" in job["redirect"] else "?") + urlencode(
                {"code": code, "state": job["state"]}
            )
            raise web.HTTPFound(target)

        if path == "/auth/native/token" and method == "POST":
            try:
                body = await request.json()
            except (json.JSONDecodeError, ValueError):
                return web.json_response({"detail": "Invalid JSON"}, status=400)
            if not isinstance(body, dict):
                raise web.HTTPBadRequest()
            issued = codes.pop(str(body.get("code") or ""), None)
            verifier = str(body.get("code_verifier") or "")
            if (
                not issued
                or issued["expires"] < time.time()
                or not verifier
                or not verifier.isascii()
                or not hmac.compare_digest(_pkce_s256(verifier), issued["challenge"])
            ):
                return web.json_response({"detail": "Invalid or expired authorization code."}, status=400)
            return web.json_response({
                "access_token": issued["access"],
                "refresh_token": issued["refresh"],
                "token_type": "Bearer",
                "expires_at": issued["expires_at"],
                "provider": "basic",
                "user_id": issued["user_id"],
            })

        if path == "/auth/native/refresh" and method == "POST":
            try:
                body = await request.json()
            except (json.JSONDecodeError, ValueError):
                return web.json_response({"detail": "Invalid JSON"}, status=400)
            if not isinstance(body, dict):
                raise web.HTTPBadRequest()
            current = tokens.get(str(body.get("refresh_token") or ""))
            if not current or "refresh_for" not in current or current["expires_at"] < time.time():
                return web.json_response(
                    {"error": "session_expired", "detail": "Refresh token expired or invalid; start a new sign-in."},
                    status=401,
                )
            username = str(current["display_name"])
            tokens.pop(str(body.get("refresh_token")), None)
            access, refresh, exp = _issue_session(username)
            return web.json_response({
                "access_token": access,
                "refresh_token": refresh,
                "token_type": "Bearer",
                "expires_at": exp,
                "provider": "basic",
                "user_id": current["user_id"],
            })

        if path == "/api/status" and method == "GET":
            return web.json_response({
                "version": "0.0.9",
                "ok": True,
                "release_date": "2026.12.20",
                "gateway_running": True,
                "gateway_state": "running",
                "auth_required": True,
                "auth_providers": ["basic"] if has_basic else [],
                "auth_flows": ["cookie", "native_pkce"] if has_basic else [],
                "bound_host": "127.0.0.1",
                "auth_provider_issuers": {"basic": None} if has_basic else {},
                "components": {
                    "gateway": {"status": "ok", "state": "running"},
                    "dashboard": {"status": "ok", "recent_unhandled_errors": 0, "last_error_at": None, "selftest": "ok"},
                    "storage": {"status": "ok"},
                    "platforms": {"status": "ok", "configured": 1, "connected": 1},
                },
                "overall": "ok",
                "backend": "jaeger",
            })

        if path == "/api/health" and method == "GET":
            return web.json_response({
                "ok": True,
                "version": "0.0.9",
                "displayVersion": "Jaeger AI 0.0.9",
                "auth_required": True,
                "backend": "jaeger",
            })

        if path == "/api/auth/providers" and method == "GET":
            providers = (
                [{"name": "basic", "display_name": "Username & Password", "supports_password": True}]
                if has_basic else []
            )
            return web.json_response({"providers": providers})

        if path == "/auth/password-login" and method == "POST":
            try:
                body = await request.json()
            except (json.JSONDecodeError, ValueError):
                return web.json_response({"detail": "Invalid JSON"}, status=400)
            if not isinstance(body, dict):
                raise web.HTTPBadRequest()
            username = str(body.get("username") or "").strip()
            password = str(body.get("password") or "")
            if (
                not has_basic
                or not _same_user(username, basic["username"])
                or not verify_scrypt_password(password, basic["password_hash"])
            ):
                return web.json_response({"detail": "Invalid credentials"}, status=401)
            access, _refresh, exp = _issue_session(username)
            resp = web.json_response({
                "ok": True,
                "next": str(body.get("next") or "/"),
                "access_token": access,
                "token_type": "Bearer",
                "expires_at": exp,
            })
            resp.set_cookie("jaeger_hermes_session", access, httponly=True, samesite="Lax", path="/")
            return resp

        if path == "/api/auth/me" and method == "GET":
            user = _auth_user(request)
            if user is None:
                return web.json_response({"detail": "Unauthorized"}, status=401)
            return web.json_response({k: v for k, v in user.items() if k != "refresh_for"})

        if path == "/api/auth/ws-ticket" and method == "POST":
            user = _auth_user(request)
            if user is None:
                return web.json_response({"detail": "Unauthorized"}, status=401)
            ticket = secrets.token_urlsafe(24)
            tickets[ticket] = {"user": dict(user), "expires_at": time.time() + _TICKET_TTL}
            return web.json_response({"ticket": ticket, "ttl_seconds": int(_TICKET_TTL)})

        if path == "/api/sessions" and method == "GET":
            if _auth_user(request) is None:
                return web.json_response({"detail": "Unauthorized"}, status=401)
            rows = await _list_session_rows()
            return web.json_response({"sessions": rows, "total": len(rows)})

        return web.json_response({"error": "not_implemented", "path": path}, status=404)

    async def _proxy_ws(request: web.Request, base: str) -> web.StreamResponse:
        target = _build_upstream_url(base, request)
        ws_target = target.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        raw_protos = request.headers.get("Sec-WebSocket-Protocol", "")
        protocols = [p.strip() for p in raw_protos.split(",") if p.strip()]
        headers = _forward_request_headers(request, include_ws=False)
        sess = await _ensure_session()
        try:
            upstream = await sess.ws_connect(
                ws_target, headers=headers, protocols=protocols,
                autoping=True, heartbeat=25.0, max_msg_size=0,
            )
        except (TimeoutError, aiohttp.ClientError, OSError) as exc:
            _log.warning("Hermes iPhone WS bridge failed to connect to %s: %s", ws_target, exc)
            return web.json_response({"error": "not_implemented", "detail": "WebSocket path is not owned by Jaeger."}, status=404)
        client_protos = [upstream.protocol] if upstream.protocol else protocols
        client_ws = web.WebSocketResponse(protocols=client_protos, autoping=True, heartbeat=25.0, max_msg_size=0)
        await client_ws.prepare(request)

        async def _c2u() -> None:
            async for msg in client_ws:
                if msg.type == WSMsgType.TEXT:
                    await upstream.send_str(msg.data)
                elif msg.type == WSMsgType.BINARY:
                    await upstream.send_bytes(msg.data)
                elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                    if msg.type == WSMsgType.CLOSE:
                        await upstream.close(code=msg.data or 1000, message=(msg.extra or "").encode("utf-8"))
                    break

        async def _u2c() -> None:
            async for msg in upstream:
                if msg.type == WSMsgType.TEXT:
                    await client_ws.send_str(msg.data)
                elif msg.type == WSMsgType.BINARY:
                    await client_ws.send_bytes(msg.data)
                elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                    if msg.type == WSMsgType.CLOSE:
                        await client_ws.close(code=msg.data or 1000, message=(msg.extra or "").encode("utf-8"))
                    break

        try:
            tasks = [asyncio.create_task(_c2u()), asyncio.create_task(_u2c())]
            done, leftover = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in leftover:
                t.cancel()
            await asyncio.gather(*leftover, *done, return_exceptions=True)
        finally:
            if not upstream.closed:
                await upstream.close()
            if not client_ws.closed:
                await client_ws.close()
        return client_ws

    async def _dispatch(request: web.Request) -> web.StreamResponse:
        if _is_owned(request):
            return await _handle_owned(request)

        base = _upstream_base(upstream_url)
        if not base:
            return web.json_response(
                {"error": "not_implemented", "path": request.path},
                status=404,
            )

        if _is_ws_upgrade(request):
            return await _proxy_ws(request, base)

        target = _build_upstream_url(base, request)
        headers = _forward_request_headers(request, include_ws=False)
        body = await request.read() if request.can_read_body else None
        sess = await _ensure_session()
        try:
            async with sess.request(
                request.method, target, headers=headers, data=body, allow_redirects=False,
            ) as upstream_resp:
                payload = await upstream_resp.read()
                resp = web.Response(status=upstream_resp.status, body=payload)
                for k, v in upstream_resp.headers.items():
                    if k.lower() in _HOP_BY_HOP_HEADERS:
                        continue
                    resp.headers.add(k, v)
                return resp
        except (TimeoutError, aiohttp.ClientConnectorError, aiohttp.ServerDisconnectedError, OSError):
            return web.json_response(
                {"error": "not_implemented", "path": request.path},
                status=404,
            )

    app.router.add_route("*", "/login", _dispatch)
    app.router.add_route("*", "/auth/{tail:.*}", _dispatch)
    app.router.add_route("*", "/webapp/{tail:.*}", _dispatch)
    app.router.add_route("*", "/api/{tail:.*}", _dispatch)
