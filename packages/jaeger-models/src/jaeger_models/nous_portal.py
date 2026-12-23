"""Optional Nous Research Portal OAuth device-code & inference adapter (`nous:*`).

Implements Nous Portal device-code sign-in, token refresh, 0o600 local credential
storage under `~/.jaeger/credentials/nous_portal.json`, and an OpenAI-compatible
inference adapter targeting `https://inference-api.nousresearch.com/v1`.

Attribution: Protocol structure adapted from Hermes Agent (MIT License,
Copyright (c) 2025 Nous Research). Never reads Hermes's own credential store
(`~/.hermes/auth.json`); Jaeger manages its own independent sign-in state.
"""

from __future__ import annotations

import json
import logging
import os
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

DEFAULT_NOUS_PORTAL_URL = "https://portal.nousresearch.com"
DEFAULT_NOUS_INFERENCE_URL = "https://inference-api.nousresearch.com/v1"
DEFAULT_NOUS_CLIENT_ID = "jaeger-ai-cli"
DEFAULT_NOUS_SCOPE = "inference:invoke"
NOUS_FALLBACK_MODELS: tuple[str, ...] = ("hermes-3-405b", "hermes-3-70b")
_HTTP_TIMEOUT_S = 20.0


class NousPortalAuthError(RuntimeError):
    """Raised when Nous Portal credentials are missing, expired, or rejected."""


@dataclass(frozen=True, slots=True)
class DeviceCodeChallenge:
    device_code: str
    user_code: str
    verification_uri: str
    verification_uri_complete: str
    expires_in: int
    interval: int


def default_nous_credentials_path(state_dir: Path | str | None = None) -> Path:
    base = Path(state_dir).expanduser() if state_dir is not None else (Path.home() / ".jaeger")
    return base / "credentials" / "nous_portal.json"


def _post_form_or_json(
    url: str,
    payload: Mapping[str, Any],
    *,
    as_form: bool = False,
    timeout_s: float = _HTTP_TIMEOUT_S,
) -> dict[str, Any]:
    if as_form:
        body = urllib.parse.urlencode({k: str(v) for k, v in payload.items()}).encode("utf-8")
        ctype = "application/x-www-form-urlencoded"
    else:
        body = json.dumps(dict(payload)).encode("utf-8")
        ctype = "application/json"
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": ctype, "Accept": "application/json", "User-Agent": "jaeger-models/0.0.9"},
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
        raise NousPortalAuthError(f"Nous Portal HTTP {exc.code}: {raw_err[:200]}") from exc
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise NousPortalAuthError(f"Nous Portal request failed: {exc}") from exc


def load_nous_credentials(path: Path | None = None) -> dict[str, Any]:
    """Read Jaeger's local Nous Portal credential record (never reads Hermes auth files)."""
    cred_path = path or default_nous_credentials_path()
    if not cred_path.is_file():
        return {}
    try:
        raw = json.loads(cred_path.read_text(encoding="utf-8"))
        return dict(raw) if isinstance(raw, Mapping) else {}
    except (OSError, ValueError) as exc:
        _LOG.debug("Could not read Nous Portal credentials at %s: %s", cred_path, exc)
        return {}


