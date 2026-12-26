"""Single-instance OS file lock for Jaeger Gateway (one owner per state directory).

Acquired BEFORE instantiating ``ModularGatewayRuntime`` so a duplicate Gateway
process — even on a different HTTP port — can NEVER touch the same SQLite DB,
run ``recover_interrupted_runs()``, revoke active worker leases, or spawn
duplicate MCP child servers.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import time
from typing import Any

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)


class GatewayAlreadyRunningError(RuntimeError):
    """Raised when another Gateway process already owns the state directory lock."""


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
    """Non-blocking POSIX ``flock`` guard enforcing ONE Gateway owner per ``state_dir``."""

    def __init__(self, state_dir: Path, *, port: int) -> None:
        self._state_dir = Path(state_dir).expanduser().resolve()
        self._port = int(port)
        # Keyed strictly by state_dir (not port) so two Gateways on different ports
        # cannot open the same gateway.sqlite3 database simultaneously.
        self._lock_path = self._state_dir / "run" / "gateway.lock"
        self._pid_path = self._state_dir / "run" / "gateway.pid"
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
            if isinstance(data, dict):
                parts: list[str] = []
                if data.get("pid"):
                    parts.append(f"pid={data['pid']}")
                if data.get("port"):
                    parts.append(f"port={data['port']}")
                if parts:
                    return f" ({', '.join(parts)})"
        except (OSError, ValueError) as exc:
            logger.debug("Could not read Gateway lock metadata at %s: %s", self._lock_path, exc)
        return ""

    def acquire(self, *, wait_s: float = 0.0) -> None:
        """Acquire exclusive OS lock for ``state_dir`` or raise ``GatewayAlreadyRunningError``."""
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
                            f"Jaeger Gateway already owns state_dir={self._state_dir}{holder} "
                            f"(requested port={self._port}); refusing duplicate boot before touching SQLite."
                        ) from None
                    time.sleep(0.05)
            payload = json.dumps(
                {
                    "pid": os.getpid(),
                    "port": self._port,
                    "state_dir": str(self._state_dir),
                    "started_at": round(time.time(), 3),
                },
                ensure_ascii=False,
            )
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, (payload + "\n").encode("utf-8"))
            try:
                self._pid_path.write_text(f"{os.getpid()}\n", encoding="utf-8")
            except OSError as exc:
                logger.debug("Could not sync Gateway pidfile at %s: %s", self._pid_path, exc)
            self._fd = fd
        except Exception:
            try:
                os.close(fd)
            except OSError as exc:
                logger.debug("Failed to close lock fd after error: %s", exc)
            raise

    def release(self) -> None:
        fd = self._fd
        self._fd = None
        if fd is None:
            return
        try:
            try:
                if self._pid_path.is_file() and self._pid_path.read_text(encoding="utf-8").strip() == str(os.getpid()):
                    self._pid_path.unlink(missing_ok=True)
            except OSError as exc:
                logger.debug("Failed to unlink Gateway pidfile %s: %s", self._pid_path, exc)
            if fcntl is not None:
                try:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError as exc:
                    logger.debug("Failed to unlock Gateway lock fd: %s", exc)
        finally:
            try:
                os.close(fd)
            except OSError as exc:
                logger.debug("Failed to close Gateway lock fd: %s", exc)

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
