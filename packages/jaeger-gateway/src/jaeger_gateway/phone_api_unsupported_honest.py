"""Explicit honest error handlers (403/501) for Nous-only, secret-exposing, and Hermes-only endpoints."""

from __future__ import annotations

from typing import Any, Callable

from aiohttp import web

from .phone_api_state import no_store_json

_SECRET_ROUTES = (
    ("GET", "/api/env"),
    ("PUT", "/api/env"),
    ("DELETE", "/api/env"),
    ("POST", "/api/env/reveal"),
    ("GET", "/api/config/raw"),
    ("PUT", "/api/config/raw"),
    ("GET", "/api/credentials/pool"),
    ("PUT", "/api/credentials/pool"),
    ("DELETE", "/api/credentials/pool/{provider}/{index}"),
    ("POST", "/api/providers/validate"),
    ("GET", "/api/providers/custom-endpoints"),
    ("POST", "/api/providers/custom-endpoints"),
    ("POST", "/api/providers/custom-endpoints/validate"),
    ("DELETE", "/api/providers/custom-endpoints/{endpoint_id}"),
    ("POST", "/api/providers/custom-endpoints/{endpoint_id}/activate"),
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
    ("POST", "/api/gateway/drain"),
    ("POST", "/api/gateway/migrate"),
    ("GET", "/api/gateway/migrate/plan"),
    ("POST", "/api/gateway/migrate/backends/apply"),
    ("GET", "/api/gateway/migrate/backends/plan"),
    ("POST", "/api/gateway/migrate/backends/restore"),
    ("GET", "/api/gateway/migrate/backends/status"),
    ("POST", "/api/gateway/restart"),
    ("POST", "/api/gateway/start"),
    ("POST", "/api/gateway/stop"),
    ("GET", "/api/gateway-connections"),
    ("POST", "/api/gateway-connections"),
    ("GET", "/api/gateway-connections/last-used"),
    ("GET", "/api/gateway-connections/launch-mode"),
    ("PUT", "/api/gateway-connections/launch-mode"),
    ("GET", "/api/gateway-connections/{connection_id}"),
    ("DELETE", "/api/gateway-connections/{connection_id}"),
    ("GET", "/api/gateway-connections/{connection_id}/oauth"),
    ("POST", "/api/gateway-connections/{connection_id}/oauth/complete"),
    ("POST", "/api/gateway-connections/{connection_id}/oauth/start"),
    ("POST", "/api/gateway-connections/{connection_id}/primary"),
    ("POST", "/api/gateway-connections/{connection_id}/ssh"),
    ("POST", "/api/gateway-connections/{connection_id}/test"),
    ("POST", "/api/desktop-plugins/adopt"),
    ("GET", "/api/desktop-plugins/list"),
    ("GET", "/api/desktop-plugins/read"),
    ("POST", "/api/desktop-plugins/reconcile"),
    ("GET", "/api/desktop-plugins/root"),
    ("POST", "/api/dashboard/agent-plugins/activate"),
    ("POST", "/api/dashboard/agent-plugins/install"),
    ("POST", "/api/dashboard/agent-plugins/update-all"),
    ("GET", "/api/dashboard/agent-plugins/{name:path}"),
    ("POST", "/api/dashboard/agent-plugins/{name:path}/disable"),
    ("POST", "/api/dashboard/agent-plugins/{name:path}/enable"),
    ("POST", "/api/dashboard/agent-plugins/{name:path}/update"),
    ("POST", "/api/webapp/socket-ticket"),
    ("POST", "/api/webapp/window-ticket"),
    ("GET", "/api/webapp-access/status"),
    ("POST", "/api/webapp-access/start"),
    ("POST", "/api/webapp-access/stop"),
    ("POST", "/api/webapp-access/restart"),
    ("GET", "/webapp/launch"),
    ("GET", "/webapp/window"),
    ("POST", "/webapp/window-session"),
    ("POST", "/api/ops/backup"),
    ("GET", "/api/ops/backup/chunk"),
    ("GET", "/api/ops/backup/download"),
    ("GET", "/api/ops/checkpoints"),
    ("POST", "/api/ops/checkpoints/prune"),
    ("POST", "/api/ops/config-migrate"),
    ("POST", "/api/ops/debug-share"),
    ("GET", "/api/ops/doctor"),
    ("POST", "/api/ops/dump"),
    ("GET", "/api/ops/hooks"),
    ("POST", "/api/ops/import"),
    ("POST", "/api/ops/import-upload"),
    ("POST", "/api/ops/prompt-size"),
    ("GET", "/api/ops/security-audit"),
    ("POST", "/api/ops/transfer/chunk"),
    ("POST", "/api/ops/transfer/restore"),
    ("POST", "/api/local-models/activate"),
    ("GET", "/api/local-models/catalog"),
    ("POST", "/api/local-models/download"),
    ("POST", "/api/local-models/download-browsed"),
    ("POST", "/api/local-models/download/pause"),
    ("POST", "/api/local-models/download/resume"),
    ("POST", "/api/local-models/eject"),
    ("GET", "/api/local-models/jobs"),
    ("GET", "/api/local-models/jobs/{job_id}"),
    ("DELETE", "/api/local-models/models/{model_id}"),
    ("POST", "/api/local-models/quickstart"),
    ("POST", "/api/local-models/runtime/install"),
    ("GET", "/api/local-models/search"),
    ("GET", "/api/local-models/search/files"),
    ("GET", "/api/local-models/server"),
    ("POST", "/api/local-models/sideload"),
    ("GET", "/api/audio/elevenlabs/voices"),
    ("GET", "/api/audio/speak-stream"),
    ("GET", "/api/audio/transcribe-stream"),
    ("GET", "/api/audio/voice-live/gemini/models"),
    ("POST", "/api/audio/voice-live/release"),
    ("POST", "/api/audio/voice-live/session"),
    ("POST", "/api/messaging/catalog/{name}/install"),
    ("GET", "/api/messaging/relay"),
    ("POST", "/api/messaging/relay/link/{code}"),
    ("DELETE", "/api/messaging/relay/{platform}/accounts/{platform_user_id}"),
    ("POST", "/api/messaging/relay/{platform}/link"),
    ("POST", "/api/messaging/telegram/onboarding/start"),
    ("GET", "/api/messaging/telegram/onboarding/{pairing_id}"),
    ("POST", "/api/messaging/telegram/onboarding/{pairing_id}/apply"),
    ("POST", "/api/messaging/whatsapp/onboarding/start"),
    ("GET", "/api/messaging/whatsapp/onboarding/{pairing_id}"),
    ("POST", "/api/messaging/whatsapp/onboarding/{pairing_id}/apply"),
    ("POST", "/api/skills/hub/install"),
    ("POST", "/api/skills/hub/uninstall"),
    ("POST", "/api/skills/hub/update"),
    ("GET", "/api/console"),
    ("GET", "/api/display/ws"),
    ("GET", "/api/events"),
    ("GET", "/api/host-terminal"),
    ("GET", "/api/pty"),
    ("GET", "/api/pub"),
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
