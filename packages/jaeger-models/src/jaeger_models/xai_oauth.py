"""Native xAI Grok OAuth 2.0 device-code auth, token refresh, and direct OpenAI-compatible ModelPort.

Implements xAI's public OAuth 2.0 device-code flow (`https://auth.x.ai`) and
direct streaming/tool-calling inference against `https://api.x.ai/v1` using
JaegerAI's own encrypted vault — zero paid API keys and zero dependency on
external agent credential files.

Attribution: xAI OAuth 2.0 device-code endpoints, origin-pinning checks, and
refresh-token rotation semantics adapted from Nous Research's `hermes-agent`
(`hermes_cli/auth_xai.py`, MIT License).

Layering invariant: lives in `jaeger-models` and imports only stdlib + sibling
`jaeger_models` / `jaeger_contracts` modules.
"""

from __future__ import annotations

import base64
import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from jaeger_contracts import ModelProfile

from .providers import OpenAICompatModel

logger = logging.getLogger(__name__)

__all__ = [
    "DEFAULT_XAI_OAUTH_BASE_URL",
    "DEFAULT_XAI_OAUTH_MODELS",
    "XAI_OAUTH_CLIENT_ID",
    "XAI_OAUTH_DEVICE_CODE_URL",
    "XAI_OAUTH_DISCOVERY_URL",
    "XAI_OAUTH_ISSUER",
    "XAI_OAUTH_PREFIX",
    "XAI_OAUTH_SCOPE",
    "XaiOAuthError",
    "XaiOAuthModel",
    "discover_xai_oidc",
    "list_xai_oauth_models",
    "poll_xai_device_token",
    "refresh_xai_tokens",
    "request_xai_device_code",
    "validate_xai_https_url",
    "xai_token_is_expiring",
]

XAI_OAUTH_PREFIX = "xai-oauth:"
XAI_OAUTH_ISSUER = "https://auth.x.ai"
XAI_OAUTH_DISCOVERY_URL = f"{XAI_OAUTH_ISSUER}/.well-known/openid-configuration"
XAI_OAUTH_DEVICE_CODE_URL = f"{XAI_OAUTH_ISSUER}/oauth2/device/code"
XAI_OAUTH_CLIENT_ID = "b1a00492-073a-47ea-816f-4c329264a828"
XAI_OAUTH_SCOPE = "openid profile email offline_access grok-cli:access api:access"
DEVICE_CODE_GRANT_TYPE = "urn:ietf:params:oauth:grant-type:device_code"
DEFAULT_XAI_OAUTH_BASE_URL = "https://api.x.ai/v1"

DEFAULT_XAI_OAUTH_MODELS: tuple[tuple[str, str], ...] = (
    ("grok-4", "Grok 4 (xAI OAuth)"),
    ("grok-4-fast", "Grok 4 Fast (xAI OAuth)"),
    ("grok-3", "Grok 3 (xAI OAuth)"),
)


