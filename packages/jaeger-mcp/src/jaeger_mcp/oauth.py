"""Native MCP OAuth 2.1 + PKCE + Dynamic Client Registration + Auto-Refresh (RFC 8414/9728/7591/7636).

Provides zero-daemon, cross-platform (Windows, macOS, Linux) browser OAuth flows
and automatic access-token renewal for remote Streamable HTTP / SSE MCP servers
(e.g. Monarch Money, Linear, Notion, Figma, Stripe). Tokens are persisted with
strict owner-only file permissions (`0o600` on POSIX) outside chat memory.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .policy import redact_secrets
import webbrowser
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any, Callable, Mapping
import logging

logger = logging.getLogger(__name__)

DEFAULT_OAUTH_TIMEOUT_S = 300.0
DEFAULT_REFRESH_LEEWAY_S = 120.0


from .oauth_protocol import (
    OAuthMetadata,
    OAuthTokenRecord,
    _http_json,
    _origin,
    _validate_oauth_endpoint,
    discover_oauth_metadata,
    exchange_authorization_code,
    generate_pkce_pair,
    refresh_oauth_access_token,
    register_oauth_client,
)


class MCPOAuthTokenStore:
    """Owner-only (`0o600`) persistent store for MCP OAuth 2.1 client credentials and tokens."""

    def __init__(self, path: Path) -> None:
        self._path = path.expanduser().resolve()
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        return self._path

    def _load_raw(self) -> dict[str, Any]:
        if not self._path.is_file():
            return {"version": 1, "tokens": {}}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("tokens"), dict):
                return data
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
        return {"version": 1, "tokens": {}}

    def _save_raw(self, data: Mapping[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_suffix(".json.tmp")
        payload = json.dumps(dict(data), indent=2, ensure_ascii=False)
        if os.name != "nt":
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, payload.encode("utf-8"))
            finally:
                os.close(fd)
            os.chmod(tmp, 0o600)
        else:
            tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, self._path)
        if os.name != "nt":
            try:
                os.chmod(self._path, 0o600)
            except OSError as exc:
                logger.debug("_save_raw: suppressed %s: %s", type(exc).__name__, exc)

    def get(self, server_name: str) -> OAuthTokenRecord | None:
        key = server_name.strip()
        if not key:
            return None
        with self._lock:
            raw = self._load_raw()
            entry = raw["tokens"].get(key)
            return OAuthTokenRecord.from_dict(entry) if isinstance(entry, Mapping) else None

    def save(self, record: OAuthTokenRecord) -> OAuthTokenRecord:
        with self._lock:
            raw = self._load_raw()
            raw["tokens"][record.server_name] = record.to_storage_dict()
            self._save_raw(raw)
        return record

    def delete(self, server_name: str) -> bool:
        key = server_name.strip()
        with self._lock:
            raw = self._load_raw()
            existed = key in raw["tokens"]
            if existed:
                raw["tokens"].pop(key, None)
                self._save_raw(raw)
            return existed

    def list_public(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            raw = self._load_raw()
            out: dict[str, dict[str, Any]] = {}
            for name, entry in raw["tokens"].items():
                if isinstance(entry, Mapping):
                    out[name] = OAuthTokenRecord.from_dict(entry).to_public_dict()
            return out

    def known_secrets(self) -> set[str]:
        """Collect sensitive token strings so MCP log/error redactors scrub them everywhere."""
        secrets_set: set[str] = set()
        with self._lock:
            raw = self._load_raw()
            for entry in raw["tokens"].values():
                if not isinstance(entry, Mapping):
                    continue
                for k in ("access_token", "refresh_token", "client_secret"):
                    v = str(entry.get(k) or "").strip()
                    if v:
                        secrets_set.add(v)
        return secrets_set


@dataclass
class _PendingFlow:
    flow_id: str
    server_name: str
    mcp_url: str
    state: str
    code_verifier: str
    redirect_uri: str
    authorization_url: str
    metadata: OAuthMetadata
    client_id: str
    client_secret: str
    scope: str
    created_at: float
    status: str = "pending"  # pending | completed | error | expired
    error: str = ""
    server: HTTPServer | None = None

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "flow_id": self.flow_id,
            "server_name": self.server_name,
            "mcp_url": self.mcp_url,
            "authorization_url": self.authorization_url,
            "redirect_uri": self.redirect_uri,
            "scope": self.scope,
            "status": self.status,
            "error": self.error,
            "created_at": self.created_at,
        }


class MCPOAuthFlowManager:
    """Orchestrates native browser PKCE OAuth 2.1 handshakes + automatic token refresh."""

    def __init__(
        self,
        store: MCPOAuthTokenStore,
        *,
        on_token_ready: Callable[[OAuthTokenRecord], None] | None = None,
        http_fn: Callable[..., tuple[int, dict[str, Any]]] = _http_json,
    ) -> None:
        self._store = store
        self._on_token_ready = on_token_ready
        self._http_fn = http_fn
        self._lock = threading.Lock()
        self._flows: dict[str, _PendingFlow] = {}
        self._refresh_locks: dict[str, threading.Lock] = {}

    def _server_refresh_lock(self, server_name: str) -> threading.Lock:
        with self._lock:
            lock = self._refresh_locks.get(server_name)
            if lock is None:
                lock = threading.Lock()
                self._refresh_locks[server_name] = lock
            return lock

    @property
    def store(self) -> MCPOAuthTokenStore:
        return self._store

    def start_flow(
        self,
        *,
        server_name: str,
        mcp_url: str,
        scope: str = "",
        client_id: str = "",
        client_secret: str = "",
        client_name: str = "Jaeger AI",
        open_browser: bool = True,
        callback_port: int = 0,
        timeout_s: float = DEFAULT_OAUTH_TIMEOUT_S,
    ) -> dict[str, Any]:
        clean_name = server_name.strip()
        clean_url = mcp_url.strip()
        if not clean_name:
            raise ValueError("server_name is required")
        if not clean_url:
            raise ValueError("mcp_url is required")

        self._cleanup_expired(timeout_s=timeout_s)
        metadata = discover_oauth_metadata(clean_url, http_fn=self._http_fn)
        resolved_scope = scope.strip() or " ".join(metadata.scopes_supported)

        # Bind loopback HTTP listener on 127.0.0.1 first so redirect_uri has exact port
        flow_id = f"oauth_{secrets.token_hex(8)}"
        state = secrets.token_urlsafe(24)
        code_verifier, code_challenge = generate_pkce_pair()

        manager = self

        class _CallbackHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                parsed = urllib.parse.urlsplit(self.path)
                if parsed.path != "/callback":
                    self.send_response(404)
                    self.end_headers()
                    return
                qs = urllib.parse.parse_qs(parsed.query)
                err_param = (qs.get("error") or [""])[0]
                err_desc = (qs.get("error_description") or [""])[0]
                code_param = (qs.get("code") or [""])[0]
                state_param = (qs.get("state") or [""])[0]
                ok, message = manager._complete_callback(
                    flow_id=flow_id,
                    code=code_param,
                    state=state_param,
                    error=err_desc or err_param,
                )
                status_code = 200 if ok else 400
                body_html = (
                    "<!doctype html><html><head><meta charset='utf-8'>"
                    "<title>Jaeger AI MCP OAuth</title>"
                    "<style>body{font-family:system-ui,-apple-system,sans-serif;background:#0f172a;color:#f8fafc;"
                    "display:grid;place-items:center;min-height:100vh;margin:0;}"
                    ".card{max-width:460px;padding:28px;border-radius:16px;background:#1e293b;border:1px solid #334155;}"
                    "h1{margin:0 0 10px;font-size:20px;}p{margin:0;color:#cbd5e1;line-height:1.5;}</style></head>"
                    f"<body><div class='card'><h1>{'Connected to Jaeger AI' if ok else 'Authorization Failed'}</h1>"
                    f"<p>{html.escape(message)}</p></div></body></html>"
                ).encode("utf-8")
                self.send_response(status_code)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body_html)))
                self.end_headers()
                self.wfile.write(body_html)

        httpd = HTTPServer(("127.0.0.1", int(callback_port)), _CallbackHandler)
        bound_port = httpd.server_address[1]
        redirect_uri = f"http://127.0.0.1:{bound_port}/callback"

        try:
            reg_client_id = client_id.strip()
            reg_client_secret = client_secret.strip()
            if not reg_client_id:
                reg_client_id, reg_client_secret = register_oauth_client(
                    metadata,
                    redirect_uri=redirect_uri,
                    client_name=client_name,
                    scope=resolved_scope,
                    http_fn=self._http_fn,
                )
        except Exception:
            httpd.server_close()
            raise

        auth_params: dict[str, str] = {
            "response_type": "code",
            "client_id": reg_client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
            "state": state,
        }
        if resolved_scope:
            auth_params["scope"] = resolved_scope
        if metadata.resource:
            auth_params["resource"] = metadata.resource
        sep = "&" if "?" in metadata.authorization_endpoint else "?"
        auth_url = f"{metadata.authorization_endpoint}{sep}{urllib.parse.urlencode(auth_params)}"

        flow = _PendingFlow(
            flow_id=flow_id,
            server_name=clean_name,
            mcp_url=clean_url,
            state=state,
            code_verifier=code_verifier,
            redirect_uri=redirect_uri,
            authorization_url=auth_url,
            metadata=metadata,
            client_id=reg_client_id,
            client_secret=reg_client_secret,
            scope=resolved_scope,
            created_at=time.time(),
            server=httpd,
        )
        with self._lock:
            # Close any stale pending flow for the same server name
            for existing in list(self._flows.values()):
                if existing.server_name == clean_name and existing.status == "pending":
                    self._shutdown_flow_server(existing)
                    existing.status = "expired"
            self._flows[flow_id] = flow

        def _serve() -> None:
            deadline = time.time() + max(15.0, float(timeout_s))
            httpd.timeout = 1.0
            try:
                while flow.status == "pending" and time.time() < deadline:
                    httpd.handle_request()
            finally:
                with self._lock:
                    if flow.status == "pending":
                        flow.status = "expired"
                        flow.error = "OAuth authorization timed out before callback arrived."
                try:
                    httpd.server_close()
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)

        threading.Thread(target=_serve, name=f"jaeger-mcp-oauth-{clean_name}", daemon=True).start()

        browser_opened = False
        if open_browser:
            try:
                safe_auth_url = _validate_oauth_endpoint(auth_url, field_name="authorization_url")
                browser_opened = bool(webbrowser.open(safe_auth_url))
            except Exception:  # noqa: BLE001
                logger.debug("Blocked or failed opening OAuth browser URL", exc_info=True)
                browser_opened = False

        return {
            "ok": True,
            "browser_opened": browser_opened,
            **flow.to_public_dict(),
        }

    def _complete_callback(
        self,
        *,
        flow_id: str,
        code: str,
        state: str,
        error: str = "",
    ) -> tuple[bool, str]:
        with self._lock:
            flow = self._flows.get(flow_id)
            if flow is None:
                return False, "Unknown or expired OAuth flow."
            if flow.status != "pending":
                return flow.status == "completed", flow.error or "OAuth flow already completed."
            if error:
                flow.status = "error"
                flow.error = error
                return False, f"Authorization server denied access: {error}"
            if not code or not hmac.compare_digest(state, flow.state):
                flow.status = "error"
                flow.error = "Invalid OAuth state or missing authorization code."
                return False, flow.error

        try:
            tok_body = exchange_authorization_code(
                token_endpoint=flow.metadata.token_endpoint,
                client_id=flow.client_id,
                client_secret=flow.client_secret,
                code=code,
                redirect_uri=flow.redirect_uri,
                code_verifier=flow.code_verifier,
                resource=flow.metadata.resource,
                http_fn=self._http_fn,
            )
            now = time.time()
            expires_in = float(tok_body.get("expires_in") or 3600)
            record = OAuthTokenRecord(
                server_name=flow.server_name,
                mcp_url=flow.mcp_url,
                issuer=flow.metadata.issuer,
                authorization_endpoint=flow.metadata.authorization_endpoint,
                token_endpoint=flow.metadata.token_endpoint,
                registration_endpoint=flow.metadata.registration_endpoint,
                client_id=flow.client_id,
                client_secret=flow.client_secret,
                access_token=str(tok_body["access_token"]),
                refresh_token=str(tok_body.get("refresh_token") or ""),
                token_type=str(tok_body.get("token_type") or "Bearer"),
                scope=str(tok_body.get("scope") or flow.scope),
                resource=flow.metadata.resource,
                expires_at=now + expires_in if expires_in > 0 else 0.0,
                updated_at=now,
            )
            self._store.save(record)
            if self._on_token_ready is not None:
                self._on_token_ready(record)
            with self._lock:
                flow.status = "completed"
            return True, f"Authorized '{flow.server_name}' ({record.scope or 'default scope'}). You can close this tab and return to Jaeger AI."
        except Exception as exc:  # noqa: BLE001
            logger.debug("_complete_callback: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            with self._lock:
                flow.status = "error"
                flow.error = str(exc)
            return False, f"Token exchange failed: {exc}"

    def ensure_valid_token(
        self,
        server_name: str,
        *,
        force_refresh: bool = False,
        leeway_s: float = DEFAULT_REFRESH_LEEWAY_S,
    ) -> OAuthTokenRecord | None:
        """Return a valid OAuth token record, serializing per-server refresh to protect rotating tokens."""
        record = self._store.get(server_name)
        if record is None:
            return None
        if not force_refresh and not record.is_expired(leeway_s=leeway_s):
            return record
        if not record.refresh_token:
            return record
        srv_lock = self._server_refresh_lock(server_name)
        with srv_lock:
            # Double-check after acquiring per-server lock so concurrent 401s don't double-refresh
            latest = self._store.get(server_name)
            if latest is None:
                return None
            if not latest.is_expired(leeway_s=leeway_s):
                if not force_refresh or latest.access_token != record.access_token:
                    return latest
            if not latest.refresh_token:
                return latest
            refreshed = refresh_oauth_access_token(latest, http_fn=self._http_fn)
            self._store.save(refreshed)
            if self._on_token_ready is not None:
                self._on_token_ready(refreshed)
            return refreshed

    def complete_callback_url(
        self,
        *,
        callback_url: str,
        flow_id: str = "",
    ) -> dict[str, Any]:
        """Complete a pending OAuth flow from a user-pasted redirect callback URL."""
        raw_url = str(callback_url or "").strip()
        if not raw_url:
            return {"ok": False, "error": "callback_url is required."}
        parsed = urllib.parse.urlsplit(raw_url)
        qs = urllib.parse.parse_qs(parsed.query)
        code = (qs.get("code") or [""])[0]
        state = (qs.get("state") or [""])[0]
        error = (qs.get("error") or [""])[0]
        error_desc = (qs.get("error_description") or [""])[0]
        if error and error_desc:
            error = f"{error}: {error_desc}"

        resolved_id = str(flow_id or "").strip()
        pending_flow: _PendingFlow | None = None
        with self._lock:
            if resolved_id:
                pending_flow = self._flows.get(resolved_id)
            elif state:
                for fid, candidate in self._flows.items():
                    if candidate.status == "pending" and hmac.compare_digest(state, candidate.state):
                        resolved_id = fid
                        pending_flow = candidate
                        break
        if not resolved_id or pending_flow is None:
            return {"ok": False, "error": "Unknown or expired OAuth flow."}

        ok, msg = self._complete_callback(
            flow_id=resolved_id,
            code=code,
            state=state,
            error=error,
        )
        self._shutdown_flow_server(pending_flow)
        safe_msg = str(redact_secrets(msg, self._store.known_secrets()))
        result: dict[str, Any] = {
            "ok": ok,
            "message": safe_msg,
            "flow": self.get_flow_status(resolved_id),
        }
        if not ok:
            result["error"] = safe_msg
        return result

    def get_flow_status(self, flow_id: str) -> dict[str, Any] | None:
        with self._lock:
            flow = self._flows.get(flow_id)
            return flow.to_public_dict() if flow is not None else None

    def list_flows(self) -> list[dict[str, Any]]:
        with self._lock:
            return [f.to_public_dict() for f in self._flows.values()]

    @staticmethod
    def _shutdown_flow_server(flow: _PendingFlow) -> None:
        srv = flow.server
        if srv is not None:
            try:
                srv.server_close()
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
            flow.server = None

    def _cleanup_expired(self, *, timeout_s: float = DEFAULT_OAUTH_TIMEOUT_S) -> None:
        now = time.time()
        with self._lock:
            for fid, flow in list(self._flows.items()):
                if now - flow.created_at > max(timeout_s, 60.0) + 60.0:
                    self._shutdown_flow_server(flow)
                    self._flows.pop(fid, None)

    def close(self) -> None:
        with self._lock:
            for flow in self._flows.values():
                if flow.status == "pending":
                    flow.status = "expired"
                self._shutdown_flow_server(flow)
            self._flows.clear()


__all__ = [
    "DEFAULT_OAUTH_TIMEOUT_S",
    "DEFAULT_REFRESH_LEEWAY_S",
    "MCPOAuthFlowManager",
    "MCPOAuthTokenStore",
    "OAuthMetadata",
    "OAuthTokenRecord",
    "discover_oauth_metadata",
    "exchange_authorization_code",
    "generate_pkce_pair",
    "refresh_oauth_access_token",
    "register_oauth_client",
]
