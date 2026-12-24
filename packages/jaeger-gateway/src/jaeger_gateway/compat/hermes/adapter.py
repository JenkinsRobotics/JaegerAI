"""Unified Hermes iOS / Web Protocol Compatibility Adapter for Jaeger Gateway.

Consolidates all Hermes compatibility surfaces (`routes_hermes_mobile`, `routes_hermes_parity`,
`routes_hermes_iphone_bridge`, and Hermes RoomLink auth delegation) behind a single clean adapter
package boundary so `server.py` has zero direct imports of Hermes/phone modules.

Behavior-preserving invariant: when enabled (the default), mounts 100% of Hermes iOS REST,
PKCE auth, session, model, group-chat, and WebSocket RPC contracts identically. When disabled
(`JAEGER_HERMES_COMPAT_ENABLED=0`), Jaeger Core, Model Management, Nexus WebUI, and Autonomy
run cleanly with zero Hermes compatibility routes mounted.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aiohttp import web

HERMES_ADAPTER_KEY: web.AppKey[HermesCompatAdapter] = web.AppKey("hermes_compat_adapter", object)  # type: ignore[arg-type]


def hermes_compat_enabled() -> bool:
    """Return True unless explicitly disabled via `JAEGER_HERMES_COMPAT_ENABLED=0`."""
    raw = os.environ.get("JAEGER_HERMES_COMPAT_ENABLED", "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


@dataclass(frozen=True)
class HermesCompatAdapter:
    """Explicit boundary metadata for the Hermes iOS / Web compatibility adapter."""

    enabled: bool
    mounted: bool
    surfaces: tuple[str, ...] = ()
    protocol_version: str = "hermes-compat-v2"

    def to_dict(self) -> dict[str, Any]:
        return {
            "adapter": "hermes_compat",
            "enabled": self.enabled,
            "mounted": self.mounted,
            "surfaces": list(self.surfaces),
            "protocol_version": self.protocol_version,
        }


def _is_roomlink_run_path(path: str, method: str) -> bool:
    """Match only the exact RoomLink `/v1/runs*` routes (never `GET /v1/runs` or `/cancel`)."""
    if path == "/v1/runs":
        return method == "POST"
    if not path.startswith("/v1/runs/"):
        return False
    tail = path.removeprefix("/v1/runs/").strip("/")
    parts = [p for p in tail.split("/") if p]
    if len(parts) == 1:
        return method == "GET"
    if len(parts) == 2 and parts[1] in ("stop", "approval", "resolve-unknown"):
        return method == "POST"
    return False


async def dispatch_roomlink_request(request: web.Request) -> web.StreamResponse | None:
    """Delegate authenticated `HermesRoom ` `/v1/runs*` requests to the mounted RoomLink adapter."""
    auth_header = request.headers.get("Authorization") or ""
    if not auth_header.startswith("HermesRoom "):
        return None
    if not (request.path.startswith("/v1/room-members/") or _is_roomlink_run_path(request.path, request.method)):
        return None
    from .phone_api_roomlink import ROOMLINK_RUNS_KEY

    rl = request.app.get(ROOMLINK_RUNS_KEY)
    if isinstance(rl, Mapping):
        if request.path == "/v1/runs" and request.method == "POST":
            return await rl["create"](request)
        if request.path.startswith("/v1/runs/") and request.path.count("/") == 3 and request.method == "GET":
            return await rl["get"](request)
    return None


def is_roomlink_passthrough(request: web.Request) -> bool:
    """Return True when a `HermesRoom ` request bypasses standard bearer auth for RoomLink handling."""
    return (
        (request.headers.get("Authorization") or "").startswith("HermesRoom ")
        and (
            request.path.startswith("/v1/room-members/")
            or _is_roomlink_run_path(request.path, request.method)
        )
    )


def register_hermes_compat_adapter(
    app: web.Application,
    *,
    state_dir: Path,
    autonomy_subagents_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
    enabled: bool | None = None,
    **bridge_kwargs: Any,
) -> HermesCompatAdapter:
    """Mount all Hermes compatibility surfaces behind one toggleable adapter boundary."""
    is_enabled = hermes_compat_enabled() if enabled is None else bool(enabled)
    mounted_surfaces: list[str] = []
    if is_enabled:
        from .routes_hermes_iphone_bridge import register_hermes_iphone_bridge_routes
        from .routes_hermes_mobile import register_hermes_mobile_routes
        from .routes_hermes_parity import register_hermes_parity_routes

        mobile_store = register_hermes_mobile_routes(
            app,
            state_dir=state_dir,
            autonomy_subagents_handler=autonomy_subagents_handler,
        )
        mounted_surfaces.append("hermes_mobile")
        register_hermes_parity_routes(
            app,
            state_dir=state_dir,
            autonomy_subagents_handler=autonomy_subagents_handler,
        )
        mounted_surfaces.append("hermes_parity")
        kwargs = dict(bridge_kwargs)
        kwargs.setdefault("install_id", mobile_store.phone_install_id())
        register_hermes_iphone_bridge_routes(app, **kwargs)
        mounted_surfaces.append("hermes_iphone_bridge")

    adapter = HermesCompatAdapter(
        enabled=is_enabled,
        mounted=bool(mounted_surfaces),
        surfaces=tuple(mounted_surfaces),
    )
    app[HERMES_ADAPTER_KEY] = adapter
    return adapter


def register_hermes_adapter(
    app: web.Application,
    *,
    enabled: bool | None = None,
    **bridge_kwargs: Any,
) -> HermesCompatAdapter:
    """Backwards-compatible entrypoint mounting the Hermes iPhone/Web bridge surface."""
    is_enabled = hermes_compat_enabled() if enabled is None else bool(enabled)
    mounted = False
    if is_enabled:
        from .routes_hermes_iphone_bridge import register_hermes_iphone_bridge_routes

        register_hermes_iphone_bridge_routes(app, **bridge_kwargs)
        mounted = True
    adapter = HermesCompatAdapter(
        enabled=is_enabled,
        mounted=mounted,
        surfaces=("hermes_iphone_bridge",) if mounted else (),
    )
    app[HERMES_ADAPTER_KEY] = adapter
    return adapter


__all__ = [
    "HERMES_ADAPTER_KEY",
    "HermesCompatAdapter",
    "dispatch_roomlink_request",
    "hermes_compat_enabled",
    "is_roomlink_passthrough",
    "register_hermes_adapter",
    "register_hermes_compat_adapter",
]
