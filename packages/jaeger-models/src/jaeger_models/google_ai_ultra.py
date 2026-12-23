"""Optional Google AI Ultra OAuth 2.0 PKCE sign-in & inference adapter (`google-ai-ultra:*`).

Implements the direct Google OAuth 2.0 PKCE loopback sign-in flow matching how
Hermes connects to Google AI Ultra (`accounts.google.com` -> `oauth2.googleapis.com`
-> `generativelanguage.googleapis.com/v1beta/openai`), with local 0o600 credential
storage under `~/.jaeger/credentials/google_ai_ultra.json`, 7-day grant expiry
enforcement, local sign-out (`logout`), and Google grant revocation (`disconnect`).

Compliance note: Never reuses Nous Research's registered Google Desktop Client ID
and never copies tokens from Hermes. Callers must provide their own registered
Google OAuth client ID via `JAEGER_GOOGLE_OAUTH_CLIENT_ID` (or continue using
Antigravity CLI `agy-gemini:` / `agy-acp:` or `GEMINI_API_KEY` when unconfigured).
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .providers import OpenAICompatModel

_LOG = logging.getLogger(__name__)

GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_ENDPOINT = "https://oauth2.googleapis.com/revoke"
GOOGLE_GENERATIVE_OPENAI_BASE = "https://generativelanguage.googleapis.com/v1beta/openai"
GOOGLE_AI_ULTRA_GRANT_TTL_SECONDS = 7 * 24 * 3600
_HTTP_TIMEOUT_S = 20.0

GOOGLE_AI_ULTRA_MODELS: tuple[dict[str, Any], ...] = (
    {"id": "google-ai-ultra:gemini-4-hydrogen", "label": "Gemini 4 Hydrogen", "thinking_levels": ("low", "medium", "high", "xhigh"), "default_thinking": "high"},
    {"id": "google-ai-ultra:gemini-4-neon", "label": "Gemini 4 Neon", "thinking_levels": ("low", "medium", "high", "xhigh"), "default_thinking": "high"},
    {"id": "google-ai-ultra:gemini-4-carbon", "label": "Gemini 4 Carbon", "thinking_levels": ("low", "medium", "high"), "default_thinking": "medium"},
    {"id": "google-ai-ultra:gemini-3.5-flash-lite", "label": "Gemini 3.5 Flash-Lite", "thinking_levels": ("minimal", "low", "medium", "high"), "default_thinking": "low"},
    {"id": "google-ai-ultra:gemini-flash-lite-latest", "label": "Gemini Flash-Lite (Latest)", "thinking_levels": ("minimal", "low", "medium", "high"), "default_thinking": "low"},
)


class GoogleSubscriptionAuthError(RuntimeError):
    """Raised when Google AI Ultra subscription sign-in is unconfigured, expired, or rejected."""


@dataclass(frozen=True, slots=True)
class PkceAuthStart:
    authorize_url: str
    state: str
    code_verifier: str
    code_challenge: str
    redirect_uri: str


def default_google_ultra_credentials_path(state_dir: Path | str | None = None) -> Path:
    base = Path(state_dir).expanduser() if state_dir is not None else (Path.home() / ".jaeger")
    return base / "credentials" / "google_ai_ultra.json"


def _s256_challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _post_form(url: str, params: Mapping[str, str], *, timeout_s: float = _HTTP_TIMEOUT_S) -> dict[str, Any]:
    body = urllib.parse.urlencode(dict(params)).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json", "User-Agent": "jaeger-models/0.0.9"},
        method="POST",
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=timeout_s) as resp:
            raw = resp.read(65_536).decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw else {}
            return parsed if isinstance(parsed, dict) else {}
    except urllib.error.HTTPError as exc:
        raw_err = exc.read(8192).decode("utf-8", errors="replace") if exc.fp is not None else ""
        raise GoogleSubscriptionAuthError(f"Google OAuth HTTP {exc.code}: {raw_err[:200]}") from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise GoogleSubscriptionAuthError(f"Google OAuth request failed: {exc}") from exc


def load_google_ultra_credentials(path: Path | None = None) -> dict[str, Any]:
    cred_path = path or default_google_ultra_credentials_path()
    if not cred_path.is_file():
        return {}
    try:
        raw = json.loads(cred_path.read_text(encoding="utf-8"))
        return dict(raw) if isinstance(raw, Mapping) else {}
    except (OSError, ValueError) as exc:
        _LOG.debug("Could not read Google AI Ultra credentials at %s: %s", cred_path, exc)
        return {}


def save_google_ultra_credentials(record: Mapping[str, Any], path: Path | None = None) -> Path:
    cred_path = path or default_google_ultra_credentials_path()
    cred_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cred_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(dict(record), indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError as exc:
        _LOG.debug("chmod 0o600 skipped on %s: %s", tmp, exc)
    os.replace(tmp, cred_path)
    return cred_path


def build_google_ultra_pkce_auth(
    *,
    redirect_uri: str = "http://127.0.0.1:18444/auth/callback",
    client_id: str | None = None,
    scopes: tuple[str, ...] = ("openid", "email", "https://www.googleapis.com/auth/generative-language"),
) -> PkceAuthStart:
    """Create a Google OAuth 2.0 PKCE (S256) authorization URL for Google AI Ultra sign-in."""
    cid = (client_id or os.environ.get("JAEGER_GOOGLE_OAUTH_CLIENT_ID") or "").strip()
    if not cid:
        raise GoogleSubscriptionAuthError(
            "JAEGER_GOOGLE_OAUTH_CLIENT_ID is not set. Register a Google Cloud OAuth Desktop client "
            "or use Antigravity CLI (`agy-gemini:` / `agy-acp:`) or `GEMINI_API_KEY`."
        )
    verifier = secrets.token_urlsafe(48)
    challenge = _s256_challenge(verifier)
    state = secrets.token_urlsafe(24)
    query = urllib.parse.urlencode({
        "client_id": cid,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(scopes),
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "access_type": "offline",
        "prompt": "consent",
    })
    return PkceAuthStart(
        authorize_url=f"{GOOGLE_AUTH_ENDPOINT}?{query}",
        state=state,
        code_verifier=verifier,
        code_challenge=challenge,
        redirect_uri=redirect_uri,
    )


def exchange_google_ultra_code(
    *,
    code: str,
    code_verifier: str,
    redirect_uri: str,
    client_id: str | None = None,
    client_secret: str | None = None,
    token_endpoint: str = GOOGLE_TOKEN_ENDPOINT,
    cred_path: Path | None = None,
    timeout_s: float = _HTTP_TIMEOUT_S,
) -> dict[str, Any]:
    """Exchange a Google OAuth PKCE authorization code and persist the 7-day grant."""
    cid = (client_id or os.environ.get("JAEGER_GOOGLE_OAUTH_CLIENT_ID") or "").strip()
    if not cid:
        raise GoogleSubscriptionAuthError("JAEGER_GOOGLE_OAUTH_CLIENT_ID is required to exchange OAuth code.")
    params: dict[str, str] = {
        "grant_type": "authorization_code",
        "code": code.strip(),
        "code_verifier": code_verifier.strip(),
        "redirect_uri": redirect_uri.strip(),
        "client_id": cid,
    }
    secret = (client_secret or os.environ.get("JAEGER_GOOGLE_OAUTH_CLIENT_SECRET") or "").strip()
    if secret:
        params["client_secret"] = secret
    data = _post_form(token_endpoint, params, timeout_s=timeout_s)
    access_token = str(data.get("access_token") or "").strip()
    if not access_token:
        raise GoogleSubscriptionAuthError("Google OAuth token response missing access_token.")
    now = time.time()
    record = {
        "provider": "google-ai-ultra",
        "access_token": access_token,
        "refresh_token": str(data.get("refresh_token") or ""),
        "token_type": str(data.get("token_type") or "Bearer"),
        "scope": str(data.get("scope") or ""),
        "obtained_at": now,
        "expires_at": now + int(data.get("expires_in") or 3600),
        "grant_expires_at": now + GOOGLE_AI_ULTRA_GRANT_TTL_SECONDS,
    }
    save_google_ultra_credentials(record, cred_path)
    return record


def logout_google_ultra(*, cred_path: Path | None = None) -> bool:
    """Local device sign-out (removes stored Jaeger tokens without revoking other devices)."""
    path = cred_path or default_google_ultra_credentials_path()
    if not path.is_file():
        return False
    path.unlink()
    return True


def disconnect_google_ultra(
    *,
    cred_path: Path | None = None,
    revoke_endpoint: str = GOOGLE_REVOKE_ENDPOINT,
    timeout_s: float = _HTTP_TIMEOUT_S,
) -> dict[str, Any]:
    """Revoke grant at Google and delete local Jaeger credentials."""
    rec = load_google_ultra_credentials(cred_path)
    token = str(rec.get("refresh_token") or rec.get("access_token") or "").strip()
    revoked = False
    if token:
        try:
            _post_form(revoke_endpoint, {"token": token}, timeout_s=timeout_s)
            revoked = True
        except GoogleSubscriptionAuthError as exc:
            _LOG.debug("Google OAuth revoke failed during disconnect: %s", exc)
    deleted = logout_google_ultra(cred_path=cred_path)
    return {"ok": True, "revoked_remote": revoked, "deleted_local": deleted}


def google_ultra_auth_status(*, cred_path: Path | None = None) -> dict[str, Any]:
    """Return non-secret status for Jaeger's Google AI Ultra OAuth path."""
    rec = load_google_ultra_credentials(cred_path)
    token = str(rec.get("access_token") or "").strip()
    now = time.time()
    grant_exp = float(rec.get("grant_expires_at") or 0.0)
    tok_exp = float(rec.get("expires_at") or 0.0)
    grant_expired = bool(token and grant_exp > 0 and now >= grant_exp)
    token_expired = bool(token and tok_exp > 0 and now >= tok_exp)
    client_configured = bool(os.environ.get("JAEGER_GOOGLE_OAUTH_CLIENT_ID", "").strip())
    return {
        "provider": "google-ai-ultra",
        "configured": bool(token and not grant_expired and not token_expired),
        "oauth_client_configured": client_configured,
        "grant_expired": grant_expired,
        "token_expired": token_expired,
        "grant_expires_at": grant_exp or None,
        "base_url": GOOGLE_GENERATIVE_OPENAI_BASE,
    }


