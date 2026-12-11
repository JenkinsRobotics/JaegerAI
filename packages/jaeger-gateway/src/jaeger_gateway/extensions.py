"""Gateway-owned extension discovery and persisted enablement."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable

from aiohttp import web

from .contracts.canonical import ExtensionState
from .routes_helpers import is_owner_actor, owner_local_only

if TYPE_CHECKING:
    from .store import GatewayStore


@dataclass(frozen=True)
class ExtensionSpec:
    id: str
    label: str
    description: str
    routes: tuple[str, ...] = ()


CATALOG = (
    ExtensionSpec("kanban", "Work Board", "Track workspace tasks on the Kanban board.", ("/v1/board", "/v1/board/cards")),
    ExtensionSpec("droid", "Robot & Droid OS", "Device telemetry and physical controls."),
    ExtensionSpec("avatar", "3D Avatar & Animatronics", "Avatar packs and stage cues."),
    ExtensionSpec("office", "Live Office & Star Map", "Agent presence and shared knowledge."),
    ExtensionSpec("creator", "Creator & Media Studio", "Content projects and media workflows."),
    ExtensionSpec("minecraft", "Minecraft Embodiment", "World and agent status."),
    ExtensionSpec("radio", "Radio", "Optional audio player."),
)


class ExtensionRegistry:
    def __init__(self, store: GatewayStore, *, board_probe: Callable[[], object] | None) -> None:
        self._store = store
        self._probes = {"kanban": board_probe} if board_probe is not None else {}
        self._healthy: dict[str, bool] = {}
        with store._connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS gateway_extensions (id TEXT PRIMARY KEY, enabled INTEGER NOT NULL)")

    def is_enabled(self, extension_id: str) -> bool:
        if extension_id not in self._probes:
            return False
        with self._store._connect() as conn:
            row = conn.execute("SELECT enabled FROM gateway_extensions WHERE id = ?", (extension_id,)).fetchone()
        return row is not None and row[0] == 1

    def _describe(self, spec: ExtensionSpec, enabled: bool) -> ExtensionState:
        installed = spec.id in self._probes
        return ExtensionState(
            id=spec.id,
            label=spec.label,
            description=spec.description,
            installed=installed,
            enabled=enabled,
            healthy=self._healthy.get(spec.id) if enabled else None,
            routes=list(spec.routes) if enabled else [],
            detail="" if installed else "This extension does not have an installed Gateway adapter.",
        )

    def snapshot(self) -> list[dict]:
        with self._store._connect() as conn:
            enabled = {row[0] for row in conn.execute("SELECT id FROM gateway_extensions WHERE enabled = 1")}
        return [
            self._describe(spec, spec.id in enabled and spec.id in self._probes).model_dump(mode="json")
            for spec in CATALOG
        ]

    def set_enabled(self, extension_id: str, enabled: bool) -> dict:
        spec = next((item for item in CATALOG if item.id == extension_id), None)
        if spec is None:
            raise KeyError(extension_id)
        if extension_id not in self._probes:
            raise ValueError("This extension does not have an installed Gateway adapter.")
        with self._store._connect() as conn:
            conn.execute(
                "INSERT INTO gateway_extensions (id, enabled) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET enabled = excluded.enabled",
                (extension_id, enabled),
            )
        return self._describe(spec, enabled).model_dump(mode="json")

    async def probe(self, extension_id: str) -> None:
        check = self._probes.get(extension_id)
        if check is None:
            return
        try:
            await asyncio.wait_for(asyncio.to_thread(check), timeout=2)
        except Exception as exc:
            self._healthy[extension_id] = False
            raise RuntimeError("The extension failed its readiness check.") from exc
        self._healthy[extension_id] = True


def register_extension_routes(app: web.Application, registry: ExtensionRegistry) -> None:
    async def list_extensions(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"error": "Extension discovery requires owner access."}, status=403)
        return web.json_response({"extensions": await asyncio.to_thread(registry.snapshot)})

    async def set_extension(request: web.Request) -> web.Response:
        if not owner_local_only(request):
            return web.json_response({"error": "Changing extensions requires local owner access."}, status=403)
        if request.content_type != "application/json":
            return web.json_response({"error": "Expected an application/json body."}, status=415)
        body = await request.json()
        if not isinstance(body, dict) or type(body.get("enabled")) is not bool:
            return web.json_response({"error": "enabled must be a boolean."}, status=400)
        try:
            if body["enabled"]:
                await registry.probe(request.match_info["extension_id"])
            result = await asyncio.to_thread(registry.set_enabled, request.match_info["extension_id"], body["enabled"])
        except KeyError:
            return web.json_response({"error": "Unknown extension."}, status=404)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=409)
        except RuntimeError as exc:
            return web.json_response({"error": str(exc)}, status=503)
        return web.json_response({"extension": result})

    app.router.add_get("/v1/extensions", list_extensions)
    app.router.add_put("/v1/extensions/{extension_id}", set_extension)
