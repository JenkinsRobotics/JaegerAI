"""Runtime config, git/version probing, device registry refresh, and shutdown cleanup helpers."""

from __future__ import annotations

import asyncio
from importlib.metadata import PackageNotFoundError, distribution, version
from importlib.util import find_spec
import inspect
import logging
import os
import re
import subprocess
import sys
import threading
import tomllib
from pathlib import Path
from typing import Any, Callable

from jaeger_models import clear_llamacpp_scorer_cache

logger = logging.getLogger(__name__)

_COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_BUILD_COMMIT_ASSIGN_RE = re.compile(r"""BUILD_COMMIT\s*=\s*["']([0-9a-fA-F]{7,40})["']""")


def _valid_git_commit(raw: str | None) -> str | None:
    text = str(raw or "").strip()
    if _COMMIT_SHA_RE.fullmatch(text):
        return text.lower()
    return None


def _read_build_commit_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.debug("Could not read build commit file %s: %s", path, exc)
        return None
    match = _BUILD_COMMIT_ASSIGN_RE.search(text)
    return _valid_git_commit(match.group(1)) if match else None


def _env_truthy(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes")


def legacy_addon_available(runtime: Any, module: str) -> bool:
    return (
        not runtime.portable_core
        and not _env_truthy("JAEGER_WORKBENCH_ONLY")
        and not _env_truthy("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", False)
        and find_spec(module) is not None
    )


def runtime_source_root() -> Path | None:
    """Find the checkout containing the loaded Gateway, including Git worktrees."""
    for directory in Path(__file__).resolve().parents:
        if (directory / "jaeger.toml").is_file() and (directory / "packages" / "jaeger-gateway").is_dir():
            return directory
    return None


def installed_app_version() -> str | None:
    try:
        return version("jaeger-ai")
    except PackageNotFoundError:
        env_ver = str(os.environ.get("JAEGER_APP_VERSION") or "").strip()
        return env_ver or None


def installed_git_commit() -> str | None:
    """Return the build commit from installed jaeger-ai wheel metadata or env."""
    env_sha = _valid_git_commit(os.environ.get("JAEGER_GIT_COMMIT"))
    if env_sha:
        return env_sha
    try:
        dist = distribution("jaeger-ai")
    except PackageNotFoundError as exc:
        logger.debug("jaeger-ai distribution metadata unavailable: %s", exc)
        return None
    try:
        located = Path(str(dist.locate_file("jaeger_ai/_build_info.py")))
    except (OSError, TypeError, ValueError) as exc:
        logger.debug("Could not locate jaeger_ai/_build_info.py in wheel metadata: %s", exc)
        return None
    return _read_build_commit_file(located)


def probe_git_commit(workspace: Path) -> str | None:
    """Return current HEAD commit SHA of workspace, or embedded archive build commit."""
    if (workspace / ".git").exists():
        try:
            proc = subprocess.run(
                ["git", "-C", str(workspace), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if proc.returncode == 0:
                sha = _valid_git_commit(proc.stdout)
                if sha:
                    return sha
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
    return _read_build_commit_file(workspace / "jaeger_ai" / "_build_info.py")


def probe_app_version(workspace: Path) -> str | None:
    """Return the booted JaegerAI release version from jaeger.toml, git tags, or metadata."""
    manifest = workspace / "jaeger.toml"
    if manifest.is_file():
        try:
            data = tomllib.loads(manifest.read_text(encoding="utf-8"))
            ver = str((data.get("app") or {}).get("version") or "").strip()
            if ver:
                return ver
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
    if (workspace / ".git").exists():
        try:
            proc = subprocess.run(
                ["git", "-C", str(workspace), "describe", "--tags", "--always"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if proc.returncode == 0:
                tag = proc.stdout.strip().lstrip("v")
                if tag:
                    return tag
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)
    return installed_app_version()


def refresh_device_registry(rt: Any) -> dict[str, Any]:
    raw = rt.droid.refresh_devices() if hasattr(rt.droid, "refresh_devices") else {}
    enumerated = {
        "cameras": raw.get("cameras") or [],
        "audio_inputs": raw.get("microphones") or [],
        "audio_outputs": raw.get("speakers") or [],
    }
    rt.device_registry.reconcile_host_probe(enumerated)
    return rt.device_registry.snapshot()


def _run_bounded_close(label: str, fn: Callable[[], Any], *, timeout_s: float = 3.0) -> None:
    """Invoke a sync or async shutdown hook with a hard timeout so SIGTERM never hangs."""
    def _runner() -> None:
        try:
            res = fn()
            if inspect.isawaitable(res):
                try:
                    asyncio.run(res)
                except RuntimeError:
                    loop = asyncio.new_event_loop()
                    try:
                        loop.run_until_complete(res)
                    finally:
                        loop.close()
        except Exception as exc:  # noqa: BLE001
            logger.debug("Handled exception", exc_info=True)
            print(f"[jaeger-gateway] shutdown hook '{label}' ignored error: {exc}", file=sys.stderr, flush=True)

    t = threading.Thread(target=_runner, name=f"jaeger-close-{label}", daemon=True)
    t.start()
    t.join(timeout=max(0.1, float(timeout_s)))


def close_runtime(rt: Any, *, hook_timeout_s: float = 3.0) -> None:
    if getattr(rt, "subsystem_supervisor", None) is not None:
        _run_bounded_close(
            "subsystem_supervisor",
            lambda: rt.subsystem_supervisor.stop_all(timeout_s=min(2.0, hook_timeout_s)),
            timeout_s=hook_timeout_s,
        )
    rt._scheduler_stop.set()
    if getattr(rt, "_scheduler_thread", None) is not None:
        rt._scheduler_thread.join(timeout=min(3.0, hook_timeout_s))
    if getattr(rt, "cognition", None) is not None and hasattr(rt.cognition, "stop"):
        _run_bounded_close("cognition", rt.cognition.stop, timeout_s=hook_timeout_s)
    if getattr(rt, "reactive_wake", None) is not None and hasattr(rt.reactive_wake, "close"):
        _run_bounded_close("reactive_wake", rt.reactive_wake.close, timeout_s=hook_timeout_s)
    if getattr(rt, "board_dispatcher", None) is not None and hasattr(rt.board_dispatcher, "stop"):
        _run_bounded_close("board_dispatcher", rt.board_dispatcher.stop, timeout_s=hook_timeout_s)
    if getattr(rt, "pty", None) is not None:
        _run_bounded_close("pty", rt.pty.close_all, timeout_s=hook_timeout_s)
    for manager in getattr(rt, "_session_pty_managers", {}).values():
        _run_bounded_close("session_pty", manager.close_all, timeout_s=hook_timeout_s)
    if getattr(rt, "mcp_oauth", None) is not None:
        _run_bounded_close("mcp_oauth", rt.mcp_oauth.close, timeout_s=hook_timeout_s)
    if getattr(rt, "youtube_browser_manager", None) is not None:
        _run_bounded_close("youtube_browser_manager", rt.youtube_browser_manager.close, timeout_s=hook_timeout_s)
    if getattr(rt, "browser_manager", None) is not None:
        _run_bounded_close("browser_manager", rt.browser_manager.close, timeout_s=hook_timeout_s)
    if getattr(rt, "sysmon", None) is not None:
        _run_bounded_close("sysmon", rt.sysmon.stop, timeout_s=hook_timeout_s)
    if getattr(rt, "droid", None) is not None and getattr(rt.droid, "reflex", None) is not None:
        _run_bounded_close("droid_reflex", rt.droid.reflex.stop, timeout_s=hook_timeout_s)
    if getattr(rt, "live_vision", None) is not None:
        _run_bounded_close("live_vision", lambda: rt.live_vision.stop(reason="gateway_shutdown"), timeout_s=hook_timeout_s)
        if getattr(rt, "droid", None) is not None:
            _run_bounded_close("droid_camera", rt.droid.close_camera, timeout_s=hook_timeout_s)
    if getattr(rt, "camera_hub", None) is not None:
        _run_bounded_close("camera_hub", lambda: rt.camera_hub.stop(reason="gateway_shutdown"), timeout_s=hook_timeout_s)
    if getattr(rt, "headless_voice", None) is not None:
        _run_bounded_close("headless_voice", lambda: rt.headless_voice.stop(reason="gateway_shutdown"), timeout_s=hook_timeout_s)
    if getattr(rt, "safety_supervisor", None) is not None:
        _run_bounded_close("safety_supervisor", rt.safety_supervisor.stop_watchdog, timeout_s=hook_timeout_s)
    if getattr(rt, "ros2_bridge", None) is not None:
        _run_bounded_close("ros2_bridge", rt.ros2_bridge.stop, timeout_s=hook_timeout_s)
    if getattr(rt, "spatial_world", None) is not None:
        _run_bounded_close("spatial_world", rt.spatial_world.close, timeout_s=hook_timeout_s)
    plugins = getattr(rt, "plugin_runtime", None)
    if hasattr(plugins, "close_workflows"):
        _run_bounded_close("workflows", plugins.close_workflows, timeout_s=hook_timeout_s)
    elif getattr(rt, "minecraft", None) is not None:
        _run_bounded_close("minecraft", rt.minecraft.close, timeout_s=hook_timeout_s)
    if getattr(rt, "subagents", None) is not None:
        _run_bounded_close("subagents", rt.subagents.close, timeout_s=hook_timeout_s)
    if getattr(rt, "mcp", None) is not None:
        _run_bounded_close("mcp", rt.mcp.close, timeout_s=hook_timeout_s)
    if getattr(rt, "coordinator", None) is not None:
        _run_bounded_close("coordinator", rt.coordinator.close, timeout_s=hook_timeout_s)
    try:
        clear_llamacpp_scorer_cache()
    except Exception:  # noqa: BLE001
        logger.debug("Gateway could not clear the local scorer cache during shutdown", exc_info=True)
