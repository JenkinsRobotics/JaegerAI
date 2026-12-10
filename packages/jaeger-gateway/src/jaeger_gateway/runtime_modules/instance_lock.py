"""Single-instance OS file lock for Jaeger Gateway.

Acquired BEFORE instantiating ``ModularGatewayRuntime`` so a duplicate Gateway
process (e.g., ``launchd`` vs ``Jaeger AI.app``) can NEVER touch SQLite, run
``recover_interrupted_runs()``, revoke active worker leases, or spawn duplicate
MCP child servers.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import time
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]


class GatewayAlreadyRunningError(RuntimeError):
    """Raised when another Gateway process already holds the state/port lock."""


def resolve_effective_state_dir(state_dir: Path | None, *, portable_core: bool = False) -> Path:
    """Resolve the canonical state root matching ``runtime_bootstrap._init_core_stores``."""
    if state_dir is not None:
        return Path(state_dir).expanduser().resolve()
    env_state = os.environ.get("JAEGER_STATE_DIR", "").strip()
    if env_state:
        return Path(env_state).expanduser().resolve()
    default_state = Path.home() / ".jaeger"
    if portable_core:
        default_state /= "core"
    return default_state.expanduser().resolve()


class GatewayInstanceLock:
    """Non-blocking POSIX ``flock`` guard scoped to ``(state_dir, port)``."""

    def __init__(self, state_dir: Path, *, port: int) -> None:
        self._state_dir = Path(state_dir).expanduser().resolve()
        self._port = int(port)
        self._lock_path = self._state_dir / "run" / f"gateway-{self._port}.lock"
        self._fd: int | None = None

    @property
    def lock_path(self) -> Path:
        return self._lock_path

    def _read_holder_summary(self) -> str:
        try:
            raw = self._lock_path.read_text(encoding="utf-8").strip()
            if not raw:
                return ""
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("pid"):
                return f" (pid={data['pid']})"
        except (OSError, ValueError):
            pass
        return ""

    def acquire(self, *, wait_s: float = 0.0) -> None:
        """Acquire exclusive OS lock or raise ``GatewayAlreadyRunningError``."""
        if self._fd is not None:
            return
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0)
        fd = os.open(str(self._lock_path), flags, 0o600)
        deadline = time.monotonic() + max(0.0, float(wait_s))
        try:
            while True:
                if fcntl is None:
                    break
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        holder = self._read_holder_summary()
                        raise GatewayAlreadyRunningError(
                            f"Jaeger Gateway already running for state_dir={self._state_dir} "
                            f"port={self._port}{holder}; refusing duplicate boot before touching SQLite."
                        ) from None
                    time.sleep(0.05)
            payload = json.dumps(
                {"pid": os.getpid(), "port": self._port, "started_at": round(time.time(), 3)},
                ensure_ascii=False,
            )
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, (payload + "\n").encode("utf-8"))
            self._fd = fd
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise

    def release(self) -> None:
        fd = self._fd
        self._fd = None
        if fd is None:
            return
        try:
            if fcntl is not None:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            try:
                os.close(fd)
            except OSError:
                pass

    def __enter__(self) -> GatewayInstanceLock:
        self.acquire()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.release()


__all__ = [
    "GatewayAlreadyRunningError",
    "GatewayInstanceLock",
    "resolve_effective_state_dir",
]
