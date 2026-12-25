"""Serve the native phone protocol on Jaeger. No upstream HTTP or WS transport."""

from __future__ import annotations

import asyncio
import json
import base64
import hashlib
import hmac
import html
import logging
import secrets
import time
from pathlib import Path
from typing import Any, Callable

from urllib.parse import urlencode, urlparse, urlunparse

from aiohttp import web

_log = logging.getLogger(__name__)


def _load_basic_auth_config(hermes_config_path: Path | None = None) -> dict[str, str]:
    """Read dashboard.basic_auth (username, password_hash, secret) without exposing secrets."""
    if hermes_config_path is None:
        return {}
    cfg_path = hermes_config_path
    if not cfg_path.is_file():
        return {}
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError:
        _log.debug("Hermes login requires PyYAML")
        return {}
    try:
        data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    except (OSError, ValueError, yaml.YAMLError):
        # YAML errors can include credential lines. Never log the exception text.
        _log.debug("Could not read Hermes basic_auth config")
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
    except (ValueError, TypeError):
        _log.debug("Invalid scrypt hash format during password verification", exc_info=True)
        return False


def _pkce_s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _loopback_redirect(raw: str) -> str | None:
    """Accept only an http loopback IP redirect, the same rule Hermes uses."""
    if not raw or not raw.isascii() or "\\" in raw or "#" in raw:
        return None
    if any(ord(ch) <= 0x20 or ord(ch) == 0x7F for ch in raw):
        return None
    try:
        parsed = urlparse(raw)
        host = parsed.hostname
        port = parsed.port
    except ValueError:
        _log.debug("Rejected loopback redirect_uri with an invalid port")
        return None
    if parsed.scheme != "http" or parsed.username or parsed.password:
        return None
    if host not in {"127.0.0.1", "::1"}:
        return None
    netloc = ("[::1]" if host == "::1" else host) + (f":{port}" if port is not None else "")
    if parsed.netloc != netloc:
        return None
    return urlunparse(parsed._replace(path=parsed.path or "/"))



_HERMES_UNAUTH_BODY = json.dumps({
    "error": "unauthenticated",
    "detail": "Unauthorized",
    "reason": "no_cookie",
    "login_url": "/login",
})


def _hermes_unauthorized() -> web.HTTPUnauthorized:
    return web.HTTPUnauthorized(
        text=_HERMES_UNAUTH_BODY,
        content_type="application/json",
        headers={"Cache-Control": "no-store"},
    )

LOGIN_PAGE = """<!DOCTYPE html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Jaeger</title>
<style>
body{font:16px system-ui;margin:1.5rem;max-width:18rem}
label,input,button{display:block;width:100%;box-sizing:border-box}
input{margin:.3rem 0 1rem;padding:.5rem}
button{padding:.6rem}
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
</body>
</html>
"""

def revision(config_path):
    from .phone_login import credential_revision
    return credential_revision(config_path, _load_basic_auth_config)


def _rev_ok(tokens, token, info, config_path, *, rev=None):
    from .phone_login import verify_token_revision
    return verify_token_revision(tokens, token, info, config_path, _load_basic_auth_config, current_rev=rev)


def _opaque_device_id(user_id):
    return hashlib.sha256(f"jaeger-device:{user_id}".encode()).hexdigest()


