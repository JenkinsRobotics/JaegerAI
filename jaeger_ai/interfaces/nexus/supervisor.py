"""Single-app stack supervisor for Jaeger AI.app.

When Jaeger AI runs as a desktop Mac app, it owns the full local stack:
- Built-in log rotation (replaces external logrotate LaunchAgent)
- Core Gateway (:33418) + WebUI (:8790) as a supervised child process
- Optional Tailscale phone-access proxy (:18798) from ~/.jaeger/tailnet-webui/config.json

Closing the window hides Jaeger to the Menu Bar. Quitting Jaeger AI cleanly terminates
every supervised child process so zero orphan daemons remain running on the Mac.
"""
from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
STATE_DIR = Path(os.environ.get('JAEGER_STATE_DIR') or Path.home() / '.jaeger').expanduser()
LOG_DIR = STATE_DIR / 'logs'
TAILNET_DIR = STATE_DIR / 'tailnet-webui'
TAILNET_BIN = TAILNET_DIR / 'nexus-tailnet'
TAILNET_CFG = TAILNET_DIR / 'config.json'
MAX_LOG_BYTES = 10 * 1024 * 1024  # 10 MB


def _venv_python() -> str:
    explicit = os.environ.get('JAEGER_GATEWAY_PYTHON')
    if explicit and Path(explicit).is_file() and '.app/Contents/MacOS/' not in explicit:
        return explicit
    env_venv = os.environ.get('JAEGER_VENV')
    candidates = [
        Path(env_venv) / 'bin/python' if env_venv else None,
        STATE_DIR / 'venv/bin/python',
        Path(sys.executable) if '.app/Contents/MacOS/' not in sys.executable else None,
    ]
    for p in candidates:
        if p and p.is_file():
            return str(p)
    return sys.executable


def _port_open(port: int, host: str = '127.0.0.1', timeout: float = 0.4) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _gateway_healthy(url: str, timeout: float = 2.0) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip('/') + '/health', timeout=timeout) as r:  # noqa: S310 (loopback)
            return r.status == 200
    except OSError:
        return False


def _gateway_host_port(url: str) -> tuple[str, int]:
    from urllib.parse import urlparse
    parsed = urlparse(url)
    host = parsed.hostname or '127.0.0.1'
    port = int(parsed.port or (443 if parsed.scheme == 'https' else 33418))
    return host, port


def rotate_logs(max_bytes: int = MAX_LOG_BYTES) -> list[str]:
    """Rotate oversized Jaeger log files in-process (replaces separate logrotate daemon)."""
    rotated: list[str] = []
    targets = list(LOG_DIR.glob('*.log')) if LOG_DIR.is_dir() else []
    serve_log = TAILNET_DIR / 'serve.log'
    if serve_log.is_file():
        targets.append(serve_log)
    for path in targets:
        try:
            if path.stat().st_size > max_bytes:
                backup = path.with_suffix(path.suffix + '.1')
                backup.unlink(missing_ok=True)
                path.replace(backup)
                rotated.append(path.name)
        except OSError:
            pass
    return rotated


def load_tailnet_config() -> dict[str, str]:
    """Read local Tailscale proxy credentials from ~/.jaeger/tailnet-webui/config.json."""
    if not TAILNET_CFG.is_file():
        return {}
    try:
        raw = json.loads(TAILNET_CFG.read_text(encoding='utf-8'))
        if isinstance(raw, dict):
            name = str(raw.get('dns') or raw.get('NEXUS_TAILNET_NAME') or '').strip()
            login = str(raw.get('login') or raw.get('NEXUS_TAILNET_LOGIN') or '').strip()
            if name and login:
                return {'NEXUS_TAILNET_NAME': name, 'NEXUS_TAILNET_LOGIN': login}
    except (OSError, ValueError):
        pass
    return {}


