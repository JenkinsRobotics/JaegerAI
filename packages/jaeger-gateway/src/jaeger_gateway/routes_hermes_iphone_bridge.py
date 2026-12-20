"""Hermes iPhone & native client protocol bridge for Jaeger Gateway.

Allows the official Hermes Agent iPhone/iPad/macOS apps (connecting to e.g.
``https://matthews-mac-studio.tail80f206.ts.net`` with the user's existing
Hermes account) to work seamlessly through Jaeger Gateway's Tailscale HTTPS
origin while Jaeger continues serving Nexus WebUI at ``/`` and Jaeger APIs at
``/v1/*``.

Handles ``/login``, ``/auth/*``, ``/webapp/*``, and ``/api/*`` (excluding
already-registered Jaeger routes such as ``/api/modules`` and ``/api/audio/*``),
including full bidirectional WebSocket upgrades (``WS /api/ws``,
``WS /api/events``, ``WS /api/host-terminal``, etc.) with subprotocol and
``Set-Cookie`` preservation.

When the local Hermes protocol backend (``JAEGER_HERMES_BRIDGE_UPSTREAM``,
default ``http://127.0.0.1:9120``) is running, requests proxy transparently
with original ``Host``/``X-Forwarded-*`` headers. When offline, a built-in
standalone fallback answers discovery, scrypt password login, profiles, and
sessions directly from Jaeger's own store.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import WSMsgType, web

_log = logging.getLogger(__name__)

DEFAULT_HERMES_UPSTREAM = "http://127.0.0.1:9120"

_HOP_BY_HOP_HEADERS = frozenset({
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "content-length",
    "content-encoding",
})


def _upstream_base(override: str | None = None) -> str:
    raw = (override if override is not None else os.environ.get("JAEGER_HERMES_BRIDGE_UPSTREAM", DEFAULT_HERMES_UPSTREAM))
    return (raw or "").strip().rstrip("/")


def _load_basic_auth_config(hermes_config_path: Path | None = None) -> dict[str, str]:
    """Read dashboard.basic_auth (username, password_hash, secret) without exposing secrets."""
    cfg_path = hermes_config_path or (Path.home() / ".hermes" / "config.yaml")
    if not cfg_path.is_file():
        return {}
    try:
        import yaml  # type: ignore[import-untyped]
        data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}
    dash = data.get("dashboard") if isinstance(data, dict) else None
    basic = dash.get("basic_auth") if isinstance(dash, dict) else None
    if not isinstance(basic, dict):
        return {}
    return {
        "username": str(basic.get("username") or "").strip(),
        "password_hash": str(basic.get("password_hash") or "").strip(),
        "secret": str(basic.get("secret") or "").strip(),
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
    except Exception:
        return False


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


def register_hermes_iphone_bridge_routes(
    app: web.Application,
    *,
    store: Any = None,
    upstream_url: str | None = None,
    hermes_config_path: Path | None = None,
) -> None:
    """Register Hermes iPhone/client HTTP + WebSocket bridge routes on *app*."""

    session_holder: dict[str, aiohttp.ClientSession | None] = {"session": None}
    fallback_tokens: dict[str, dict[str, Any]] = {}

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

    def _fallback_auth_user(request: web.Request) -> dict[str, Any] | None:
        auth = request.headers.get("Authorization", "")
        token = ""
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
        elif request.cookies.get("jaeger_hermes_session"):
            token = request.cookies["jaeger_hermes_session"]
        if not token:
            return None
        info = fallback_tokens.get(token)
        if not info or info["expires_at"] < time.time():
            fallback_tokens.pop(token, None)
            return None
        return info

    async def _handle_standalone_fallback(request: web.Request) -> web.StreamResponse:
        """Graceful Jaeger-native fallback when the local Hermes protocol process is stopped."""
        path = request.path
        method = request.method.upper()
        basic = _load_basic_auth_config(hermes_config_path)
        has_basic = bool(basic.get("username") and basic.get("password_hash"))

        if path == "/api/status" and method == "GET":
            return web.json_response({
                "version": "1.0.7",
                "release_date": "2026.12.19",
                "gateway_running": True,
                "gateway_state": "running",
                "auth_required": has_basic,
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
                "backend": "jaeger-standalone-fallback",
            })

        if path == "/api/health" and method == "GET":
            return web.json_response({
                "ok": True,
                "version": "1.0.7",
                "displayVersion": "Jaeger AI 0.0.8",
                "auth_required": has_basic,
                "backend": "jaeger-standalone-fallback",
            })

        if path == "/api/auth/providers" and method == "GET":
            providers = [{"name": "basic", "display_name": "Username & Password", "supports_password": True}] if has_basic else []
            return web.json_response({"providers": providers})

        if path == "/auth/password-login" and method == "POST":
            try:
                body = await request.json()
            except Exception:
                return web.json_response({"detail": "Invalid JSON"}, status=400)
            username = str(body.get("username") or "").strip()
            password = str(body.get("password") or "")
            if not has_basic or not hmac.compare_digest(username, basic["username"]) or not verify_scrypt_password(password, basic["password_hash"]):
                return web.json_response({"detail": "Invalid credentials"}, status=401)
            tok = secrets.token_urlsafe(32)
            exp = time.time() + 86400 * 7
            fallback_tokens[tok] = {
                "user_id": f"basic:{username}",
                "display_name": username,
                "email": "",
                "org_id": "",
                "provider": "basic",
                "expires_at": exp,
            }
            resp = web.json_response({
                "ok": True,
                "next": str(body.get("next") or "/"),
                "access_token": tok,
                "token_type": "Bearer",
                "expires_at": exp,
            })
            resp.set_cookie("jaeger_hermes_session", tok, httponly=True, samesite="Lax", path="/")
            return resp

        if path == "/api/auth/me" and method == "GET":
            user = _fallback_auth_user(request)
            if has_basic and user is None:
                return web.json_response({"detail": "Unauthorized"}, status=401)
            return web.json_response(user or {
                "user_id": "local",
                "email": "",
                "display_name": basic.get("username") or "Jaeger",
                "org_id": "",
                "provider": "loopback",
                "expires_at": 0,
            })

        if path == "/api/profiles" and method == "GET":
            if has_basic and _fallback_auth_user(request) is None:
                return web.json_response({"detail": "Unauthorized"}, status=401)
            return web.json_response({
                "profiles": [
                    {"name": "default", "display_name": "Jaeger", "active": True, "source": "jaeger"}
                ],
                "active": "default",
            })

        if path == "/api/sessions" and method == "GET":
            if has_basic and _fallback_auth_user(request) is None:
                return web.json_response({"detail": "Unauthorized"}, status=401)
            rows: list[dict[str, Any]] = []
            if store is not None and hasattr(store, "list_sessions"):
                try:
                    for item in store.list_sessions(limit=50):
                        if isinstance(item, dict):
                            rows.append({
                                "id": item.get("session_id") or item.get("id") or "",
                                "title": item.get("title") or "Untitled",
                                "last_active": item.get("updated_at") or item.get("created_at"),
                                "source": "jaeger",
                            })
                except Exception:
                    pass
            return web.json_response({"sessions": rows, "total": len(rows)})

        return web.json_response(
            {"error": "hermes_protocol_upstream_unavailable", "detail": "Local Hermes protocol worker is offline."},
            status=503,
        )

    async def _proxy_ws(request: web.Request, base: str) -> web.StreamResponse:
        target = _build_upstream_url(base, request)
        ws_target = target.replace("https://", "wss://", 1).replace("http://", "ws://", 1)
        raw_protos = request.headers.get("Sec-WebSocket-Protocol", "")
        protocols = [p.strip() for p in raw_protos.split(",") if p.strip()]
        headers = _forward_request_headers(request, include_ws=False)

        sess = await _ensure_session()
        try:
            upstream = await sess.ws_connect(
                ws_target,
                headers=headers,
                protocols=protocols,
                autoping=True,
                heartbeat=25.0,
                max_msg_size=0,
            )
        except Exception as exc:
            _log.warning("Hermes iPhone WS bridge failed to connect to %s: %s", ws_target, exc)
            return web.json_response({"error": "upstream_ws_unavailable", "detail": str(exc)}, status=502)

        client_protos = [upstream.protocol] if upstream.protocol else protocols
        client_ws = web.WebSocketResponse(protocols=client_protos, autoping=True, heartbeat=25.0, max_msg_size=0)
        await client_ws.prepare(request)

        async def _c2u() -> None:
            async for msg in client_ws:
                if msg.type == WSMsgType.TEXT:
                    await upstream.send_str(msg.data)
                elif msg.type == WSMsgType.BINARY:
                    await upstream.send_bytes(msg.data)
                elif msg.type == WSMsgType.CLOSE:
                    await upstream.close(code=msg.data or 1000, message=(msg.extra or "").encode("utf-8"))
                    break
                elif msg.type == WSMsgType.ERROR:
                    break

        async def _u2c() -> None:
            async for msg in upstream:
                if msg.type == WSMsgType.TEXT:
                    await client_ws.send_str(msg.data)
                elif msg.type == WSMsgType.BINARY:
                    await client_ws.send_bytes(msg.data)
                elif msg.type == WSMsgType.CLOSE:
                    await client_ws.close(code=msg.data or 1000, message=(msg.extra or "").encode("utf-8"))
                    break
                elif msg.type == WSMsgType.ERROR:
                    break

        try:
            tasks = [asyncio.create_task(_c2u()), asyncio.create_task(_u2c())]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, *done, return_exceptions=True)
        finally:
            if not upstream.closed:
                await upstream.close()
            if not client_ws.closed:
                await client_ws.close()
        return client_ws

    async def _proxy_http(request: web.Request) -> web.StreamResponse:
        base = _upstream_base(upstream_url)
        if not base:
            return await _handle_standalone_fallback(request)

        if (request.headers.get("Upgrade") or "").strip().lower() == "websocket":
            return await _proxy_ws(request, base)

        target = _build_upstream_url(base, request)
        headers = _forward_request_headers(request, include_ws=False)
        body = await request.read() if request.can_read_body else None

        sess = await _ensure_session()
        try:
            async with sess.request(
                request.method,
                target,
                headers=headers,
                data=body,
                allow_redirects=False,
            ) as upstream_resp:
                ctype = (upstream_resp.headers.get("Content-Type") or "").lower()
                if "text/event-stream" in ctype:
                    stream = web.StreamResponse(status=upstream_resp.status)
                    for k, v in upstream_resp.headers.items():
                        if k.lower() in _HOP_BY_HOP_HEADERS:
                            continue
                        stream.headers.add(k, v)
                    await stream.prepare(request)
                    async for chunk in upstream_resp.content.iter_any():
                        await stream.write(chunk)
                    await stream.write_eof()
                    return stream

                payload = await upstream_resp.read()
                resp = web.Response(status=upstream_resp.status, body=payload)
                for k, v in upstream_resp.headers.items():
                    kl = k.lower()
                    if kl in _HOP_BY_HOP_HEADERS:
                        continue
                    resp.headers.add(k, v)
                return resp
        except (aiohttp.ClientConnectorError, aiohttp.ServerDisconnectedError, asyncio.TimeoutError, OSError) as exc:
            _log.warning("Hermes iPhone bridge upstream %s unreachable (%s); using standalone fallback", base, exc)
            return await _handle_standalone_fallback(request)

    app.router.add_route("*", "/login", _proxy_http)
    app.router.add_route("*", "/auth/{tail:.*}", _proxy_http)
    app.router.add_route("*", "/webapp/{tail:.*}", _proxy_http)
    app.router.add_route("*", "/api/{tail:.*}", _proxy_http)
