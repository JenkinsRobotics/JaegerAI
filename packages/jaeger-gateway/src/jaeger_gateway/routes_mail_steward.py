"""Owner-local authenticated HTTP routes for the Jaeger-owned Mail Steward add-on.

Authorization invariants:
- Even when GatewayAuthPolicy runs with production defaults
  (`allow_loopback_unauthenticated=True`), every `/v1/addons/mail-steward/*`
  route requires an explicit `Authorization: Bearer <token>` matching an owner
  token in `auth_policy.tokens` (`owner:*`, excluding synthetic unauthenticated
  actors) AND a direct loopback origin (`request.remote` loopback, no proxy
  forwarding headers).
- Non-loopback callers are rejected (403) even with a valid owner bearer token.
- `PUT /v1/addons/mail-steward/settings` performs a safe partial update:
  omitted top-level fields preserve existing saved values (including `accounts`
  and `rules`); unknown fields are rejected (400); `live_gates` is server-managed.
- `POST /v1/addons/mail-steward/run` never allows `force` to bypass disabled.
"""

from __future__ import annotations

import asyncio
import hmac
import json
from typing import Any

from aiohttp import web

from .auth import GatewayAuthPolicy
from .mail_steward_auth import MailStewardNativeAuth
from .routes_helpers import has_owner_access

_PROXY_HEADERS = (
    "x-forwarded-for",
    "x-real-ip",
    "cf-connecting-ip",
    "forwarded",
    "tailscale-user-login",
)


def _check_direct_loopback(request: web.Request) -> web.Response | None:
    remote = str(request.remote or "").strip()
    if not GatewayAuthPolicy._is_loopback(remote):
        return _error("Owner-local loopback origin required", 403)
    for hdr in _PROXY_HEADERS:
        if hdr in request.headers:
            return _error("Direct loopback origin required", 403)
    return None


def _match_owner_policy_token(
    token: str,
    auth_policy: GatewayAuthPolicy | None,
) -> str | None:
    if auth_policy is None or not auth_policy.tokens:
        return None
    for secret, actor in auth_policy.tokens.items():
        if secret and hmac.compare_digest(token, secret):
            return str(actor)
    return None


def _authorize_owner_local_bearer(
    request: web.Request,
    auth_policy: GatewayAuthPolicy | None,
) -> web.Response | None:
    """Require an explicit valid owner bearer token AND direct loopback origin."""
    auth_header = str(request.headers.get("Authorization") or "").strip()
    if not auth_header.lower().startswith("bearer "):
        return _error("Explicit owner bearer token required", 401)
    token = auth_header[7:].strip()
    if not token:
        return _error("Explicit owner bearer token required", 401)

    if auth_policy is None or not auth_policy.tokens:
        return _error("Explicit owner bearer token required", 401)
    matched_actor = _match_owner_policy_token(token, auth_policy)
    if matched_actor is None:
        return _error("Invalid bearer token", 401)
    if not matched_actor.startswith("owner:") or matched_actor in ("owner:loopback", "owner:lan"):
        return _error("Owner-local authenticated access required", 403)
    if not has_owner_access(request):
        return _error("Owner-local authenticated access required", 403)

    return _check_direct_loopback(request)


def _error(message: str, status: int = 400) -> web.Response:
    return web.json_response({"ok": False, "error": message}, status=status)


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


async def _read_json_body(request: web.Request, *, allow_empty: bool = False) -> dict[str, Any] | web.Response:
    raw = await request.read()
    if not raw or not raw.strip():
        if allow_empty:
            return {}
        return _error("Expected JSON body", 400)
    if request.content_type != "application/json":
        return _error("Expected application/json", 415)
    if len(raw) > 65_536:
        return _error("Payload too large", 413)
    try:
        parsed = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
    except (ValueError, RecursionError):
        return _error("Invalid JSON body", 400)
    if not isinstance(parsed, dict):
        return _error("Expected JSON object", 400)
    return parsed