class XaiOAuthError(RuntimeError):
    """Structured xAI OAuth error with optional error code and relogin hint."""

    def __init__(self, message: str, *, code: str = "xai_oauth_error", relogin_required: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.relogin_required = relogin_required


def validate_xai_https_url(url: str, *, field: str = "url") -> str:
    """Pin OAuth and inference endpoints strictly to HTTPS on `x.ai` or `*.x.ai`."""
    raw = str(url or "").strip()
    parsed = urllib.parse.urlsplit(raw)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https":
        raise XaiOAuthError(f"Refusing non-HTTPS xAI {field}: {raw!r}", code="xai_invalid_scheme")
    if not host or (host != "x.ai" and not host.endswith(".x.ai")):
        raise XaiOAuthError(f"Refusing non-x.ai {field} host: {host!r}", code="xai_invalid_origin")
    return raw


def _http_json(
    url: str,
    *,
    method: str = "GET",
    form_data: Mapping[str, str] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout_s: float = 15.0,
) -> tuple[int, Any, str]:
    validate_xai_https_url(url, field="endpoint")
    req_headers = {"Accept": "application/json", "User-Agent": "JaegerAI-xAI-OAuth/1.0"}
    if headers:
        req_headers.update(headers)
    body: bytes | None = None
    if form_data is not None:
        req_headers["Content-Type"] = "application/x-www-form-urlencoded"
        body = urllib.parse.urlencode(form_data).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - pinned to https://*.x.ai
            raw_text = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw_text), raw_text
            except ValueError:
                return resp.status, None, raw_text
    except urllib.error.HTTPError as exc:
        raw_text = exc.read().decode("utf-8", errors="replace") if exc.fp is not None else ""
        try:
            parsed = json.loads(raw_text) if raw_text else None
        except ValueError:
            parsed = None
        return exc.code, parsed, raw_text
    except urllib.error.URLError as exc:
        raise XaiOAuthError(f"xAI network error: {exc.reason}", code="xai_network_error") from exc


def xai_jwt_exp(access_token: str) -> float | None:
    if not isinstance(access_token, str) or "." not in access_token:
        return None
    parts = access_token.split(".")
    if len(parts) < 2:
        return None
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        exp = claims.get("exp") if isinstance(claims, Mapping) else None
        return float(exp) if isinstance(exp, (int, float)) else None
    except (ValueError, UnicodeDecodeError):
        logger.debug("Could not decode xAI JWT expiry claim", exc_info=True)
        return None


def xai_token_is_expiring(access_token: str, *, skew_s: int | None = None, now: float | None = None) -> bool:
    exp = xai_jwt_exp(access_token)
    if exp is None:
        return False
    ts = time.time() if now is None else float(now)
    if skew_s is None:
        remaining = exp - ts
        # Short-lived device tokens (~15m) use a 120s lead; longer tokens refresh up to 1h early.
        skew = 120 if 0 < remaining <= 45 * 60 else 3600
    else:
        skew = max(0, int(skew_s))
    return exp <= ts + skew


def discover_xai_oidc(timeout_s: float = 15.0) -> dict[str, str]:
    status, payload, raw = _http_json(XAI_OAUTH_DISCOVERY_URL, timeout_s=timeout_s)
    if status != 200 or not isinstance(payload, Mapping):
        raise XaiOAuthError(f"xAI OIDC discovery failed (HTTP {status}): {raw[:200]}", code="xai_discovery_failed")
    endpoints = {
        "authorization_endpoint": validate_xai_https_url(str(payload.get("authorization_endpoint") or ""), field="authorization_endpoint"),
        "token_endpoint": validate_xai_https_url(str(payload.get("token_endpoint") or ""), field="token_endpoint"),
    }
    return endpoints


def request_xai_device_code(*, scope: str = XAI_OAUTH_SCOPE, timeout_s: float = 15.0) -> dict[str, Any]:
    status, payload, raw = _http_json(
        XAI_OAUTH_DEVICE_CODE_URL,
        method="POST",
        form_data={"client_id": XAI_OAUTH_CLIENT_ID, "scope": scope},
        timeout_s=timeout_s,
    )
    if status != 200 or not isinstance(payload, Mapping):
        raise XaiOAuthError(f"xAI device-code request failed (HTTP {status}): {raw[:240]}", code="device_code_request_failed")
    required = ("device_code", "user_code", "verification_uri", "expires_in", "interval")
    missing = [k for k in required if not payload.get(k)]
    if missing:
        raise XaiOAuthError(f"xAI device-code response missing fields: {', '.join(missing)}", code="device_code_invalid")
    return {
        "device_code": str(payload["device_code"]),
        "user_code": str(payload["user_code"]),
        "verification_uri": validate_xai_https_url(str(payload["verification_uri"]), field="verification_uri"),
        "verification_uri_complete": validate_xai_https_url(
            str(payload.get("verification_uri_complete") or payload["verification_uri"]),
            field="verification_uri_complete",
        ),
        "expires_in": int(payload["expires_in"]),
        "interval": max(1, int(payload["interval"])),
    }


