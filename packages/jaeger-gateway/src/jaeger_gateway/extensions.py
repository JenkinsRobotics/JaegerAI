"""Gateway-owned extension discovery and persisted enablement."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
from dataclasses import dataclass
import logging
from threading import Thread
from typing import TYPE_CHECKING, Any, Callable, Mapping

from aiohttp import web

from .contracts.canonical import ExtensionState
from .routes_helpers import is_owner_actor, owner_local_only

if TYPE_CHECKING:
    from .store import GatewayStore

logger = logging.getLogger(__name__)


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
    ExtensionSpec("hardware", "Hardware", "Physical device adapters."),
    ExtensionSpec("choreography", "Choreography", "Stage cues and motion sequences."),
    ExtensionSpec("youtube", "YouTube", "YouTube reference and studio tools."),
    ExtensionSpec("business", "Business", "Business workflows and records."),
    ExtensionSpec("channels", "Messaging Channels", "External messaging adapters."),
    ExtensionSpec(
        "worldview",
        "Worldview Globe",
        "Interactive 3D globe with Gateway-owned sourced geographic events.",
        ("/v1/worldview/state", "/v1/worldview/select", "/v1/worldview/command"),
    ),
)
_SPECS = {spec.id: spec for spec in CATALOG}


class ExtensionUnavailable(RuntimeError):
    """An adapter cannot perform an operation now."""


class ExtensionRegistry:
    """Own enablement and isolate each installed adapter's readiness work."""

    def __init__(self, store: GatewayStore, *, probes: Mapping[str, Callable[[], object]]) -> None:
        self._store = store
        self._probes = dict(probes)
        self._plugins = None
        self._jobs: dict[str, tuple[str, Future[Any]]] = {}
        self._health: dict[str, tuple[bool, str]] = {}
        self._disable_revisions: dict[str, int] = {}
        self._configuration_lock = asyncio.Lock()
        with store._connect() as conn:
            conn.execute("CREATE TABLE IF NOT EXISTS gateway_extensions (id TEXT PRIMARY KEY, enabled INTEGER NOT NULL)")

    def bind_plugins(self, plugins):
        self._plugins = plugins

    def _managed(self, key):
        from .workflow_catalog import LEGACY_ALIASES
        return LEGACY_ALIASES.get(key) if self._plugins is not None else None

    def is_enabled(self, extension_id: str) -> bool:
        if self._plugins is not None and (pid := self._managed(extension_id)):
            service = "studio" if pid == "youtube-director" else "workflow"
            return self._plugins.service(pid, service) is not None
        if extension_id not in self._probes:
            return False
        with self._store._connect() as conn:
            row = conn.execute("SELECT enabled FROM gateway_extensions WHERE id = ?", (extension_id,)).fetchone()
        return row is not None and row[0] == 1

    def _describe(self, spec: ExtensionSpec, enabled: bool) -> ExtensionState:
        installed = spec.id in self._probes
        healthy, detail = self._health.get(spec.id, (None, "")) if enabled else (None, "")
        return ExtensionState(
            id=spec.id,
            label=spec.label,
            description=spec.description,
            installed=installed,
            enabled=enabled,
            healthy=healthy,
            routes=list(spec.routes) if enabled else [],
            detail=detail if installed else "This extension does not have an installed Gateway adapter.",
        )

    def snapshot(self) -> list[dict]:
        with self._store._connect() as conn:
            enabled = {row[0] for row in conn.execute("SELECT id FROM gateway_extensions WHERE enabled = 1")}
        return [
            self._describe(spec, spec.id in enabled and spec.id in self._probes).model_dump(mode="json")
            for spec in CATALOG if not self._managed(spec.id)
        ]

    def _write_enabled(self, spec: ExtensionSpec, enabled: bool) -> dict:
        with self._store._connect() as conn:
            conn.execute(
                "INSERT INTO gateway_extensions (id, enabled) VALUES (?, ?) "
                "ON CONFLICT(id) DO UPDATE SET enabled = excluded.enabled",
                (spec.id, enabled),
            )
        return self._describe(spec, enabled).model_dump(mode="json")

    async def set_enabled(self, extension_id: str, enabled: bool) -> dict:
        spec = _SPECS[extension_id]
        if self._managed(extension_id):
            raise ValueError("Use Settings → Plugins to manage this extension.")
        if extension_id not in self._probes:
            raise ValueError("This extension does not have an installed Gateway adapter.")
        revision = self._disable_revisions.get(extension_id, 0)
        if enabled:
            await self._probe(extension_id)
        else:
            self._disable_revisions[extension_id] = revision + 1
        async with self._configuration_lock:
            if enabled and revision != self._disable_revisions.get(extension_id, 0):
                raise ValueError("The extension was disabled while its readiness check was running.")
            return await asyncio.to_thread(self._write_enabled, spec, enabled)

    async def health(self, extension_id: str) -> dict:
        spec = _SPECS[extension_id]
        if self._plugins is not None and (pid := self._managed(extension_id)):
            enabled = self.is_enabled(extension_id)
            state = self._describe(spec, enabled).model_dump(mode="json")
            installed = await asyncio.to_thread(self._plugins.list_installed)
            state.update(installed=any(item["id"] == pid for item in installed), healthy=enabled,
                         detail="Managed in Settings → Plugins")
            return state
        if await asyncio.to_thread(self.is_enabled, extension_id):
            try:
                await self._probe(extension_id)
            except ExtensionUnavailable:
                logger.debug("Extension health check did not complete for %s", extension_id, exc_info=True)
        enabled = await asyncio.to_thread(self.is_enabled, extension_id)
        return self._describe(spec, enabled).model_dump(mode="json")

    async def perform(self, extension_id: str, operation: Callable[[], Any], *, read_only: bool) -> Any:
        _, running = self._jobs.get(extension_id, ("", None))
        if running is not None and not running.done():
            raise ExtensionUnavailable("The extension is busy. Try again shortly.")
        job = self._start_job(extension_id, "operation", operation)
        try:
            return await asyncio.wait_for(asyncio.wrap_future(job), timeout=2 if read_only else None)
        except TimeoutError as exc:
            message = "The extension did not respond in time."
            self._health[extension_id] = (False, message)
            raise ExtensionUnavailable(message) from exc

    async def _probe(self, extension_id: str) -> None:
        purpose, job = self._jobs.get(extension_id, ("", None))
        if job is None or job.done():
            job = self._start_job(extension_id, "health", self._probes[extension_id])
        elif purpose != "health":
            raise ExtensionUnavailable("The extension is busy. Try again shortly.")
        try:
            await asyncio.wait_for(asyncio.wrap_future(job), timeout=2)
        except TimeoutError as exc:
            message = "The extension readiness check timed out."
            self._health[extension_id] = (False, message)
            raise ExtensionUnavailable(message) from exc
        except Exception as exc:
            message = "The extension failed its readiness check."
            self._health[extension_id] = (False, message)
            raise ExtensionUnavailable(message) from exc
        self._health[extension_id] = (True, "")

    def _start_job(self, extension_id: str, purpose: str, operation: Callable[[], Any]) -> Future[Any]:
        job: Future[Any] = Future()
        job.set_running_or_notify_cancel()
        self._jobs[extension_id] = (purpose, job)
        # A stuck adapter cannot occupy the Core pool or delay Gateway shutdown.
        Thread(
            target=self._run_operation,
            args=(job, operation),
            name=f"jaeger-extension-{extension_id}",
            daemon=True,
        ).start()
        return job

    @staticmethod
    def _run_operation(job: Future[Any], operation: Callable[[], Any]) -> None:
        try:
            job.set_result(operation())
        except BaseException as exc:
            if isinstance(exc, Exception):
                job.set_exception(exc)
            else:
                logger.error("Extension worker exited during an operation", exc_info=True)
                job.set_exception(ExtensionUnavailable("The extension worker exited."))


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
            result = await registry.set_enabled(request.match_info["extension_id"], body["enabled"])
        except KeyError:
            return web.json_response({"error": "Unknown extension."}, status=404)
        except ValueError as exc:
            return web.json_response({"error": str(exc)}, status=409)
        except ExtensionUnavailable as exc:
            return web.json_response({"error": str(exc)}, status=503)
        return web.json_response({"extension": result})

    async def extension_health(request: web.Request) -> web.Response:
        if not is_owner_actor(request):
            return web.json_response({"error": "Extension health requires owner access."}, status=403)
        try:
            return web.json_response({"extension": await registry.health(request.match_info["extension_id"])})
        except KeyError:
            return web.json_response({"error": "Unknown extension."}, status=404)

    app.router.add_get("/v1/extensions", list_extensions)
    app.router.add_put("/v1/extensions/{extension_id}", set_extension)
    app.router.add_get("/v1/extensions/{extension_id}/health", extension_health)
