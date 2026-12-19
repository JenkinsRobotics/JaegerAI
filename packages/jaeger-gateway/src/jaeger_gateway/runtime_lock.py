"""P1-2 / M4: non-blocking inode runtime lock for a gateway state directory.

Two gateway processes cannot own the same canonical state directory: the lock is
an advisory fcntl.flock on a lockfile inside the resolved state dir, so
symlinked or relative paths to the same directory contend on the same inode.
The kernel releases the flock when a holder dies, so a crashed owner's leftover
lockfile never blocks a new owner (stale-owner recovery). The lockfile is never
unlinked; verify_ownership() detects external unlink/replacement by comparing
the recorded (st_dev, st_ino) with the current path. Stdlib only.
"""

from __future__ import annotations

import contextlib
import errno
import json

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows lacks fcntl
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX lacks msvcrt
    msvcrt = None  # type: ignore[assignment]
import os
import socket
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from types import TracebackType

DEFAULT_LOCK_NAME = "gateway.runtime.lock"

_LOCK_CONTENTION_ERRNOS = frozenset(
    e
    for e in (
        getattr(errno, "EAGAIN", None),
        getattr(errno, "EACCES", None),
        getattr(errno, "EWOULDBLOCK", None),
        getattr(errno, "EDEADLK", None),
    )
    if e is not None
)


def _lock_fd_nonblocking(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return
    if msvcrt is not None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        return
    raise RuntimeLockError("No supported file locking backend (fcntl/msvcrt) available on this platform")


def _unlock_fd(fd: int) -> None:
    if fcntl is not None:
        fcntl.flock(fd, fcntl.LOCK_UN)
        return
    if msvcrt is not None:
        with contextlib.suppress(OSError):
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


@dataclass
class LockOwnerInfo:
    pid: int
    hostname: str
    instance_id: str
    state_dir: str
    started_at: float

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: object) -> LockOwnerInfo | None:
        if not isinstance(data, dict):
            return None
        try:
            return cls(
                pid=int(data["pid"]),
                hostname=str(data.get("hostname", "")),
                instance_id=str(data.get("instance_id", "")),
                state_dir=str(data.get("state_dir", "")),
                started_at=float(data.get("started_at", 0.0)),
            )
        except (KeyError, TypeError, ValueError):
            owner = None  # malformed metadata -> treated as unknown owner
            return owner


class RuntimeLockError(RuntimeError):
    """Raised when the runtime lock cannot be acquired or ownership is lost."""

    def __init__(self, message: str, *, owner: LockOwnerInfo | None = None) -> None:
        super().__init__(message)
        self.owner = owner


def canonical_state_dir(state_dir: Path | str) -> Path:
    return Path(state_dir).expanduser().resolve()


def _parse_owner(raw: bytes) -> LockOwnerInfo | None:
    if not raw.strip():
        return None
    try:
        return LockOwnerInfo.from_dict(json.loads(raw.decode("utf-8", "replace")))
    except ValueError:
        owner = None  # corrupt lockfile contents -> unknown owner
        return owner


def inspect_owner(state_dir: Path | str, lock_name: str = DEFAULT_LOCK_NAME) -> LockOwnerInfo | None:
    """Read the owner metadata recorded in the lockfile, if any."""
    path = canonical_state_dir(state_dir) / lock_name
    try:
        fd = os.open(str(path), os.O_RDONLY)
    except OSError:
        owner = None  # missing/unreadable lockfile -> no recorded owner
        return owner
    try:
        chunks = []
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        os.close(fd)
    return _parse_owner(b"".join(chunks))


class RuntimeLock:
    """Exclusive, non-blocking runtime lock bound to a canonical state directory."""

    def __init__(
        self,
        state_dir: Path | str,
        *,
        lock_name: str = DEFAULT_LOCK_NAME,
        instance_id: str | None = None,
    ) -> None:
        self.state_dir = canonical_state_dir(state_dir)
        self.lock_name = lock_name
        self.lock_path = self.state_dir / lock_name
        self.instance_id = instance_id or uuid.uuid4().hex
        self._fd: int | None = None
        self._identity: tuple[int, int] | None = None
        self._owner: LockOwnerInfo | None = None

    @property
    def owner(self) -> LockOwnerInfo | None:
        return self._owner

    @property
    def held(self) -> bool:
        return self._fd is not None

    def _read_fd_owner(self, fd: int) -> LockOwnerInfo | None:
        try:
            os.lseek(fd, 0, os.SEEK_SET)
            return _parse_owner(os.read(fd, 65536))
        except OSError:
            owner = None  # unreadable fd -> unknown owner
            return owner

    def _try_acquire_once(self) -> LockOwnerInfo | None:
        """Return owner info on success, None if the path was replaced (retry)."""
        self.state_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.lock_path), os.O_RDWR | os.O_CREAT | getattr(os, "O_CLOEXEC", 0), 0o600)
        try:
            if hasattr(os, "fchmod"):
                with contextlib.suppress(OSError):  # e.g. foreign-owned file on exotic fs
                    os.fchmod(fd, 0o600)
            try:
                _lock_fd_nonblocking(fd)
            except OSError as exc:
                if exc.errno not in _LOCK_CONTENTION_ERRNOS:
                    raise
                owner = self._read_fd_owner(fd)
                if owner is None:
                    owner = inspect_owner(self.state_dir, self.lock_name)
                who = f"pid={owner.pid} host={owner.hostname}" if owner else "unknown owner"
                raise RuntimeLockError(
                    f"runtime lock {self.lock_path} is held by another gateway ({who})", owner=owner
                ) from exc
            fst = os.fstat(fd)
            try:
                pst = os.stat(str(self.lock_path))
            except FileNotFoundError:
                pst = None
            if pst is None or (pst.st_dev, pst.st_ino) != (fst.st_dev, fst.st_ino):
                return None  # unlinked / replaced between open and lock
            owner = LockOwnerInfo(
                pid=os.getpid(),
                hostname=socket.gethostname(),
                instance_id=self.instance_id,
                state_dir=str(self.state_dir),
                started_at=time.time(),
            )
            data = json.dumps(owner.to_dict(), sort_keys=True).encode("utf-8")
            os.ftruncate(fd, 0)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, data)
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            raise
        self._fd = fd
        self._identity = (fst.st_dev, fst.st_ino)
        self._owner = owner
        return owner

    def acquire(self) -> LockOwnerInfo:
        if self._fd is not None:
            if self.verify_ownership() and self._owner is not None:
                return self._owner
            raise RuntimeLockError("runtime lock ownership was lost (lockfile unlinked or replaced)")
        for _ in range(2):
            owner = self._try_acquire_once()
            if owner is not None:
                return owner
        raise RuntimeLockError(f"runtime lock {self.lock_path} was replaced while acquiring")

    def verify_ownership(self) -> bool:
        if self._fd is None or self._identity is None:
            return False
        try:
            fst = os.fstat(self._fd)
            pst = os.stat(str(self.lock_path))
        except OSError:
            owned = False  # fd closed or lockfile removed -> ownership lost
            return owned
        return (fst.st_dev, fst.st_ino) == self._identity and (pst.st_dev, pst.st_ino) == self._identity

    def release(self) -> None:
        fd = self._fd
        if fd is None:
            return
        self._fd = None
        self._identity = None
        self._owner = None
        try:
            _unlock_fd(fd)
        finally:
            os.close(fd)

    def __enter__(self) -> LockOwnerInfo:
        return self.acquire()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.release()