def poll_xai_device_token(
    token_endpoint: str,
    device_code: str,
    *,
    timeout_s: float = 15.0,
) -> tuple[str, dict[str, Any] | None]:
    """Perform one non-blocking RFC 8628 poll step.

    Returns ``("pending", None)``, ``("slow_down", None)``, or ``("ok", tokens_dict)``.
    Raises :class:`XaiOAuthError` on terminal errors (denied, expired, malformed).
    """
    status, payload, raw = _http_json(
        token_endpoint,
        method="POST",
        form_data={
            "grant_type": DEVICE_CODE_GRANT_TYPE,
            "client_id": XAI_OAUTH_CLIENT_ID,
            "device_code": device_code,
        },
        timeout_s=timeout_s,
    )
    if status == 200 and isinstance(payload, Mapping):
        access = str(payload.get("access_token") or "").strip()
        refresh = str(payload.get("refresh_token") or "").strip()
        if not access or not refresh:
            raise XaiOAuthError("xAI token response missing access_token or refresh_token.", code="xai_token_invalid")
        return "ok", {
            "access_token": access,
            "refresh_token": refresh,
            "id_token": str(payload.get("id_token") or "").strip(),
            "token_type": str(payload.get("token_type") or "Bearer").strip() or "Bearer",
            "expires_in": payload.get("expires_in"),
        }
    err_code = str(payload.get("error") or "") if isinstance(payload, Mapping) else ""
    if err_code == "authorization_pending":
        return "pending", None
    if err_code == "slow_down":
        return "slow_down", None
    desc = (
        str(payload.get("error_description") or err_code or raw[:200])
        if isinstance(payload, Mapping)
        else raw[:200]
    )
    raise XaiOAuthError(f"xAI device authorization failed: {desc}", code=err_code or "xai_device_failed")


def refresh_xai_tokens(
    refresh_token: str,
    *,
    token_endpoint: str = "",
    timeout_s: float = 20.0,
) -> dict[str, Any]:
    rt = str(refresh_token or "").strip()
    if not rt:
        raise XaiOAuthError("xAI OAuth missing refresh_token.", code="xai_missing_refresh", relogin_required=True)
    endpoint = validate_xai_https_url(
        token_endpoint.strip() or discover_xai_oidc(timeout_s=timeout_s)["token_endpoint"],
        field="token_endpoint",
    )
    status, payload, raw = _http_json(
        endpoint,
        method="POST",
        form_data={"grant_type": "refresh_token", "client_id": XAI_OAUTH_CLIENT_ID, "refresh_token": rt},
        timeout_s=timeout_s,
    )
    if status != 200 or not isinstance(payload, Mapping):
        if status == 403:
            raise XaiOAuthError(
                f"xAI OAuth returned HTTP 403 (subscription tier not enabled for OAuth API access): {raw[:200]}",
                code="xai_oauth_tier_denied",
                relogin_required=False,
            )
        raise XaiOAuthError(
            f"xAI token refresh failed (HTTP {status}): {raw[:200]}",
            code="xai_refresh_failed",
            relogin_required=status in (400, 401),
        )
    access = str(payload.get("access_token") or "").strip()
    if not access:
        raise XaiOAuthError("xAI refresh response missing access_token.", code="xai_refresh_missing_access")
    return {
        "access_token": access,
        "refresh_token": str(payload.get("refresh_token") or rt).strip(),
        "id_token": str(payload.get("id_token") or "").strip(),
        "token_type": str(payload.get("token_type") or "Bearer").strip() or "Bearer",
        "expires_in": payload.get("expires_in"),
    }