class StackSupervisor:
    """Supervises Gateway, Droid/Stream Deck Bridge, and optional Tailscale proxy for Jaeger AI.app."""

    def __init__(
        self,
        *,
        gateway_url: str = 'http://127.0.0.1:33418',
        enable_tailnet: bool = True,
        enable_droid_bridge: bool = False,
        droid_bridge_port: int = 8799,
    ) -> None:
        self.gateway_url = gateway_url.rstrip('/')
        self.enable_tailnet = enable_tailnet
        self.enable_droid_bridge = enable_droid_bridge
        self.droid_bridge_port = int(droid_bridge_port)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._gateway_proc: subprocess.Popen[bytes] | None = None
        self._gateway_log_fh: Any = None
        self._droid_proc: subprocess.Popen[bytes] | None = None
        self._droid_log_fh: Any = None
        self._tailnet_proc: subprocess.Popen[bytes] | None = None
        self._tailnet_log_fh: Any = None
        self._adopted_gateway = False
        self._watch_thread: threading.Thread | None = None

    def start(self) -> StackSupervisor:
        rotate_logs()
        self.ensure_gateway()
        if self.enable_droid_bridge:
            self.ensure_droid_bridge()
        if self.enable_tailnet:
            self.start_tailnet()
        self._watch_thread = threading.Thread(target=self._watch_loop, name='jaeger-supervisor', daemon=True)
        self._watch_thread.start()
        return self

    def ensure_droid_bridge(self) -> bool:
        """Start the headless Nexus Droid & Stream Deck bridge (:8799) owned by Jaeger AI.app."""
        with self._lock:
            if self._droid_proc is not None and self._droid_proc.poll() is None:
                return True
            if _port_open(self.droid_bridge_port):
                return True
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            if self._droid_log_fh is not None:
                try:
                    self._droid_log_fh.close()
                except OSError:
                    pass
            self._droid_log_fh = (LOG_DIR / 'droid-bridge.log').open('ab')
            py = _venv_python()
            env = {
                **os.environ,
                'PYTHONDONTWRITEBYTECODE': '1',
                'PYTHONPYCACHEPREFIX': str(Path.home() / '.cache/jaeger/pycache'),
                'PYTHONPATH': str(REPO_ROOT),
            }
            self._droid_proc = subprocess.Popen(
                [
                    py, '-B', '-m', 'jaeger_ai.interfaces.nexus',
                    '--legacy', '--browser', '--no-supervisor',
                    '--port', str(self.droid_bridge_port),
                    '--gateway', self.gateway_url,
                ],
                cwd=str(REPO_ROOT),
                env=env,
                stdout=self._droid_log_fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            return True

    def ensure_gateway(self) -> bool:
        with self._lock:
            if self._gateway_proc is not None and self._gateway_proc.poll() is None:
                return True
            gw_host, gw_port = _gateway_host_port(self.gateway_url)
            if _gateway_healthy(self.gateway_url) or _port_open(gw_port, gw_host):
                # Avoid spawning a duplicate Gateway that crash-loops with EADDRINUSE (:33418)
                self._gateway_proc = None
                self._adopted_gateway = True
                return True
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            if self._gateway_log_fh is not None:
                try:
                    self._gateway_log_fh.close()
                except OSError:
                    pass
            log_path = LOG_DIR / 'gateway.log'
            self._gateway_log_fh = log_path.open('ab')
            base_env = {
                k: v for k, v in os.environ.items()
                if k not in ('PYTHONHOME', '__PYVENV_LAUNCHER__')
            }
            env = {
                **base_env,
                'PYTHONDONTWRITEBYTECODE': '1',
                'PYTHONPATH': os.pathsep.join([str(REPO_ROOT), *[str(p) for p in sorted((REPO_ROOT / 'packages').glob('*/src'))]]),
                'PYTHONUNBUFFERED': '1',
                'JAEGER_INSTALL_ROOT': str(REPO_ROOT),
                'JAEGER_STATE_DIR': str(STATE_DIR),
                'JAEGER_STATE_HOME': str(STATE_DIR),
                'JAEGER_RUNTIME_MODE': os.environ.get('JAEGER_RUNTIME_MODE', 'owner'),
                'JAEGER_GATEWAY_HOST': '127.0.0.1',
                'JAEGER_GATEWAY_PORT': str(gw_port),
                'JAEGER_WEBUI_HOST': '127.0.0.1',
                'JAEGER_WEBUI_URL': 'http://127.0.0.1:8790',
                'HF_HUB_OFFLINE': '1',
                'TRANSFORMERS_OFFLINE': '1',
            }
            self._gateway_proc = subprocess.Popen(
                [_venv_python(), '-u', '-B', '-m', 'jaeger_ai.core.gateway.server'],
                cwd=str(REPO_ROOT),
                env=env,
                stdout=self._gateway_log_fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            self._adopted_gateway = False
            return True

    def start_tailnet(self) -> bool:
        with self._lock:
            self.enable_tailnet = True
            if self._tailnet_proc is not None and self._tailnet_proc.poll() is None:
                return True
            if not TAILNET_BIN.is_file():
                return False
            cfg = load_tailnet_config()
            if not cfg:
                return False
            if _port_open(18798):
                return True
            TAILNET_DIR.mkdir(parents=True, exist_ok=True)
            if self._tailnet_log_fh is not None:
                try:
                    self._tailnet_log_fh.close()
                except OSError:
                    pass
            self._tailnet_log_fh = (TAILNET_DIR / 'serve.log').open('ab')
            env = {**os.environ, **cfg}
            self._tailnet_proc = subprocess.Popen(
                [str(TAILNET_BIN)],
                cwd=str(TAILNET_DIR),
                env=env,
                stdout=self._tailnet_log_fh,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            return True

    def stop_tailnet(self) -> bool:
        with self._lock:
            self.enable_tailnet = False
            self._terminate_proc(self._tailnet_proc, timeout=2.5)
            self._tailnet_proc = None
            if self._tailnet_log_fh is not None:
                try:
                    self._tailnet_log_fh.close()
                except OSError:
                    pass
                self._tailnet_log_fh = None
            return True

    def restart_gateway(self) -> bool:
        with self._lock:
            if self._gateway_proc is not None:
                self._terminate_proc(self._gateway_proc, timeout=5.0)
                self._gateway_proc = None
        return self.ensure_gateway()

    def status(self) -> dict[str, Any]:
        with self._lock:
            tailnet_cfg = load_tailnet_config()
            tailnet_running = (
                (self._tailnet_proc is not None and self._tailnet_proc.poll() is None)
                or _port_open(18798)
            )
            gw_supervised = self._gateway_proc is not None and self._gateway_proc.poll() is None
            droid_supervised = self._droid_proc is not None and self._droid_proc.poll() is None
            return {
                'gateway_supervised': gw_supervised,
                'gateway_pid': self._gateway_proc.pid if gw_supervised and self._gateway_proc else None,
                'droid_bridge_supervised': droid_supervised,
                'droid_bridge_pid': self._droid_proc.pid if droid_supervised and self._droid_proc else None,
                'droid_bridge_port': self.droid_bridge_port,
                'tailnet_configured': bool(TAILNET_BIN.is_file() and tailnet_cfg),
                'tailnet_enabled': bool(self.enable_tailnet),
                'tailnet_running': tailnet_running,
                'tailnet_url': f"https://{tailnet_cfg['NEXUS_TAILNET_NAME']}" if tailnet_cfg else '',
            }

    def _watch_loop(self) -> None:
        while not self._stop.wait(4.0):
            if self._stop.is_set():
                break
            try:
                with self._lock:
                    gw_dead = self._gateway_proc is not None and self._gateway_proc.poll() is not None
                    dr_dead = (
                        self.enable_droid_bridge
                        and self._droid_proc is not None
                        and self._droid_proc.poll() is not None
                    )
                    tn_dead = (
                        self.enable_tailnet
                        and self._tailnet_proc is not None
                        and self._tailnet_proc.poll() is not None
                    )
                if gw_dead and not self._stop.is_set():
                    self.ensure_gateway()
                if dr_dead and not self._stop.is_set():
                    self.ensure_droid_bridge()
                if tn_dead and not self._stop.is_set():
                    self.start_tailnet()
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def _terminate_proc(proc: subprocess.Popen[bytes] | None, *, timeout: float = 4.0) -> None:
        if proc is None or proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            try:
                proc.terminate()
            except OSError:
                return
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                return
            time.sleep(0.1)
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass

    def stop_all(self, *, stop_adopted_gateway: bool = True) -> None:
        """Cleanly shut down every supervised child when quitting Jaeger AI.app."""
        self._stop.set()
        # First put Droid cleanly to sleep (Headlights OFF, mic stopped, gimbal parked -85°)
        if self.enable_droid_bridge and _port_open(self.droid_bridge_port):
            try:
                req = urllib.request.Request(
                    f'http://127.0.0.1:{self.droid_bridge_port}/deck/action',
                    data=json.dumps({'action': 'droid.sleep_mode'}).encode('utf-8'),
                    headers={'Content-Type': 'application/json', 'X-Jaeger': '1'},
                    method='POST',
                )
                urllib.request.urlopen(req, timeout=4.0).close()  # noqa: S310 (loopback)
            except OSError:
                pass
        with self._lock:
            gw_proc = self._gateway_proc
            self._gateway_proc = None
            dr_proc = self._droid_proc
            self._droid_proc = None
            tn_proc = self._tailnet_proc
            self._tailnet_proc = None
            adopted = self._adopted_gateway
            self._adopted_gateway = False
        self._terminate_proc(dr_proc, timeout=3.5)
        self._terminate_proc(tn_proc, timeout=2.5)
        self._terminate_proc(gw_proc, timeout=5.0)
        if adopted and stop_adopted_gateway and _gateway_healthy(self.gateway_url):
            # If an external launchd-managed Gateway was adopted, shut it down cleanly on full Quit.
            try:
                subprocess.run(
                    [str(REPO_ROOT / 'jaeger'), 'stack', 'down'],
                    cwd=str(REPO_ROOT),
                    capture_output=True,
                    timeout=12,
                    check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass
        for fh in (self._gateway_log_fh, self._droid_log_fh, self._tailnet_log_fh):
            if fh is not None:
                try:
                    fh.close()
                except OSError:
                    pass
        self._gateway_log_fh = None
        self._droid_log_fh = None
        self._tailnet_log_fh = None