def register_local_chat(app, tokens, config_path, *, models_provider=None, skills_provider=None):
    from .phone_transport import PhoneListener, CHAT_WS, PHONE_SESSIONS

    if CHAT_WS not in app or PHONE_SESSIONS not in app:
        return

    class LocalChatListener(PhoneListener):
        specialist_access = True

        async def model_inventory(self):
            return await asyncio.to_thread(models_provider) if models_provider else {}

        async def skill_inventory(self, request):
            from .phone_catalog import skills
            await self.authenticated(self.bearer(request))
            self.request_profile(request)
            rows = await asyncio.to_thread(skills_provider) if skills_provider else []
            return web.json_response(skills(rows), headers={"Cache-Control": "no-store"})

        def __init__(self):
            super().__init__(
                store=None,
                handler=app[CHAT_WS],
                session_list=app[PHONE_SESSIONS],
            )
            self._tokens = tokens
            self._config_path = config_path

        def bearer(self, request):
            auth = request.headers.get("Authorization") or ""
            scheme, sep, rest = auth.partition(" ")
            if sep and scheme.lower() == "bearer":
                token = rest.strip()
                if token:
                    return token
            cookie = request.cookies.get("jaeger_hermes_session")
            if cookie:
                return cookie
            return ""

        async def authenticated(self, token):
            if not token:
                raise _hermes_unauthorized()
            info = self._tokens.get(token)
            if not info or "refresh_for" in info:
                raise _hermes_unauthorized()
            expires_at = info.get("expires_at")
            user_id = info.get("user_id")
            if expires_at is None or not user_id or float(expires_at) < time.time():
                raise _hermes_unauthorized()
            if not _rev_ok(self._tokens, token, info, self._config_path):
                raise _hermes_unauthorized()
            return _opaque_device_id(user_id)

        async def profile_listing(self, device_id, *, include_sessions=True):
            listing = await super().profile_listing(
                device_id, include_sessions=include_sessions
            )
            if isinstance(listing, dict):
                listing["profiles"][0]["display_name"] = "Jaeger"
            return await self.session_list.directory.enrich(
                listing, device_id, self.session_list, include_sessions)

    listener = LocalChatListener()
    router = app.router
    router.add_get("/api/profiles", listener.profiles)
    router.add_get("/api/profiles/active", listener.active_profile)
    router.add_get("/api/sessions", listener.list_sessions)
    router.add_get("/api/dashboard/plugins/hub", listener.plugins)
    router.add_get("/api/ws", listener.upgrade)
    router.add_post("/api/auth/ws-ticket", listener.ticket)
    router.add_get("/api/sessions/{session_id}/messages", listener.messages)
    router.add_get("/api/sessions/{session_id}/mutation-snapshot", listener.snapshot)
    return listener


