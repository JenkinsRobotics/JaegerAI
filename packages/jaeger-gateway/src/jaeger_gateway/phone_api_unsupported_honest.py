"""Explicit honest error handlers (403/501) for Nous-only, secret-exposing, and Hermes-only endpoints."""

from __future__ import annotations

from typing import Any, Callable

from aiohttp import web

from .phone_api_state import no_store_json

_SECRET_ROUTES = (
    ("PUT", "/api/env"),
    ("DELETE", "/api/env"),
    ("POST", "/api/env/reveal"),
    ("PUT", "/api/config/raw"),
    ("PUT", "/api/credentials/pool"),
    ("DELETE", "/api/credentials/pool/{provider}/{index}"),
    ("POST", "/api/providers/validate"),
    ("POST", "/api/providers/custom-endpoints/validate"),
)

_NOUS_CLOUD_ROUTES = (
    ("GET", "/api/providers/oauth"),
    ("POST", "/api/providers/oauth/nous/handoff"),
    ("GET", "/api/providers/oauth/sessions/{session_id}"),
    ("GET", "/api/providers/oauth/{provider_id}"),
    ("GET", "/api/providers/oauth/{provider_id}/accounts"),
    ("DELETE", "/api/providers/oauth/{provider_id}/accounts/{entry_id}"),
    ("GET", "/api/providers/oauth/{provider_id}/poll/{session_id}"),
    ("POST", "/api/providers/oauth/{provider_id}/start"),
    ("POST", "/api/providers/oauth/{provider_id}/submit"),
    ("GET", "/api/cloud/agents"),
    ("POST", "/api/cloud/agents/{agent_id}/connect"),
    ("POST", "/api/cloud/agents/{agent_id}/start"),
    ("POST", "/api/cloud/agents/{agent_id}/token"),
    ("GET", "/api/cloud/machines"),
    ("POST", "/api/cloud/machines/refresh"),
    ("GET", "/api/portal"),
    ("GET", "/api/linear/issue"),
)

_HERMES_ONLY_ROUTES = (
    ("POST", "/api/hermes/update"),
    ("GET", "/api/hermes/update/active-work"),
    ("POST", "/api/hermes/update/cancel"),
    ("POST", "/api/hermes/update/channel"),
    ("GET", "/api/hermes/update/check"),
    ("GET", "/api/hermes/update/receipt"),
    ("POST", "/api/gateway/migrate"),
    ("POST", "/api/gateway/migrate/backends/apply"),
    ("POST", "/api/gateway/migrate/backends/restore"),
    ("GET", "/api/gateway-connections/{connection_id}/oauth"),
    ("POST", "/api/gateway-connections/{connection_id}/oauth/complete"),
    ("POST", "/api/gateway-connections/{connection_id}/oauth/start"),
    ("POST", "/api/gateway-connections/{connection_id}/ssh"),
    ("POST", "/api/webapp-access/start"),
    ("POST", "/api/webapp-access/stop"),
    ("POST", "/api/webapp-access/restart"),
    ("POST", "/api/ops/config-migrate"),
    ("POST", "/api/ops/import"),
    ("POST", "/api/ops/import-upload"),
    ("POST", "/api/ops/transfer/chunk"),
    ("POST", "/api/ops/transfer/restore"),
    ("DELETE", "/api/local-models/models/{model_id}"),
    ("POST", "/api/local-models/runtime/install"),
    ("POST", "/api/local-models/sideload"),
    ("GET", "/api/audio/elevenlabs/voices"),
    ("GET", "/api/audio/voice-live/gemini/models"),
    ("POST", "/api/audio/voice-live/release"),
    ("POST", "/api/audio/voice-live/session"),
    ("GET", "/api/console"),
    ("GET", "/api/display/ws"),
    ("GET", "/api/host-terminal"),
    ("GET", "/api/pty"),
)


def register_phone_honest_unsupported_routes(
    app: web.Application,
    *,
    require_auth: Callable[[web.Request], Any],
) -> None:
    """Register explicit honest 403/501 responses for secret, Nous-cloud, and Hermes-only endpoints."""

    async def secret_blocked(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json(
            {
                "detail": "Secret, .env, raw config, and credential-pool endpoints are disabled on the Jaeger phone bridge.",
                "reason": "secret_protection",
                "backend": "jaeger",
            },
            status=403,
        )

    async def nous_unavailable(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json(
            {
                "detail": "This endpoint requires Nous cloud OAuth credentials or Hermes Cloud Agents, which are not configured on Jaeger.",
                "reason": "requires_nous_credentials",
                "backend": "jaeger",
            },
            status=501,
        )

    async def hermes_only(request: web.Request) -> web.Response:
        await require_auth(request)
        return no_store_json(
            {
                "detail": "This Hermes-specific desktop, updater, daemon-migration, or relay endpoint is not supported on Jaeger.",
                "reason": "hermes_specific",
                "backend": "jaeger",
            },
            status=501,
        )

    for method, path in _SECRET_ROUTES:
        app.router.add_route(method, path, secret_blocked)
    for method, path in _NOUS_CLOUD_ROUTES:
        app.router.add_route(method, path, nous_unavailable)
    for method, path in _HERMES_ONLY_ROUTES:
        app.router.add_route(method, path, hermes_only)
