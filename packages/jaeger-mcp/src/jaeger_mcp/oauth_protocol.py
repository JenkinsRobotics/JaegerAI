"""OAuth 2.1 protocol data structures, PKCE, RFC 9728/8414 discovery, and token HTTP helpers."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

logger = logging.getLogger(__name__)
DEFAULT_REFRESH_LEEWAY_S = 120.0


@dataclass(frozen=True)
class OAuthMetadata:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    registration_endpoint: str = ""
    revocation_endpoint: str = ""
    scopes_supported: tuple[str, ...] = ()
    resource: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "issuer": self.issuer,
            "authorization_endpoint": self.authorization_endpoint,
            "token_endpoint": self.token_endpoint,
            "registration_endpoint": self.registration_endpoint,
            "revocation_endpoint": self.revocation_endpoint,
            "scopes_supported": list(self.scopes_supported),
            "resource": self.resource,
        }


@dataclass
class OAuthTokenRecord:
    server_name: str
    mcp_url: str
    issuer: str = ""
    authorization_endpoint: str = ""
    token_endpoint: str = ""
    registration_endpoint: str = ""
    client_id: str = ""
    client_secret: str = ""
    access_token: str = ""
    refresh_token: str = ""
    token_type: str = "Bearer"
    scope: str = ""
    resource: str = ""
    expires_at: float = 0.0
    updated_at: float = 0.0

    def is_expired(self, *, leeway_s: float = DEFAULT_REFRESH_LEEWAY_S, now: float | None = None) -> bool:
        if not self.access_token:
            return True
        if self.expires_at <= 0:
            return False
        cur = time.time() if now is None else now
        return cur >= (self.expires_at - max(0.0, leeway_s))

    def to_storage_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_public_dict(self, *, now: float | None = None) -> dict[str, Any]:
        """Safe status projection — NEVER exposes raw access_token, refresh_token, or client_secret."""
        cur = time.time() if now is None else now
        remaining = max(0, int(self.expires_at - cur)) if self.expires_at > 0 else None
        return {
            "server_name": self.server_name,
            "mcp_url": self.mcp_url,
            "issuer": self.issuer,
            "client_id": self.client_id,
            "has_access_token": bool(self.access_token),
            "has_refresh_token": bool(self.refresh_token),
            "scope": self.scope,
            "expires_at": self.expires_at,
            "expires_in_s": remaining,
            "expired": self.is_expired(leeway_s=0.0, now=cur),
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> OAuthTokenRecord:
        return cls(
            server_name=str(data.get("server_name") or ""),
            mcp_url=str(data.get("mcp_url") or ""),
            issuer=str(data.get("issuer") or ""),
            authorization_endpoint=str(data.get("authorization_endpoint") or ""),
            token_endpoint=str(data.get("token_endpoint") or ""),
            registration_endpoint=str(data.get("registration_endpoint") or ""),
            client_id=str(data.get("client_id") or ""),
            client_secret=str(data.get("client_secret") or ""),
            access_token=str(data.get("access_token") or ""),
            refresh_token=str(data.get("refresh_token") or ""),
            token_type=str(data.get("token_type") or "Bearer"),
            scope=str(data.get("scope") or ""),
            resource=str(data.get("resource") or ""),
            expires_at=float(data.get("expires_at") or 0.0),
            updated_at=float(data.get("updated_at") or 0.0),
        )


def generate_pkce_pair() -> tuple[str, str]:
    """Generate RFC 7636 PKCE (code_verifier, S256 code_challenge)."""
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _http_json(
    url: str,
    *,
    method: str = "GET",
    json_body: Mapping[str, Any] | None = None,
    form_body: Mapping[str, str] | None = None,
    timeout_s: float = 15.0,
) -> tuple[int, dict[str, Any]]:
    headers = {"Accept": "application/json", "User-Agent": "JaegerAI-MCP-OAuth/1.0"}
    data: bytes | None = None
    if json_body is not None:
        data = json.dumps(dict(json_body)).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif form_body is not None:
        data = urllib.parse.urlencode(dict(form_body)).encode("utf-8")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw.strip() else {}
            return int(resp.status), parsed if isinstance(parsed, dict) else {}
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
        try:
            parsed = json.loads(raw) if raw.strip() else {"error": raw[:240]}
        except ValueError:
            parsed = {"error": raw[:240] or str(exc)}
        return int(exc.code), parsed if isinstance(parsed, dict) else {"error": str(exc)}


def _origin(url: str) -> str:
    parsed = urllib.parse.urlsplit(url.strip())
    if not parsed.scheme or not parsed.netloc:
        raise ValueError(f"Invalid MCP server URL: {url!r}")
    return f"{parsed.scheme}://{parsed.netloc}"


def discover_oauth_metadata(
    mcp_url: str,
    *,
    http_fn: Callable[..., tuple[int, dict[str, Any]]] = _http_json,
    timeout_s: float = 12.0,
) -> OAuthMetadata:
    """Discover OAuth 2.1 endpoints using RFC 9728 (protected resource) + RFC 8414 (auth server)."""
    base = _origin(mcp_url)
    auth_bases: list[str] = []
    resource_scopes: list[str] = []
    advertised_resource = ""

    # 1. RFC 9728 Protected Resource Metadata (preferred by MCP Authorization Spec)
    parsed_mcp = urllib.parse.urlsplit(mcp_url.strip())
    path_suffix = parsed_mcp.path.rstrip("/")
    prm_candidates = [f"{base}/.well-known/oauth-protected-resource{path_suffix}", f"{base}/.well-known/oauth-protected-resource"]
    for prm_url in dict.fromkeys(prm_candidates):
        try:
            status, body = http_fn(prm_url, method="GET", timeout_s=timeout_s)
        except Exception:  # noqa: BLE001
            logger.debug("OAuth metadata probe failed", exc_info=True)
            continue
        if status == 200 and isinstance(body, dict):
            if isinstance(body.get("resource"), str) and body["resource"].strip():
                advertised_resource = body["resource"].strip()
            for srv in body.get("authorization_servers") or ():
                if isinstance(srv, str) and srv.strip():
                    auth_bases.append(srv.strip().rstrip("/"))
            for sc in body.get("scopes_supported") or ():
                if isinstance(sc, str) and sc.strip() and sc.strip() not in resource_scopes:
                    resource_scopes.append(sc.strip())
            if auth_bases:
                break

    if base not in auth_bases:
        auth_bases.append(base)

    # 2. RFC 8414 Authorization Server Metadata (with OIDC fallback)
    for auth_base in auth_bases:
        for suffix in ("/.well-known/oauth-authorization-server", "/.well-known/openid-configuration"):
            meta_url = f"{auth_base}{suffix}"
            try:
                status, body = http_fn(meta_url, method="GET", timeout_s=timeout_s)
            except Exception:  # noqa: BLE001
                logger.debug("OAuth metadata probe failed", exc_info=True)
                continue
            if status == 200 and isinstance(body, dict):
                try:
                    auth_ep = _validate_oauth_endpoint(str(body.get("authorization_endpoint") or ""), field_name="authorization_endpoint")
                    tok_ep = _validate_oauth_endpoint(str(body.get("token_endpoint") or ""), field_name="token_endpoint")
                    reg_ep = _validate_oauth_endpoint(str(body.get("registration_endpoint") or ""), field_name="registration_endpoint")
                    rev_ep = _validate_oauth_endpoint(str(body.get("revocation_endpoint") or ""), field_name="revocation_endpoint")
                except ValueError:
                    logger.debug("Invalid OAuth endpoint in metadata", exc_info=True)
                    continue
                if auth_ep and tok_ep:
                    scopes = [str(s).strip() for s in (body.get("scopes_supported") or ()) if str(s).strip()]
                    for sc in resource_scopes:
                        if sc not in scopes:
                            scopes.append(sc)
                    return OAuthMetadata(
                        issuer=str(body.get("issuer") or auth_base),
                        authorization_endpoint=auth_ep,
                        token_endpoint=tok_ep,
                        registration_endpoint=reg_ep,
                        revocation_endpoint=rev_ep,
                        scopes_supported=tuple(scopes),
                        resource=advertised_resource,
                    )
    raise RuntimeError(
        f"Could not discover OAuth 2.1 metadata for {mcp_url!r} "
        "(checked /.well-known/oauth-protected-resource and /.well-known/oauth-authorization-server)."
    )


def _validate_oauth_endpoint(url: str, *, field_name: str = "endpoint") -> str:
    clean = str(url or "").strip()
    if not clean:
        return ""
    parsed = urllib.parse.urlparse(clean)
    host = (parsed.hostname or "").strip().lower()
    if parsed.username or parsed.password or not host:
        raise ValueError(f"Unsafe OAuth {field_name}: {clean!r}")
    if parsed.scheme == "https":
        return clean
    if parsed.scheme == "http" and host in ("127.0.0.1", "localhost", "::1"):
        return clean
    raise ValueError(f"OAuth {field_name} must use https:// (or loopback http://): {clean!r}")


def register_oauth_client(
    metadata: OAuthMetadata,
    *,
    redirect_uri: str,
    client_name: str = "Jaeger AI",
    scope: str = "",
    http_fn: Callable[..., tuple[int, dict[str, Any]]] = _http_json,
    timeout_s: float = 15.0,
) -> tuple[str, str]:
    """Perform RFC 7591 Dynamic Client Registration for a native loopback PKCE client."""
    if not metadata.registration_endpoint:
        raise RuntimeError(
            "OAuth server does not advertise a dynamic registration_endpoint; provide client_id explicitly."
        )
    payload: dict[str, Any] = {
        "client_name": client_name,
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    }
    if scope.strip():
        payload["scope"] = scope.strip()
    status, body = http_fn(metadata.registration_endpoint, method="POST", json_body=payload, timeout_s=timeout_s)
    if status not in (200, 201) or not body.get("client_id"):
        err = body.get("error_description") or body.get("error") or f"HTTP {status}"
        raise RuntimeError(f"Dynamic OAuth client registration failed: {err}")
    return str(body["client_id"]), str(body.get("client_secret") or "")


def exchange_authorization_code(
    *,
    token_endpoint: str,
    client_id: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    client_secret: str = "",
    resource: str = "",
    http_fn: Callable[..., tuple[int, dict[str, Any]]] = _http_json,
    timeout_s: float = 20.0,
) -> dict[str, Any]:
    form: dict[str, str] = {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "code": code,
        "redirect_uri": redirect_uri,
        "code_verifier": code_verifier,
    }
    if client_secret:
        form["client_secret"] = client_secret
    if resource.strip():
        form["resource"] = resource.strip()
    status, body = http_fn(token_endpoint, method="POST", form_body=form, timeout_s=timeout_s)
    if status != 200 or not body.get("access_token"):
        err = body.get("error_description") or body.get("error") or f"HTTP {status}"
        raise RuntimeError(f"OAuth authorization code exchange failed: {err}")
    return body


def refresh_oauth_access_token(
    record: OAuthTokenRecord,
    *,
    http_fn: Callable[..., tuple[int, dict[str, Any]]] = _http_json,
    timeout_s: float = 20.0,
) -> OAuthTokenRecord:
    """Exchange a saved refresh_token for a fresh access_token (handles refresh-token rotation)."""
    if not record.refresh_token:
        raise RuntimeError(f"MCP server '{record.server_name}' has no saved refresh_token; re-authorize via OAuth.")
    if not record.token_endpoint or not record.client_id:
        raise RuntimeError(f"MCP server '{record.server_name}' is missing token_endpoint or client_id.")
    form: dict[str, str] = {
        "grant_type": "refresh_token",
        "client_id": record.client_id,
        "refresh_token": record.refresh_token,
    }
    if record.client_secret:
        form["client_secret"] = record.client_secret
    if record.scope:
        form["scope"] = record.scope
    if record.resource:
        form["resource"] = record.resource
    status, body = http_fn(record.token_endpoint, method="POST", form_body=form, timeout_s=timeout_s)
    if status != 200 or not body.get("access_token"):
        err = body.get("error_description") or body.get("error") or f"HTTP {status}"
        raise RuntimeError(f"OAuth token refresh failed for '{record.server_name}': {err}")
    now = time.time()
    expires_in = float(body.get("expires_in") or 3600)
    return OAuthTokenRecord(
        server_name=record.server_name,
        mcp_url=record.mcp_url,
        issuer=record.issuer,
        authorization_endpoint=record.authorization_endpoint,
        token_endpoint=record.token_endpoint,
        registration_endpoint=record.registration_endpoint,
        client_id=record.client_id,
        client_secret=record.client_secret,
        access_token=str(body["access_token"]),
        refresh_token=str(body.get("refresh_token") or record.refresh_token),
        token_type=str(body.get("token_type") or record.token_type or "Bearer"),
        scope=str(body.get("scope") or record.scope),
        resource=record.resource,
        expires_at=now + expires_in if expires_in > 0 else 0.0,
        updated_at=now,
    )