def save_nous_credentials(record: Mapping[str, Any], path: Path | None = None) -> Path:
    """Atomically persist Jaeger's Nous Portal tokens with 0o600 permissions."""
    cred_path = path or default_nous_credentials_path()
    cred_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = cred_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(dict(record), indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError as exc:
        _LOG.debug("chmod 0o600 skipped on %s: %s", tmp, exc)
    os.replace(tmp, cred_path)
    return cred_path


def clear_nous_credentials(path: Path | None = None) -> bool:
    cred_path = path or default_nous_credentials_path()
    if not cred_path.is_file():
        return False
    cred_path.unlink()
    return True


def start_nous_device_login(
    *,
    portal_url: str | None = None,
    client_id: str | None = None,
    scope: str = DEFAULT_NOUS_SCOPE,
    timeout_s: float = _HTTP_TIMEOUT_S,
) -> DeviceCodeChallenge:
    """Start Nous Portal OAuth 2.0 device-code authorization flow."""
    base = (portal_url or os.environ.get("NOUS_PORTAL_URL") or DEFAULT_NOUS_PORTAL_URL).rstrip("/")
    cid = (client_id or os.environ.get("JAEGER_NOUS_CLIENT_ID") or DEFAULT_NOUS_CLIENT_ID).strip()
    data = _post_form_or_json(
        f"{base}/api/oauth/device/code",
        {"client_id": cid, "scope": scope},
        as_form=True,
        timeout_s=timeout_s,
    )
    device_code = str(data.get("device_code") or "").strip()
    user_code = str(data.get("user_code") or "").strip()
    verify_uri = str(data.get("verification_uri") or f"{base}/device").strip()
    if not device_code or not user_code:
        raise NousPortalAuthError("Nous Portal device-code response missing device_code or user_code.")
    return DeviceCodeChallenge(
        device_code=device_code,
        user_code=user_code,
        verification_uri=verify_uri,
        verification_uri_complete=str(data.get("verification_uri_complete") or verify_uri),
        expires_in=int(data.get("expires_in") or 600),
        interval=max(1, int(data.get("interval") or 5)),
    )


def exchange_nous_device_code(
    device_code: str,
    *,
    portal_url: str | None = None,
    client_id: str | None = None,
    cred_path: Path | None = None,
    timeout_s: float = _HTTP_TIMEOUT_S,
) -> dict[str, Any]:
    """Exchange an approved Nous device code for access + refresh tokens and persist locally."""
    base = (portal_url or os.environ.get("NOUS_PORTAL_URL") or DEFAULT_NOUS_PORTAL_URL).rstrip("/")
    cid = (client_id or os.environ.get("JAEGER_NOUS_CLIENT_ID") or DEFAULT_NOUS_CLIENT_ID).strip()
    data = _post_form_or_json(
        f"{base}/api/oauth/token",
        {
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": device_code,
            "client_id": cid,
        },
        as_form=True,
        timeout_s=timeout_s,
    )
    access_token = str(data.get("access_token") or "").strip()
    if not access_token:
        raise NousPortalAuthError("Nous Portal token response missing access_token.")
    now = time.time()
    expires_in = int(data.get("expires_in") or 3600)
    record = {
        "provider": "nous",
        "portal_url": base,
        "inference_url": str(data.get("inference_url") or DEFAULT_NOUS_INFERENCE_URL).rstrip("/"),
        "access_token": access_token,
        "refresh_token": str(data.get("refresh_token") or ""),
        "obtained_at": now,
        "expires_at": now + expires_in,
        "grant_obtained_at": now,
    }
    save_nous_credentials(record, cred_path)
    return record


def refresh_nous_credentials(
    *,
    cred_path: Path | None = None,
    client_id: str | None = None,
    timeout_s: float = _HTTP_TIMEOUT_S,
) -> dict[str, Any]:
    """Refresh stored Nous Portal OAuth tokens using the saved refresh_token."""
    current = load_nous_credentials(cred_path)
    refresh_token = str(current.get("refresh_token") or "").strip()
    if not refresh_token:
        raise NousPortalAuthError("Nous Portal refresh_token is missing; sign in again.")
    base = str(current.get("portal_url") or DEFAULT_NOUS_PORTAL_URL).rstrip("/")
    cid = (client_id or os.environ.get("JAEGER_NOUS_CLIENT_ID") or DEFAULT_NOUS_CLIENT_ID).strip()
    data = _post_form_or_json(
        f"{base}/api/oauth/token",
        {"grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": cid},
        as_form=True,
        timeout_s=timeout_s,
    )
    access_token = str(data.get("access_token") or "").strip()
    if not access_token:
        raise NousPortalAuthError("Nous Portal refresh response missing access_token.")
    now = time.time()
    updated = {
        **current,
        "access_token": access_token,
        "refresh_token": str(data.get("refresh_token") or refresh_token),
        "obtained_at": now,
        "expires_at": now + int(data.get("expires_in") or 3600),
    }
    save_nous_credentials(updated, cred_path)
    return updated


def nous_auth_status(*, cred_path: Path | None = None) -> dict[str, Any]:
    """Return non-secret status of Jaeger's Nous Portal connection."""
    env_key = bool(os.environ.get("NOUS_API_KEY", "").strip())
    rec = load_nous_credentials(cred_path)
    has_oauth = bool(str(rec.get("access_token") or "").strip())
    expires_at = float(rec.get("expires_at") or 0.0)
    expired = bool(has_oauth and expires_at > 0 and time.time() >= expires_at)
    return {
        "provider": "nous",
        "configured": env_key or (has_oauth and not expired),
        "auth_mode": "api_key" if env_key else ("oauth_device_code" if has_oauth else "unconfigured"),
        "expired": expired,
        "inference_url": os.environ.get("NOUS_BASE_URL") or str(rec.get("inference_url") or DEFAULT_NOUS_INFERENCE_URL),
    }


def resolve_nous_api_key(*, cred_path: Path | None = None, auto_refresh: bool = True) -> tuple[str, str]:
    """Return `(bearer_token, inference_base_url)` from env or Jaeger's Nous OAuth store."""
    env_key = os.environ.get("NOUS_API_KEY", "").strip()
    base_url = (os.environ.get("NOUS_BASE_URL") or DEFAULT_NOUS_INFERENCE_URL).rstrip("/")
    if env_key:
        return env_key, base_url
    rec = load_nous_credentials(cred_path)
    token = str(rec.get("access_token") or "").strip()
    if not token:
        raise NousPortalAuthError(
            "Nous Portal is not configured. Set NOUS_API_KEY or complete Jaeger Nous device-code sign-in."
        )
    expires_at = float(rec.get("expires_at") or 0.0)
    if auto_refresh and expires_at > 0 and time.time() >= (expires_at - 60.0) and rec.get("refresh_token"):
        rec = refresh_nous_credentials(cred_path=cred_path)
        token = str(rec.get("access_token") or "").strip()
    return token, str(rec.get("inference_url") or base_url).rstrip("/")


def build_nous_portal_model(
    model_id: str,
    *,
    cred_path: Path | None = None,
    timeout_s: float | None = None,
) -> OpenAICompatModel:
    """Build an `OpenAICompatModel` configured for Nous Research Portal (`nous:*`)."""
    bare = model_id.split(":", 1)[1] if ":" in model_id else model_id
    token, base_url = resolve_nous_api_key(cred_path=cred_path)
    extra = {} if timeout_s is None else {"timeout_s": timeout_s}
    return OpenAICompatModel(
        bare or NOUS_FALLBACK_MODELS[0],
        api_key=token,
        base_url=base_url,
        require_api_key=True,
        **extra,
    )


__all__ = [
    "DEFAULT_NOUS_INFERENCE_URL",
    "DEFAULT_NOUS_PORTAL_URL",
    "NOUS_FALLBACK_MODELS",
    "DeviceCodeChallenge",
    "NousPortalAuthError",
    "build_nous_portal_model",
    "clear_nous_credentials",
    "default_nous_credentials_path",
    "exchange_nous_device_code",
    "load_nous_credentials",
    "nous_auth_status",
    "refresh_nous_credentials",
    "resolve_nous_api_key",
    "save_nous_credentials",
    "start_nous_device_login",
]