def list_xai_oauth_models(
    access_token: str,
    *,
    base_url: str = DEFAULT_XAI_OAUTH_BASE_URL,
    timeout_s: float = 8.0,
) -> list[dict[str, Any]]:
    """List live Grok chat models available to this xAI OAuth token."""
    clean_base = validate_xai_https_url(base_url, field="base_url").rstrip("/")
    entries: list[dict[str, Any]] = []
    try:
        status, payload, _raw = _http_json(
            f"{clean_base}/models",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout_s=timeout_s,
        )
        if status == 200 and isinstance(payload, Mapping) and isinstance(payload.get("data"), list):
            seen: set[str] = set()
            for item in payload["data"]:
                if not isinstance(item, Mapping):
                    continue
                slug = str(item.get("id") or "").strip()
                if not slug or slug in seen:
                    continue
                low = slug.lower()
                if any(tok in low for tok in ("image", "imagine", "video", "embed", "tts", "audio")):
                    continue
                seen.add(slug)
                entries.append(
                    {
                        "id": f"{XAI_OAUTH_PREFIX}{slug}",
                        "provider": "xai-oauth",
                        "label": f"{slug} (xAI OAuth)",
                        "available": True,
                        "billing_mode": "included",
                        "auth_method": "oauth_device_code",
                    }
                )
    except XaiOAuthError:
        logger.debug("Could not query live xAI /models list; using fallback catalog", exc_info=True)
    if entries:
        from .grok_cli import _format_grok_display_name, _grok_sort_key

        entries.sort(key=lambda item: _grok_sort_key(str(item["id"]).removeprefix(XAI_OAUTH_PREFIX)))
        for item in entries:
            bare = str(item["id"]).removeprefix(XAI_OAUTH_PREFIX)
            item["label"] = _format_grok_display_name(bare)
        return entries
    return [
        {
            "id": f"{XAI_OAUTH_PREFIX}{slug}",
            "provider": "xai-oauth",
            "label": label,
            "available": True,
            "billing_mode": "included",
            "auth_method": "oauth_device_code",
        }
        for slug, label in DEFAULT_XAI_OAUTH_MODELS
    ]


@dataclass
class XaiOAuthModel:
    """Direct streaming/tool-calling `ModelPort` backed by a live xAI OAuth Bearer token."""

    slug: str
    token_provider: Callable[[], str]
    base_url: str = DEFAULT_XAI_OAUTH_BASE_URL
    timeout_s: float = 120.0

    def __post_init__(self) -> None:
        self.slug = self.slug.removeprefix(XAI_OAUTH_PREFIX).strip()
        if not self.slug:
            raise ValueError("xai-oauth model slug is required")
        self.base_url = validate_xai_https_url(self.base_url, field="base_url").rstrip("/")
        self.model_id = f"{XAI_OAUTH_PREFIX}{self.slug}"
        self._cached_token: str = ""
        self._cached_client: OpenAICompatModel | None = None

    @property
    def name(self) -> str:
        return self.model_id

    def profile(self, model_id: str) -> ModelProfile:
        return ModelProfile(model_id=model_id, provider="xai-oauth", context_window=256_000)

    def _get_client(self, token: str) -> OpenAICompatModel:
        if self._cached_client is not None and self._cached_token == token:
            return self._cached_client
        client = OpenAICompatModel(
            self.slug,
            api_key=token,
            base_url=self.base_url,
            require_api_key=True,
            timeout_s=self.timeout_s,
        )
        self._cached_token = token
        self._cached_client = client
        return client

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 16384,
        **kwargs: Any,
    ) -> dict[str, Any]:
        token = self.token_provider()
        client = self._get_client(token)
        result = dict(client.complete(messages, tools=tools, temperature=temperature, max_tokens=max_tokens, **kwargs))
        result.setdefault("served_model", self.slug)
        result["model"] = self.model_id
        result["provider"] = "xai-oauth"
        return result