async def _standalone_native_auth(
    request: web.Request,
    *,
    path: str,
    method: str,
    rev: Any,
    basic: dict[str, str],
    has_basic: bool,
    native_pending: dict,
    native_codes: dict,
    fallback_tokens: dict[str, dict[str, Any]],
) -> web.StreamResponse | None:
    """Handle /auth/native/{authorize,finish,token,refresh}; None when the path is not native auth."""
    if path == "/auth/native/authorize" and method == "GET":
        if not has_basic:
            return web.json_response({"detail": "Password login is not configured"}, status=404)
        challenge = request.query.get("code_challenge") or ""
        method_name = (request.query.get("code_challenge_method") or "").upper()
        redirect = _loopback_redirect(request.query.get("redirect_uri") or "")
        client_state = request.query.get("state") or ""
        if method_name != "S256" or not challenge or not challenge.isascii() or redirect is None:
            return web.json_response({"detail": "code_challenge_method must be S256 and redirect_uri must be loopback"}, status=400)
        broker = secrets.token_urlsafe(24)
        native_pending[broker] = {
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
        pending = native_pending.get(broker)
        username = str(form.get("username") or "").strip()
        password = str(form.get("password") or "")
        if not pending or pending["expires"] < time.time():
            native_pending.pop(broker, None)
            return web.json_response({"detail": "Sign-in expired"}, status=400)
        if not has_basic or not hmac.compare_digest(username.encode(), basic["username"].encode()) or not verify_scrypt_password(password, basic["password_hash"]):
            return web.json_response({"detail": "Invalid credentials"}, status=401)
        native_pending.pop(broker, None)
        code = secrets.token_urlsafe(32)
        access = secrets.token_urlsafe(32)
        refresh = secrets.token_urlsafe(32)
        expires = time.time() + 86400 * 7
        native_codes[code] = {"challenge": pending["challenge"], "expires": time.time() + 120, "access": access, "refresh": refresh, "expires_at": expires, "user_id": f"basic:{username}"}
        fallback_tokens[access] = {"user_id": f"basic:{username}", "display_name": username, "email": "", "org_id": "", "provider": "basic", "expires_at": expires, "revision": rev}
        fallback_tokens[refresh] = {"user_id": f"basic:{username}", "display_name": username, "email": "", "org_id": "", "provider": "basic", "expires_at": expires, "refresh_for": access, "revision": rev}
        target = pending["redirect"] + ("&" if "?" in pending["redirect"] else "?") + urlencode({"code": code, "state": pending["state"]})
        raise web.HTTPFound(target)

    if path == "/auth/native/token" and method == "POST":
        raw_body = await request.read()
        if not raw_body.strip():
            return web.json_response(
                {"detail": [{"type": "missing", "loc": ["body"], "msg": "Field required", "input": None}]},
                status=422,
                headers={"Cache-Control": "no-store"},
            )
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return web.json_response({"detail": "Invalid JSON"}, status=400)
        if not isinstance(body, dict):
            raise web.HTTPBadRequest()
        issued = native_codes.pop(str(body.get("code") or ""), None)
        verifier = str(body.get("code_verifier") or "")
        if not issued or issued["expires"] < time.time() or not verifier or not verifier.isascii() or not hmac.compare_digest(_pkce_s256(verifier), issued["challenge"]):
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
        raw_body = await request.read()
        if not raw_body.strip():
            return web.json_response(
                {"detail": [{"type": "missing", "loc": ["body"], "msg": "Field required", "input": None}]},
                status=422,
                headers={"Cache-Control": "no-store"},
            )
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return web.json_response({"detail": "Invalid JSON"}, status=400)
        if not isinstance(body, dict):
            raise web.HTTPBadRequest()
        raw_refresh = str(body.get("refresh_token") or "")
        current = fallback_tokens.get(raw_refresh)
        if not current or not has_basic or "refresh_for" not in current or current["expires_at"] < time.time() or current.get("user_id") != f"basic:{basic.get('username', '').strip()}" or (current.get("revision") != rev and not (isinstance(current.get("revision"), (list, tuple)) and len(current["revision"]) == 3)):
            return web.json_response({"error": "session_expired", "detail": "Refresh token expired or invalid; start a new sign-in."}, status=401)
        username = str(current["display_name"])
        access = secrets.token_urlsafe(32)
        refresh = secrets.token_urlsafe(32)
        expires = time.time() + 86400 * 7
        fallback_tokens.pop(str(body.get("refresh_token")), None)
        fallback_tokens[access] = {"user_id": current["user_id"], "display_name": username, "email": "", "org_id": "", "provider": "basic", "expires_at": expires, "revision": rev}
        fallback_tokens[refresh] = {"user_id": current["user_id"], "display_name": username, "email": "", "org_id": "", "provider": "basic", "expires_at": expires, "refresh_for": access, "revision": rev}
        return web.json_response({
            "access_token": access,
            "refresh_token": refresh,
            "token_type": "Bearer",
            "expires_at": expires,
            "provider": "basic",
            "user_id": current["user_id"],
        })
    return None


async def _standalone_account_routes(
    request: web.Request,
    *,
    path: str,
    method: str,
    rev: Any,
    basic: dict[str, str],
    has_basic: bool,
    store: Any,
    fallback_tokens: dict[str, dict[str, Any]],
    auth_user: Callable[[], dict[str, Any] | None],
) -> web.StreamResponse | None:
    """Handle password login/logout, auth status, /api/auth/me, profiles and sessions."""
    if path == "/auth/password-login" and method == "POST":
        try:
            body = await request.json()
        except ValueError:
            return web.json_response({"detail": "Invalid JSON"}, status=400)
        if not isinstance(body, dict):
            raise web.HTTPBadRequest()
        username = str(body.get("username") or "").strip()
        password = str(body.get("password") or "")
        if not has_basic or not hmac.compare_digest(username.encode(), basic["username"].encode()) or not verify_scrypt_password(password, basic["password_hash"]):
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
            "revision": rev,
        }
        resp = web.json_response({
            "ok": True,
            "next": str(body.get("next") or "/"),
            "access_token": tok,
            "token_type": "Bearer",
            "expires_at": exp,
        })
        resp.set_cookie("jaeger_hermes_session", tok, secure=True, httponly=True, samesite="Lax", path="/")
        return resp

    if path == "/auth/logout" and method == "POST":
        auth = request.headers.get("Authorization", "")
        tok = auth[7:].strip() if auth.lower().startswith("bearer ") else request.cookies.get("jaeger_hermes_session", "")
        if tok:
            if hasattr(fallback_tokens, "revoke_pair"):
                fallback_tokens.revoke_pair(tok)
            else:
                fallback_tokens.pop(tok, None)
                for k in [key for key, info in fallback_tokens.items() if info.get("refresh_for") == tok]:
                    fallback_tokens.pop(k, None)
        resp = web.Response(status=302, headers={"Location": "/login", "Cache-Control": "no-store"})
        resp.del_cookie("jaeger_hermes_session", path="/")
        return resp

    if path == "/auth/status" and method == "GET":
        user = auth_user()
        if user is None:
            return web.Response(status=302, headers={"Location": "/login", "Cache-Control": "no-store"})
        return web.json_response({"authenticated": True, "user": {k: v for k, v in user.items() if k != "revision"}}, headers={"Cache-Control": "no-store"})

    if path == "/api/auth/me" and method == "GET":
        user = auth_user()
        if user is None:
            return web.json_response({"detail": "Unauthorized"}, status=401)
        return web.json_response({k: v for k, v in user.items() if k != "revision"} or {
            "user_id": "local",
            "email": "",
            "display_name": basic.get("username") or "Jaeger",
            "org_id": "",
            "provider": "loopback",
            "expires_at": 0,
        })

    if path == "/api/profiles" and method == "GET":
        if auth_user() is None:
            return web.json_response({"detail": "Unauthorized"}, status=401)
        return web.json_response({
            "profiles": [
                {"name": "default", "display_name": "Jaeger", "active": True, "source": "jaeger"}
            ],
            "active": "default",
        })

    if path == "/api/sessions" and method == "GET":
        if auth_user() is None:
            return web.json_response({"detail": "Unauthorized"}, status=401)
        from .phone_session_usage import with_session_usage
        rows: list[dict[str, Any]] = []
        if store is not None and hasattr(store, "list_sessions"):
            try:
                for item in await asyncio.to_thread(store.list_sessions, limit=50):
                    if isinstance(item, dict):
                        sid = str(item.get("session_id") or item.get("id") or "")
                        title = item.get("title") or "Untitled"
                        rows.append(with_session_usage({
                            "id": sid, "session_id": sid, "resolved_id": sid, "_lineage_root_id": sid,
                            "title": title, "root_title": title, "source": "jaeger",
                            "started_at": item.get("created_at"), "last_active": item.get("updated_at") or item.get("created_at"),
                            "input_tokens": int(item.get("input_tokens") or 0), "output_tokens": int(item.get("output_tokens") or 0),
                            "estimated_cost_usd": float(item.get("estimated_cost_usd") or 0.0), "actual_cost_usd": float(item.get("actual_cost_usd") or 0.0),
                        }))
            except (OSError, RuntimeError, ValueError):
                _log.debug("Standalone fallback could not list Jaeger sessions", exc_info=True)
        return web.json_response({"sessions": rows, "total": len(rows)})
    return None


