"""Fail-isolated supervisor for optional Jaeger Gateway subsystems (Stage 3).

Extracts optional boot loops out of Gateway's synchronous critical boot path into
dedicated, bounded, toggleable isolation boundaries:
  1. `embodiment`: Droid / Hardware / Vision / Voice / SystemMonitor
  2. `autonomy`: CognitiveLifeLoop / TaskBoardDispatcher / AutoDream
  3. `integrations`: MCP servers / ChannelIngressSupervisor / Minecraft / Avatar

The durable Routines scheduler uses the same isolation boundary and runs with Core.

Guarantees:
  - `start_all_nonblocking()` returns immediately (<5 ms) so core `/health` and
    `/v1/rpc/ws` bind and serve in <1.0 s regardless of optional worker faults.
  - Each enabled subsystem runs inside its own daemon worker thread with a
    private asyncio event loop, so blocking I/O, crashes, or permanent hangs in
    optional workers can never block or destabilize the core aiohttp loop.
  - `stop_all()` enforces a strict timeout per worker so hung workers never
    deadlock Gateway shutdown.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import inspect
import logging
import os
import threading
import time
from typing import Any, Callable, Literal

from .runtime_config_helpers import _env_truthy
from .scheduler_service import scheduler_loop

logger = logging.getLogger(__name__)

OPTIONAL_SUBSYSTEMS = ("embodiment", "autonomy", "integrations")
SubsystemState = Literal["pending", "disabled", "starting", "running", "stopped", "crashed", "hung"]


@dataclass
class SubsystemSpec:
    """Declarative specification for one fail-isolated optional worker."""

    name: str
    start_fn: Callable[[], Any]
    stop_fn: Callable[[], Any] | None = None
    enabled: bool = True
    startup_timeout_s: float = 2.0
    health_fn: Callable[[], tuple[bool, str]] | None = None


@dataclass
class _WorkerRecord:
    spec: SubsystemSpec
    state: SubsystemState = "pending"
    detail: str = "not started"
    error: str = ""
    startup_ms: float = 0.0
    started_at: float = 0.0
    thread: threading.Thread | None = None
    loop: asyncio.AbstractEventLoop | None = None
    ready_event: threading.Event | None = None
    stop_signal: threading.Event | None = None
    timer: threading.Timer | None = None


def _run_hook_in_loop(fn: Callable[[], Any], loop: asyncio.AbstractEventLoop) -> bool:
    """Execute sync or async hook inside a running `loop`; return True if background asyncio tasks stay running."""
    async def _invoke() -> None:
        result = fn()
        if inspect.isawaitable(result) and not isinstance(result, asyncio.Task):
            await result

    loop.run_until_complete(_invoke())
    return bool(asyncio.all_tasks(loop))


class SubsystemSupervisor:
    """Bounded, thread-and-loop isolated supervisor for optional Gateway workers."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._records: dict[str, _WorkerRecord] = {}
        self._started = False

    def register(self, spec: SubsystemSpec) -> None:
        with self._lock:
            self._records[spec.name] = _WorkerRecord(spec=spec)

    def names(self) -> list[str]:
        with self._lock:
            return list(self._records.keys())

    def start_all_nonblocking(self) -> None:
        """Launch all registered optional workers without blocking the caller."""
        with self._lock:
            if self._started:
                return
            self._started = True
            records = list(self._records.values())
        for rec in records:
            self._launch_record(rec)

    def start_subsystem(self, name: str) -> bool:
        with self._lock:
            rec = self._records.get(name)
            if rec is None:
                return False
            if rec.state in ("starting", "running"):
                return True
        self._launch_record(rec)
        return True

    def _launch_record(self, rec: _WorkerRecord) -> None:
        spec = rec.spec
        if not spec.enabled:
            with self._lock:
                rec.state = "disabled"
                rec.detail = "disabled by configuration"
                rec.error = ""
            return

        ready_event = threading.Event()
        stop_signal = threading.Event()
        with self._lock:
            rec.state = "starting"
            rec.detail = "starting (isolated)"
            rec.error = ""
            rec.started_at = time.monotonic()
            rec.ready_event = ready_event
            rec.stop_signal = stop_signal

        def _on_startup_timeout() -> None:
            if ready_event.is_set() or stop_signal.is_set():
                return
            with self._lock:
                if rec.state == "starting":
                    rec.state = "hung"
                    rec.detail = f"startup_timeout (>{spec.startup_timeout_s:.2f}s); isolated from core"
                    rec.error = "startup_timeout"
                    logger.warning("Isolated subsystem %r exceeded startup timeout %.2fs", spec.name, spec.startup_timeout_s)

        timeout_s = max(0.05, float(spec.startup_timeout_s))
        timer = threading.Timer(timeout_s, _on_startup_timeout)
        timer.daemon = True
        with self._lock:
            rec.timer = timer
        timer.start()

        def _worker_main() -> None:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            with self._lock:
                rec.loop = loop
            try:
                has_tasks = _run_hook_in_loop(spec.start_fn, loop)
                elapsed_ms = round((time.monotonic() - rec.started_at) * 1000.0, 2)
                ready_event.set()
                timer.cancel()
                with self._lock:
                    rec.startup_ms = elapsed_ms
                    if not stop_signal.is_set():
                        rec.state = "running"
                        rec.detail = "running (isolated)"
                        rec.error = ""
                if has_tasks and not stop_signal.is_set():
                    loop.run_forever()
            except Exception as exc:  # noqa: BLE001
                elapsed_ms = round((time.monotonic() - rec.started_at) * 1000.0, 2)
                ready_event.set()
                timer.cancel()
                logger.exception("Isolated subsystem %r crashed during startup/run", spec.name)
                with self._lock:
                    rec.startup_ms = elapsed_ms
                    if not stop_signal.is_set():
                        rec.state = "crashed"
                        rec.error = f"{type(exc).__name__}: {exc}"
                        rec.detail = f"crashed: {type(exc).__name__}: {exc}"[:240]
            finally:
                try:
                    pending = asyncio.all_tasks(loop)
                    for task in pending:
                        task.cancel()
                    if pending:
                        loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Cleanup of isolated loop for %r encountered: %s", spec.name, exc, exc_info=True)
                try:
                    loop.close()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("Closing isolated loop for %r encountered: %s", spec.name, exc, exc_info=True)
                with self._lock:
                    if rec.loop is loop:
                        rec.loop = None

        thread = threading.Thread(target=_worker_main, name=f"jaeger-subsys-{spec.name}", daemon=True)
        with self._lock:
            rec.thread = thread
        thread.start()

    def stop_subsystem(self, name: str, *, timeout_s: float = 1.5) -> bool:
        with self._lock:
            rec = self._records.get(name)
            if rec is None:
                return False
            timer = rec.timer
            stop_signal = rec.stop_signal
            loop = rec.loop
            thread = rec.thread
            stop_fn = rec.spec.stop_fn
        if timer is not None:
            timer.cancel()
        if stop_signal is not None:
            stop_signal.set()

        def _invoke_stop() -> None:
            try:
                if stop_fn is not None:
                    if loop is not None and loop.is_running():
                        res = stop_fn()
                        if inspect.isawaitable(res):
                            fut = asyncio.run_coroutine_threadsafe(res, loop)
                            fut.result(timeout=max(0.1, timeout_s))
                    elif loop is None:
                        res = stop_fn()
                        if inspect.isawaitable(res):
                            tmp_loop = asyncio.new_event_loop()
                            try:
                                tmp_loop.run_until_complete(res)
                            finally:
                                tmp_loop.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Isolated subsystem %r stop hook error: %s", name, exc, exc_info=True)
            finally:
                if loop is not None and loop.is_running():
                    try:
                        loop.call_soon_threadsafe(loop.stop)
                    except RuntimeError:
                        logger.debug("Loop already closed while stopping subsystem %r", name)

        stopper = threading.Thread(target=_invoke_stop, name=f"jaeger-subsys-stop-{name}", daemon=True)
        stopper.start()
        stopper.join(timeout=max(0.1, float(timeout_s)))
        if thread is not None and thread.is_alive():
            thread.join(timeout=min(0.5, max(0.05, float(timeout_s))))
        with self._lock:
            rec.state = "stopped"
            rec.detail = "stopped (isolated)"
        return True

    def stop_all(self, *, timeout_s: float = 1.5) -> None:
        with self._lock:
            names = list(self._records.keys())
            self._started = False
        for name in names:
            self.stop_subsystem(name, timeout_s=timeout_s)

    def wait_settled(self, *, timeout_s: float = 2.0) -> None:
        """Wait up to `timeout_s` for all subsystems to leave the `starting` state."""
        deadline = time.monotonic() + max(0.05, float(timeout_s))
        while time.monotonic() < deadline:
            with self._lock:
                still_starting = any(r.state == "starting" for r in self._records.values())
            if not still_starting:
                return
            time.sleep(0.01)

    def snapshot(self) -> list[dict[str, Any]]:
        """Return canonical `SubsystemStatus` records for `runtime.describe` and `/health`."""
        with self._lock:
            items = list(self._records.values())
        out: list[dict[str, Any]] = []
        for rec in items:
            healthy = rec.state == "running"
            detail = rec.detail
            if rec.state == "running" and rec.spec.health_fn is not None:
                try:
                    ok, probe_detail = rec.spec.health_fn()
                    healthy = bool(ok)
                    if probe_detail:
                        detail = str(probe_detail)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Isolated subsystem %r health probe failed: %s", rec.spec.name, exc, exc_info=True)
                    healthy = False
                    detail = f"health_probe_error: {type(exc).__name__}: {exc}"[:240]
            out.append(
                {
                    "name": rec.spec.name,
                    "healthy": healthy,
                    "enabled": rec.spec.enabled,
                    "isolated": True,
                    "detail": detail,
                }
            )
        return out

    def detailed_status(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            items = list(self._records.values())
        return {
            rec.spec.name: {
                "name": rec.spec.name,
                "state": rec.state,
                "healthy": rec.state == "running",
                "isolated": True,
                "enabled": rec.spec.enabled,
                "detail": rec.detail,
                "error": rec.error,
                "startup_ms": rec.startup_ms,
            }
            for rec in items
        }


def build_runtime_subsystem_supervisor(
    rt: Any,
    *,
    portable_core: bool = False,
    startup_timeout_s: float | None = None,
) -> SubsystemSupervisor:
    """Build the Core scheduler and optional runtime worker groups."""
    disable_all = _env_truthy("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", False)
    env_timeout = os.environ.get("JAEGER_SUBSYSTEM_STARTUP_TIMEOUT_S", "").strip()
    timeout = float(startup_timeout_s if startup_timeout_s is not None else (float(env_timeout) if env_timeout else 3.0))

    workbench = _env_truthy("JAEGER_WORKBENCH_ONLY") and not portable_core
    embodiment_enabled = not workbench and (not portable_core) and (not disable_all) and (not _env_truthy("JAEGER_DISABLE_EMBODIMENT", False))
    autonomy_enabled = (not disable_all) and (not _env_truthy("JAEGER_DISABLE_AUTONOMY", False))
    integrations_enabled = not workbench and (not portable_core) and (not disable_all) and (not _env_truthy("JAEGER_DISABLE_INTEGRATIONS", False))

    sup = SubsystemSupervisor()

    def _start_embodiment() -> None:
        if getattr(rt, "sysmon", None) is not None:
            rt.sysmon.start()
        if getattr(rt, "droid", None) is not None:
            if getattr(rt.droid, "reflex", None) is not None:
                rt.droid.reflex.start()
            # Run slow macOS system_profiler peripheral discovery off the 3s readiness path.
            threading.Thread(
                target=rt.droid.refresh_devices,
                name="jaeger-droid-peripherals",
                daemon=True,
            ).start()

    def _stop_embodiment() -> None:
        if getattr(rt, "droid", None) is not None and getattr(rt.droid, "reflex", None) is not None:
            rt.droid.reflex.stop()
        if getattr(rt, "live_vision", None) is not None:
            rt.live_vision.stop(reason="subsystem_stop")
        if getattr(rt, "camera_hub", None) is not None:
            rt.camera_hub.stop(reason="subsystem_stop")
        if getattr(rt, "headless_voice", None) is not None:
            rt.headless_voice.stop(reason="subsystem_stop")
        if getattr(rt, "sysmon", None) is not None:
            rt.sysmon.stop()

    def _start_scheduler() -> None:
        rt._scheduler_stop.clear()
        if rt._scheduler_thread is None or not rt._scheduler_thread.is_alive():
            rt._scheduler_thread = threading.Thread(
                target=lambda: scheduler_loop(rt), name="jaeger-scheduler", daemon=True
            )
            rt._scheduler_thread.start()

    def _stop_scheduler() -> None:
        rt._scheduler_stop.set()

    def _start_autonomy() -> None:
        if getattr(rt, "cognition", None) is not None:
            if workbench:
                rt.cognition.start(only_handler="companion")
            else:
                rt.cognition.start()
        if not workbench and getattr(rt, "board_dispatcher", None) is not None:
            rt.board_dispatcher.start()

    async def _stop_autonomy() -> None:
        if getattr(rt, "cognition", None) is not None and hasattr(rt.cognition, "stop"):
            res = rt.cognition.stop()
            if inspect.isawaitable(res):
                await res
        if not workbench and getattr(rt, "board_dispatcher", None) is not None and hasattr(rt.board_dispatcher, "stop"):
            res = rt.board_dispatcher.stop()
            if inspect.isawaitable(res):
                await res

    def _start_integrations() -> None:
        # Start channel ingress immediately so slow/offline MCP servers never stall boot or channels.
        if getattr(rt, "channel_ingress", None) is not None:
            rt.channel_ingress.start()
        if getattr(rt, "mcp", None) is not None and getattr(rt, "tools", None) is not None:
            def _connect_mcp_bg() -> None:
                try:
                    rt.mcp.register_into_registry(rt.tools)
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Background MCP connect skipped/timed out: %s", exc, exc_info=True)

            threading.Thread(
                target=_connect_mcp_bg,
                name="jaeger-mcp-connect",
                daemon=True,
            ).start()

    async def _stop_integrations() -> None:
        if getattr(rt, "channel_ingress", None) is not None and hasattr(rt.channel_ingress, "stop"):
            res = rt.channel_ingress.stop()
            if inspect.isawaitable(res):
                await res
        if getattr(rt, "mcp", None) is not None and hasattr(rt.mcp, "close"):
            rt.mcp.close()
        if getattr(rt, "minecraft", None) is not None and hasattr(rt.minecraft, "close"):
            rt.minecraft.close()

    sup.register(SubsystemSpec(name="scheduler", start_fn=_start_scheduler, stop_fn=_stop_scheduler))
    sup.register(
        SubsystemSpec(
            name="embodiment",
            start_fn=_start_embodiment,
            stop_fn=_stop_embodiment,
            enabled=embodiment_enabled,
            startup_timeout_s=timeout,
        )
    )
    sup.register(
        SubsystemSpec(
            name="autonomy",
            start_fn=_start_autonomy,
            stop_fn=_stop_autonomy,
            enabled=autonomy_enabled,
            startup_timeout_s=timeout,
        )
    )
    sup.register(
        SubsystemSpec(
            name="integrations",
            start_fn=_start_integrations,
            stop_fn=_stop_integrations,
            enabled=integrations_enabled,
            startup_timeout_s=timeout,
        )
    )
    return sup


__all__ = [
    "OPTIONAL_SUBSYSTEMS",
    "SubsystemSpec",
    "SubsystemState",
    "SubsystemSupervisor",
    "build_runtime_subsystem_supervisor",
]
