"""Low-level launchd, PID, HTTP, plist, and process probing helpers for jaeger_ai.stack."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
import http.client
import logging

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class ServiceDef:
    """Definition of a known JaegerAI host service."""

    id: str
    name: str
    label: str
    default_port: int | None = None
    health_path: str | None = None
    accept_http_4xx: bool = False
    core: bool = False


STACK_SERVICES: tuple[ServiceDef, ...] = (
    ServiceDef(
        id="gateway",
        name="Gateway",
        label="com.jenkinsrobotics.jaeger-gateway",
        default_port=33418,
        health_path="/health",
        core=True,
    ),
    ServiceDef(
        id="mcp",
        name="MCP HTTP",
        label="com.jenkinsrobotics.jaeger-mcp-http",
        default_port=8792,
        health_path="/health",
        accept_http_4xx=True,
        core=False,
    ),
    ServiceDef(
        id="voice",
        name="Voice",
        label="com.jenkinsrobotics.jaeger-voice",
        default_port=8794,
        health_path="/health",
        core=False,
    ),
    ServiceDef(
        id="bridge",
        name="Bridge",
        label="com.jenkinsrobotics.jaeger-bridge",
        default_port=None,
        health_path=None,
        core=False,
    ),
    ServiceDef(
        id="channels",
        name="Channels",
        label="com.jenkinsrobotics.jaeger-channels",
        default_port=None,
        health_path=None,
        core=False,
    ),
    ServiceDef(
        id="droid",
        name="Droid",
        label="com.jenkinsrobotics.jaeger-droid",
        default_port=None,
        health_path=None,
        core=False,
    ),
)

SERVICE_BY_ID: dict[str, ServiceDef] = {svc.id: svc for svc in STACK_SERVICES}
SERVICE_BY_LABEL: dict[str, ServiceDef] = {svc.label: svc for svc in STACK_SERVICES}
CORE_SERVICES: tuple[ServiceDef, ...] = tuple(svc for svc in STACK_SERVICES if svc.core)

# In the modular architecture, WebUI (:8790) and agent runtime live inside Gateway.
SERVICE_ALIASES: dict[str, str] = {
    "webui": "gateway",
    "agent": "gateway",
}



def _gateway_host() -> str:
    return (os.environ.get("JAEGER_GATEWAY_HOST") or "127.0.0.1").strip()


def _gateway_port() -> int:
    raw = os.environ.get("JAEGER_GATEWAY_PORT") or "33418"
    try:
        return int(raw)
    except ValueError:
        return 33418


def _webui_port() -> int:
    raw = os.environ.get("JAEGER_WEBUI_PORT") or "8790"
    try:
        return int(raw)
    except ValueError:
        return 8790


def _service_port(service: ServiceDef) -> int | None:
    if service.id == "gateway":
        return _gateway_port()
    return service.default_port


def _state_dir() -> Path:
    raw = os.environ.get("JAEGER_STATE_DIR") or os.environ.get("JAEGER_STATE_HOME")
    if raw:
        return Path(raw).expanduser()
    return Path.home() / ".jaeger"


def _launchd_dir() -> Path:
    return _state_dir() / "launchd"


def _launch_agents_dir() -> Path:
    return Path.home() / "Library" / "LaunchAgents"


def _gateway_pidfile() -> Path:
    return _state_dir() / "run" / "gateway.pid"


def _gateway_lockfile() -> Path:
    return _state_dir() / "run" / "gateway.lock"


def _user_domain() -> str:
    return f"gui/{os.getuid()}"


def _current_git_commit() -> str | None:
    if (REPO_ROOT / ".git").exists():
        try:
            proc = subprocess.run(
                ["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if proc.returncode == 0:
                sha = proc.stdout.strip()
                if sha:
                    return sha
        except OSError as exc:
            logger.debug("_current_git_commit: %s: %s", type(exc).__name__, exc)
            return None
    from ._build_info import build_commit

    return build_commit()


def _launchctl(args: list[str], *, timeout: float = 15.0) -> subprocess.CompletedProcess[str]:
    exe = "/bin/launchctl"
    if not Path(exe).exists():
        return subprocess.CompletedProcess(args=[exe, *args], returncode=127, stdout="", stderr="launchctl unavailable")
    try:
        return subprocess.run(
            [exe, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        logger.warning("_launchctl: %s: %s", type(exc).__name__, exc)
        return subprocess.CompletedProcess(args=[exe, *args], returncode=1, stdout="", stderr=str(exc))


def _find_plist(service: ServiceDef) -> Path | None:
    candidates = (
        _launchd_dir() / f"{service.label}.plist",
        _launch_agents_dir() / f"{service.label}.plist",
    )
    for path in candidates:
        try:
            if path.is_file():
                return path
        except OSError as exc:
            logger.debug("_find_plist: %s: %s", type(exc).__name__, exc)
            continue
    return None


def _probe_http(
    url: str,
    *,
    timeout: float = 1.5,
    accept_4xx: bool = False,
) -> tuple[bool, dict[str, Any] | None]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(resp.status)
            body = resp.read().decode("utf-8", "replace")
            payload: dict[str, Any] | None = None
            try:
                parsed = json.loads(body)
                if isinstance(parsed, dict):
                    payload = parsed
            except ValueError:
                payload = None
            ok = 200 <= status < (500 if accept_4xx else 300)
            if ok and not accept_4xx and payload is not None and payload.get("ok") is False:
                ok = False
            return ok, payload
    except urllib.error.HTTPError as exc:
        if accept_4xx and 200 <= int(exc.code) < 500:
            return True, None
        return False, None
    except (OSError, http.client.HTTPException, ValueError, AttributeError, TypeError) as exc:
        logger.debug("_probe_http: %s: %s", type(exc).__name__, exc)
        return False, None


def _parse_launchctl_print(output: str) -> dict[str, Any]:
    pid: int | None = None
    raw_state: str | None = None
    git_commit: str | None = None
    plist_path: str | None = None

    m_pid = re.search(r"\bpid\s*=\s*(\d+)", output)
    if m_pid:
        pid = int(m_pid.group(1))

    m_state = re.search(r"\bstate\s*=\s*([A-Za-z0-9_-]+)", output)
    if m_state:
        raw_state = m_state.group(1)

    m_commit = re.search(r"JAEGER_GIT_COMMIT\s*=>\s*([a-fA-F0-9]+)", output)
    if m_commit:
        git_commit = m_commit.group(1)

    m_path = re.search(r"^\s*path\s*=\s*(.+)$", output, flags=re.MULTILINE)
    if m_path:
        plist_path = m_path.group(1).strip()

    return {
        "pid": pid,
        "raw_state": raw_state,
        "git_commit": git_commit,
        "plist_path": plist_path,
    }


def _pid_alive(pid: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError as exc:
        logger.debug("_pid_alive: %s: %s", type(exc).__name__, exc)
        return False


def _signal_pid(pid: int, sig: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, sig)
        return True
    except OSError as exc:
        logger.debug("_signal_pid: %s: %s", type(exc).__name__, exc)
        return False


def _read_pidfile(path: Path) -> int | None:
    try:
        raw = path.read_text(encoding="utf-8").strip()
        pid = int(raw)
        return pid if pid > 1 else None
    except (OSError, ValueError) as exc:
        logger.debug("_read_pidfile: %s: %s", type(exc).__name__, exc)
        return None


def _read_lockfile_pid(path: Path) -> int | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8").strip())
        if isinstance(data, dict) and isinstance(data.get("pid"), int) and data["pid"] > 1:
            return int(data["pid"])
    except (OSError, ValueError) as exc:
        logger.debug("_read_lockfile_pid: %s: %s", type(exc).__name__, exc)
    return None


def _pid_matches_jaeger(pid: int) -> bool:
    """Verify a live OS PID belongs to Jaeger before signaling a potentially recycled pidfile entry."""
    if pid <= 1:
        return False
    try:
        proc = subprocess.run(
            ["ps", "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        cmd = (proc.stdout or "").strip()
        if proc.returncode == 0 and cmd:
            return "jaeger" in cmd.lower()
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        logger.debug("_pid_matches_jaeger: %s: %s", type(exc).__name__, exc)
    return True


# Injection seam: callers (including tests) may install a provider that supplies the
# orphaned-portal PID list instead of scanning the live process table. ``None`` scans.
_orphan_portal_pid_provider: Callable[[], list[int]] | None = None


def set_orphan_portal_pid_provider(provider: Callable[[], list[int]] | None) -> None:
    """Install (or clear, with ``None``) the orphaned-portal PID provider."""
    global _orphan_portal_pid_provider
    _orphan_portal_pid_provider = provider


def _find_orphaned_standard_portal_pids() -> list[int]:
    """Locate legacy detached `jaeger_gateway.standard_portal` processes owned by the current user."""
    provider = _orphan_portal_pid_provider
    if provider is not None:
        return [int(pid) for pid in provider()]
    out: list[int] = []
    try:
        proc = subprocess.run(
            ["ps", "-u", str(os.getuid()), "-o", "pid=,command="],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if proc.returncode != 0:
            return []
        me = os.getpid()
        for line in (proc.stdout or "").splitlines():
            parts = line.strip().split(None, 1)
            if len(parts) != 2:
                continue
            try:
                pid = int(parts[0])
            except ValueError as exc:
                logger.debug("_find_orphaned_standard_portal_pids: %s: %s", type(exc).__name__, exc)
                continue
            if pid > 1 and pid != me and "jaeger_gateway.standard_portal" in parts[1]:
                out.append(pid)
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError) as exc:
        logger.debug("_find_orphaned_standard_portal_pids: %s: %s", type(exc).__name__, exc)
        return []
    return out


def _spawn_detached_gateway() -> int:
    """Fallback launcher when no launchd plist exists for Gateway."""
    state = _state_dir()
    logs_dir = state / "logs"
    run_dir = state / "run"
    logs_dir.mkdir(parents=True, exist_ok=True)
    run_dir.mkdir(parents=True, exist_ok=True)

    log_path = logs_dir / "gateway.log"
    launcher = REPO_ROOT / "jaeger"
    if launcher.is_file() and os.access(launcher, os.X_OK):
        cmd = [str(launcher), "start"]
    else:
        cmd = [sys.executable, "-B", "-m", "jaeger_ai", "start"]

    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.setdefault("PYTHONPYCACHEPREFIX", str(Path.home() / ".cache" / "jaeger" / "pycache"))
    default_user_ws = Path.home() / "Jaeger Workspace"
    default_user_ws.mkdir(parents=True, exist_ok=True)
    env.setdefault("JAEGER_WORKSPACE", str(default_user_ws))

    with log_path.open("ab") as log_handle:
        proc = subprocess.Popen(
            cmd,
            cwd=str(REPO_ROOT),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_handle,
            stderr=log_handle,
            start_new_session=True,
        )
    try:
        _gateway_pidfile().write_text(f"{proc.pid}\n", encoding="utf-8")
    except OSError as exc:
        logger.warning("_spawn_detached_gateway: %s: %s", type(exc).__name__, exc)
    return int(proc.pid)