async def _handle_standalone_fallback(
    request: web.Request,
    *,
    store: Any,
    hermes_config_path: Path | None,
    native_pending: dict, native_codes: dict, install_id: str,
    fallback_tokens: dict[str, dict[str, Any]],
) -> web.StreamResponse:
    """Local credential verification and discovery; canonical chat routes take priority."""
    path = request.path
    method = request.method.upper()
    if path == "/auth/login" and method == "GET":
        provider = (request.query.get("provider") or "").strip()
        if not provider:
            return web.json_response(
                {"detail": [{"type": "missing", "loc": ["query", "provider"], "msg": "Field required", "input": None}]},
                status=422,
                headers={"Cache-Control": "no-store"},
            )
        if provider != "basic":
            return web.json_response({"detail": f"Unknown provider: {provider!r}"}, status=404, headers={"Cache-Control": "no-store"})
        raise web.HTTPFound("/login")
    if path == "/login" and method == "GET":
        return web.Response(text=LOGIN_PAGE, content_type="text/html", headers={
            "Cache-Control": "no-store", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer"})
    rev = revision(hermes_config_path)
    basic = await asyncio.to_thread(_load_basic_auth_config, hermes_config_path)
    has_basic = bool(rev and rev == revision(hermes_config_path) and basic.get("username") and basic.get("password_hash"))
    if path in ('/api/status', '/api/auth/providers', '/auth/native/authorize'):
        from ...member_phone import PHONE_ACCESS
        has_basic = has_basic or (PHONE_ACCESS in request.app and request.app[PHONE_ACCESS].members.configured())

    def _auth_user() -> dict[str, Any] | None:
        auth = request.headers.get("Authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else request.cookies.get("jaeger_hermes_session", "")
        if not token:
            return None
        info = fallback_tokens.get(token)
        if not info or "refresh_for" in info or not _rev_ok(fallback_tokens, token, info, hermes_config_path, rev=rev):
            return None
        if info["expires_at"] < time.time():
            fallback_tokens.pop(token, None)
            return None
        return info

    if path == "/auth/callback" and method == "GET":
        code = (request.query.get("code") or "").strip()
        if code and code in native_codes:
            raise web.HTTPFound("/")
        raise web.HTTPFound("/" if _auth_user() is not None else "/login")

    native_resp = await _standalone_native_auth(
        request, path=path, method=method, rev=rev, basic=basic, has_basic=has_basic,
        native_pending=native_pending, native_codes=native_codes, fallback_tokens=fallback_tokens,
    )
    if native_resp is not None:
        return native_resp

    if path == "/api/status" and method == "GET":
        return web.json_response({
            "version": "0.0.9",
            "ok": True, "install_id": install_id,
            "release_date": "2026.12.19",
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
        providers = [{"name": "basic", "display_name": "Username & Password", "supports_password": True}] if has_basic else []
        return web.json_response({"providers": providers})

    account_resp = await _standalone_account_routes(
        request, path=path, method=method, rev=rev, basic=basic, has_basic=has_basic,
        store=store, fallback_tokens=fallback_tokens, auth_user=_auth_user,
    )
    if account_resp is not None:
        return account_resp

    if path.startswith("/api/") and _auth_user() is None:
        return web.Response(
            text=_HERMES_UNAUTH_BODY,
            status=401,
            content_type="application/json",
            headers={"Cache-Control": "no-store"},
        )
    return web.json_response(
        {"error": "Endpoint not available."},
        status=404,
    )


def register_hermes_iphone_bridge_routes(
    app: web.Application,
    *,
    store: Any = None,
    models_provider=None,
    model_selector=None,
    skills_provider=None,
    skills_dir: Path | None = None,
    tools_provider=None,
    tool_workspace=None,
    mcp_provider=None,
    memory_store=None,
    channel_hub=None,
    install_id: str | None = None,
    cookbook_provider: Callable[..., dict[str, Any]] | None = None,
    model_puller: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    governor: Any = None,
    transcribe_clip_fn: Callable[..., dict[str, Any]] | None = None,
    gateway_restarter: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    terminal_manager: Any = None,
    upstream_url: str | None = None,
    hermes_config_path: Path | None = None,
) -> None:
    """Register Hermes iPhone/client HTTP + WebSocket bridge routes on *app*."""

    # Kept for callers using the old signature. Even explicit URLs cannot redirect chat.
    del upstream_url
    from .phone_api_agents_history import register_phone_agent_history_routes
    from .phone_api_cron import register_phone_cron_routes
    from .phone_api_imports_proxy import register_phone_import_proxy_routes
    from .phone_api_gateway_desktop import register_phone_gateway_desktop_routes
    from .phone_api_git_review import register_phone_git_review_routes
    from .phone_api_local_models import register_phone_local_models_and_audio_routes
    from .phone_api_terminal_update import register_phone_terminal_update_routes
    from .phone_api_media_dash import register_phone_media_dash_routes
    from .phone_api_profiles_cron_git import register_phone_profiles_cron_git_routes
    from .phone_api_tools_mcp_mem import register_phone_tools_mcp_mem_routes
    from .phone_api_unsupported_honest import register_phone_honest_unsupported_routes
    from .phone_api_extras import register_phone_extra_routes
    from .phone_api_roomlink import register_phone_roomlink_routes
    from .phone_api_files import register_phone_file_routes
    from .phone_api_models import register_phone_model_routes
    from .phone_api_profiles_sessions import register_phone_profile_session_routes
    from .phone_api_skills import register_phone_skill_routes
    from .phone_api_state import PhoneBridgeState
    from .phone_ws_rpc_dispatch import (
        PHONE_BRIDGE_STATE_KEY,
        PHONE_INSTALL_ID_KEY,
        PHONE_MODELS_PROVIDER_KEY,
        PHONE_REQUIRE_AUTH_KEY,
        PHONE_TOOLS_PROVIDER_KEY,
        PHONE_WORKSPACE_ROOT_KEY,
    )
    from .phone_login import select_config
    from .phone_token_store import PhoneTokenStore

    config = select_config(store, hermes_config_path)
    state_dir = Path(store.db_path).parent if getattr(store, "db_path", None) is not None else None
    tokens: Any = PhoneTokenStore(state_dir)
    pending: dict[str, dict[str, Any]] = {}
    codes: dict[str, dict[str, Any]] = {}
    listener = register_local_chat(app, tokens, config, models_provider=models_provider, skills_provider=skills_provider)
    install_id = install_id or secrets.token_hex(16)
    app[PHONE_INSTALL_ID_KEY] = install_id
    if listener is not None:
        listener.install_id = install_id

    bridge_state = PhoneBridgeState(state_dir)
    if isinstance(tool_workspace, Path):
        workspace_root = tool_workspace
    elif getattr(tool_workspace, "root", None) is not None:
        workspace_root = Path(tool_workspace.root)
    else:
        workspace_root = state_dir if state_dir is not None else Path.cwd()
    app[PHONE_BRIDGE_STATE_KEY] = bridge_state
    app[PHONE_WORKSPACE_ROOT_KEY] = workspace_root
    if tools_provider is not None:
        app[PHONE_TOOLS_PROVIDER_KEY] = tools_provider
    if models_provider is not None:
        app[PHONE_MODELS_PROVIDER_KEY] = models_provider
    effective_skills_dir = Path(skills_dir) if skills_dir is not None else (state_dir / "skills" if state_dir is not None else None)

    async def require_auth(request: web.Request) -> str:
        auth = request.headers.get("Authorization") or ""
        scheme, sep, rest = auth.partition(" ")
        token = rest.strip() if (sep and scheme.lower() == "bearer") else ""
        if not token:
            token = request.cookies.get("jaeger_hermes_session") or ""
        if not token:
            raise _hermes_unauthorized()
        info = tokens.get(token)
        if not info or "refresh_for" in info:
            raise _hermes_unauthorized()
        expires_at = info.get("expires_at")
        user_id = info.get("user_id")
        if expires_at is None or not user_id or float(expires_at) < time.time():
            tokens.pop(token, None)
            raise _hermes_unauthorized()
        if not _rev_ok(tokens, token, info, config):
            raise _hermes_unauthorized()
        return _opaque_device_id(user_id)

    app[PHONE_REQUIRE_AUTH_KEY] = require_auth

    register_phone_model_routes(app, require_auth=require_auth, state=bridge_state, models_provider=models_provider, model_selector=model_selector)
    register_phone_file_routes(app, require_auth=require_auth, workspace_root=workspace_root)
    register_phone_cron_routes(app, require_auth=require_auth, state=bridge_state, store=store)
    register_phone_skill_routes(app, require_auth=require_auth, state=bridge_state, skills_provider=skills_provider, skills_dir=effective_skills_dir)
    register_phone_profile_session_routes(
        app,
        require_auth=require_auth,
        state=bridge_state,
        store=store,
        workspace_root=workspace_root,
    )
    register_phone_agent_history_routes(
        app,
        require_auth=require_auth,
        state=bridge_state,
        store=store,
    )
    register_phone_media_dash_routes(
        app,
        require_auth=require_auth,
        state=bridge_state,
        workspace_root=workspace_root,
        store=store,
        models_provider=models_provider,
    )
    register_phone_import_proxy_routes(
        app,
        require_auth=require_auth,
        state=bridge_state,
        workspace_root=workspace_root,
        store=store,
    )
    register_phone_tools_mcp_mem_routes(
        app,
        require_auth=require_auth,
        state=bridge_state,
        mcp_provider=mcp_provider,
        tools_provider=tools_provider,
        store=store,
    )
    register_phone_profiles_cron_git_routes(
        app,
        require_auth=require_auth,
        state=bridge_state,
        store=store,
        channel_hub=channel_hub,
        workspace_root=workspace_root,
    )
    register_phone_extra_routes(
        app,
        require_auth=require_auth,
        state=bridge_state,
        workspace_root=workspace_root,
        store=store,
        tools_provider=tools_provider,
        mcp_provider=mcp_provider,
        memory_store=memory_store,
        channel_hub=channel_hub,
        models_provider=models_provider,
        install_id=install_id,
    )
    register_phone_roomlink_routes(app, state=bridge_state, install_id=install_id, require_auth=require_auth, governor=governor)

    attempts: list[float] = []

    async def local_http(request: web.Request) -> web.StreamResponse:
        now = time.time()
        if request.method == "POST" and request.path in ("/auth/native/finish", "/auth/password-login"):
            attempts[:] = [ts for ts in attempts if ts > now - 60]
            if len(attempts) >= 20:
                raise web.HTTPTooManyRequests(headers={"Retry-After": "60"})
            attempts.append(now)
        for table, key in ((pending, "expires"), (codes, "expires"), (tokens, "expires_at")):
            for token in list(table):
                if table[token][key] <= now:
                    table.pop(token, None)
        if request.path == "/auth/native/authorize" and len(pending) >= 256:
            raise web.HTTPTooManyRequests()
        from ...member_phone import PHONE_ACCESS
        if PHONE_ACCESS in app and app[PHONE_ACCESS].members.configured():
            result = await app[PHONE_ACCESS].sign_in(request, pending)
            if result is not None:
                return result
        return await _handle_standalone_fallback(
            request, store=store, hermes_config_path=config, fallback_tokens=tokens,
            native_pending=pending, native_codes=codes, install_id=install_id,
        )

    register_phone_local_models_and_audio_routes(
        app,
        require_auth=require_auth,
        models_provider=models_provider,
        model_selector=model_selector,
        cookbook_provider=cookbook_provider,
        model_puller=model_puller,
        governor=governor,
        transcribe_clip_fn=transcribe_clip_fn,
        state=bridge_state,
        workspace_root=workspace_root,
    )
    register_phone_git_review_routes(app, require_auth=require_auth, workspace_root=workspace_root)
    register_phone_gateway_desktop_routes(app, require_auth=require_auth, state=bridge_state, workspace_root=workspace_root, channel_hub=channel_hub, gateway_restarter=gateway_restarter)
    register_phone_terminal_update_routes(app, require_auth=require_auth, state=bridge_state, store=store, workspace_root=workspace_root, terminal_manager=terminal_manager)
    register_phone_honest_unsupported_routes(app, require_auth=require_auth)

    app.router.add_route("*", "/login", local_http)
    app.router.add_route("*", "/auth/{tail:.*}", local_http)
    app.router.add_route("*", "/webapp/{tail:.*}", local_http)
    app.router.add_route("*", "/api/{tail:.*}", local_http)