def register_mail_steward_routes(
    app: web.Application,
    *,
    service: Any = None,
    auth_policy: GatewayAuthPolicy | None = None,
    mail_steward_auth: MailStewardNativeAuth | None = None,
) -> None:
    """Register owner-local bearer-gated Mail Steward add-on routes under /v1/addons/mail-steward."""

    _ = mail_steward_auth

    def _guard(request: web.Request) -> web.Response | None:
        denied = _authorize_owner_local_bearer(request, auth_policy)
        if denied is not None:
            return denied
        if service is None:
            return _error("Mail Steward add-on service unavailable", 503)
        return None

    async def post_auth_session(request: web.Request) -> web.Response:
        del request
        return _error(
            "Loopback TCP token minting is permanently disabled; use the process-bound AF_UNIX native proxy",
            410,
        )

    async def get_status(request: web.Request) -> web.Response:
        denied = _guard(request)
        if denied is not None:
            return denied
        snap = await asyncio.to_thread(service.snapshot)
        return web.json_response({"ok": True, **snap}, headers={"Cache-Control": "no-store"})

    async def get_settings(request: web.Request) -> web.Response:
        denied = _guard(request)
        if denied is not None:
            return denied
        settings = await asyncio.to_thread(service.get_settings)
        return web.json_response({"ok": True, "settings": settings}, headers={"Cache-Control": "no-store"})

    async def put_settings(request: web.Request) -> web.Response:
        denied = _guard(request)
        if denied is not None:
            return denied
        body = await _read_json_body(request)
        if isinstance(body, web.Response):
            return body
        try:
            saved = await asyncio.to_thread(service.update_settings, body)
        except ValueError as exc:
            return _error(str(exc), 400)
        state = await asyncio.to_thread(service.get_state)
        return web.json_response(
            {"ok": True, "settings": saved, "state": state},
            headers={"Cache-Control": "no-store"},
        )

    async def post_disable(request: web.Request) -> web.Response:
        denied = _guard(request)
        if denied is not None:
            return denied
        saved = await asyncio.to_thread(service.disable)
        state = await asyncio.to_thread(service.get_state)
        return web.json_response(
            {"ok": True, "settings": saved, "state": state},
            headers={"Cache-Control": "no-store"},
        )

    async def post_run(request: web.Request) -> web.Response:
        denied = _guard(request)
        if denied is not None:
            return denied
        body = await _read_json_body(request, allow_empty=True)
        if isinstance(body, web.Response):
            return body
        if "force" in body:
            return _error("force is not supported; disabled state cannot be bypassed", 400)
        run_res = await asyncio.to_thread(service.run_once)
        state = await asyncio.to_thread(service.get_state)
        return web.json_response(
            {"ok": bool(run_res.get("ok", False)), "run": run_res, "state": state},
            headers={"Cache-Control": "no-store"},
        )

    async def get_ledger(request: web.Request) -> web.Response:
        denied = _guard(request)
        if denied is not None:
            return denied
        raw_limit = request.query.get("limit", "50")
        try:
            limit = int(raw_limit)
        except ValueError:
            return _error("limit must be an integer", 400)
        data = await asyncio.to_thread(service.list_ledger_records, limit=limit)
        return web.json_response({"ok": True, **data}, headers={"Cache-Control": "no-store"})

    async def get_discover_accounts(request: web.Request) -> web.Response:
        denied = _guard(request)
        if denied is not None:
            return denied
        data = await asyncio.to_thread(service.discover_accounts)
        return web.json_response(data, headers={"Cache-Control": "no-store"})

    async def post_command(request: web.Request) -> web.Response:
        denied = _guard(request)
        if denied is not None:
            return denied
        body = await _read_json_body(request)
        if isinstance(body, web.Response):
            return body
        command = body.get("command")
        provider = body.get("provider") or body.get("account")
        rfc_message_id = body.get("rfc_message_id")
        if not isinstance(command, str) or not isinstance(provider, str) or not isinstance(rfc_message_id, str):
            return _error("command, provider/account, and rfc_message_id are required strings", 400)
        try:
            res = await asyncio.to_thread(
                service.execute_command,
                command,
                provider_or_account=provider,
                rfc_message_id=rfc_message_id,
                source=body.get("source") if isinstance(body.get("source"), str) else None,
                destination=body.get("destination") if isinstance(body.get("destination"), str) else None,
                tag=body.get("tag") if isinstance(body.get("tag"), str) else None,
            )
        except KeyError as exc:
            return _error(str(exc), 400)
        safe_res = {
            k: v
            for k, v in res.items()
            if k not in {"rfc_message_id", "source", "destination", "details"}
        }
        return web.json_response(safe_res, headers={"Cache-Control": "no-store"})

    app.router.add_post("/v1/addons/mail-steward/auth/session", post_auth_session)
    app.router.add_get("/v1/addons/mail-steward/status", get_status)
    app.router.add_get("/v1/addons/mail-steward/settings", get_settings)
    app.router.add_put("/v1/addons/mail-steward/settings", put_settings)
    app.router.add_post("/v1/addons/mail-steward/disable", post_disable)
    app.router.add_post("/v1/addons/mail-steward/run", post_run)
    app.router.add_get("/v1/addons/mail-steward/ledger", get_ledger)
    app.router.add_get("/v1/addons/mail-steward/accounts/discover", get_discover_accounts)
    app.router.add_post("/v1/addons/mail-steward/command", post_command)