def build_google_ultra_model(
    model_id: str,
    *,
    cred_path: Path | None = None,
    timeout_s: float | None = None,
) -> OpenAICompatModel:
    """Build an `OpenAICompatModel` backed by Jaeger's Google AI Ultra OAuth bearer token."""
    rec = load_google_ultra_credentials(cred_path)
    token = str(rec.get("access_token") or "").strip()
    if not token:
        raise GoogleSubscriptionAuthError(
            "Google AI Ultra subscription is not signed in on Jaeger. Complete Google OAuth sign-in "
            "or select an Antigravity (`agy-gemini:` / `agy-acp:`) model."
        )
    now = time.time()
    grant_exp = float(rec.get("grant_expires_at") or 0.0)
    if grant_exp > 0 and now >= grant_exp:
        logout_google_ultra(cred_path=cred_path)
        raise GoogleSubscriptionAuthError("Google AI Ultra 7-day grant expired; sign in again.")
    bare = model_id.split(":", 1)[1] if ":" in model_id else model_id
    extra = {} if timeout_s is None else {"timeout_s": timeout_s}
    return OpenAICompatModel(
        bare or "gemini-4-hydrogen",
        api_key=token,
        base_url=os.environ.get("GOOGLE_AI_ULTRA_BASE_URL", GOOGLE_GENERATIVE_OPENAI_BASE),
        require_api_key=True,
        **extra,
    )


__all__ = [
    "GOOGLE_AI_ULTRA_GRANT_TTL_SECONDS",
    "GOOGLE_AI_ULTRA_MODELS",
    "GOOGLE_GENERATIVE_OPENAI_BASE",
    "GoogleSubscriptionAuthError",
    "PkceAuthStart",
    "build_google_ultra_model",
    "build_google_ultra_pkce_auth",
    "default_google_ultra_credentials_path",
    "disconnect_google_ultra",
    "exchange_google_ultra_code",
    "google_ultra_auth_status",
    "load_google_ultra_credentials",
    "logout_google_ultra",
    "save_google_ultra_credentials",
]
