"""Bounded interactive PTY session manager for jaeger-tools (stdlib-only).

Supports interactive CLI prompts, REPLs, and background local dev servers while
enforcing:
- Strict session cap (`max_sessions`, default 4) and idle TTL auto-reaping.
- Dedicated background drain thread per PTY with bounded ring buffer (prevents deadlocks).
- Optional SandboxPort wrapping (macOS Seatbelt) and workspace-pinned working directory.
- Clean process-group teardown (`SIGTERM` -> `SIGKILL`) on `stop()` or `close_all()`.
"""

from __future__ import annotations

import codecs
import contextlib
import errno
import logging
import os
import select
import signal
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jaeger_contracts import SandboxPort, SandboxProfile

logger = logging.getLogger(__name__)

try:
    import pty
except ImportError:  # pty is Unix-only; importing the portable Gateway must still work.
    pty = None

__all__ = ["PtySessionError", "PtySessionManager"]

_log = logging.getLogger(__name__)


class PtySessionError(RuntimeError):
    """Raised on invalid PTY operations, capacity exhaustion, or unknown session IDs."""


@dataclass
class _PtyRecord:
    pty_id: str
    command: str
    cwd: Path
    proc: subprocess.Popen[bytes]
    master_fd: int
    owner: object | None = None
    created_at: float = field(default_factory=time.time)
    last_activity: float = field(default_factory=time.time)
    buffer: str = ""
    read_cursor: int = 0
    closed: bool = False
    lock: threading.Lock = field(default_factory=threading.Lock)
    reader_thread: threading.Thread | None = None
    # Shared by the drain thread and the exit flush so a multibyte character
    # split across two reads is never decoded twice or lost.
    decoder: Any = field(
        default_factory=lambda: codecs.getincrementaldecoder("utf-8")(errors="replace")
    )


class PtySessionManager:
    """Lifecycle-managed pool of interactive PTY sessions."""

    def __init__(
        self,
        workspace: Path,
        *,
        sandbox: SandboxPort | None = None,
        max_sessions: int = 4,
        idle_ttl_s: float = 600.0,
        max_buffer_chars: int = 65_536,
    ) -> None:
        self._workspace = Path(workspace).expanduser().resolve()
        self._sandbox = sandbox
        self._max_sessions = max(1, int(max_sessions))
        self._idle_ttl_s = max(5.0, float(idle_ttl_s))
        self._max_buffer_chars = max(4096, int(max_buffer_chars))
        self._lock = threading.RLock()
        self._sessions: dict[str, _PtyRecord] = {}
        self._closed = False

    def _resolve_cwd(self, cwd: str | None) -> Path:
        if not cwd or not str(cwd).strip():
            return self._workspace
        raw = Path(str(cwd)).expanduser()
        target = raw.resolve() if raw.is_absolute() else (self._workspace / raw).resolve()
        if getattr(self._sandbox, "workspace_only", False):
            if not target.is_relative_to(self._workspace) or not target.is_dir():
                raise PtySessionError("Choose a folder in this workspace.")
            return target
        home_jaeger = (Path.home() / ".jaeger").resolve()
        safe_roots = (
            self._workspace,
            Path("/tmp").resolve(),
            Path("/private/tmp").resolve(),
            *(home_jaeger / sub for sub in ("minecraft-server", "offload", "logs", "avatars", "runtimes", "video-intake")),
        )
        if any(target == root or root in target.parents for root in safe_roots):
            if not target.is_dir():
                raise PtySessionError(f"Working directory does not exist: {cwd!r}")
            return target
        raise PtySessionError(f"Working directory {cwd!r} escapes allowed roots ({self._workspace}, /tmp)")

    def _reap_idle_locked(self) -> None:
        now = time.time()
        expired: list[str] = []
        for pid, rec in self._sessions.items():
            if (now - rec.last_activity) > self._idle_ttl_s:
                expired.append(pid)
        for pid in expired:
            rec = self._sessions.pop(pid, None)
            if rec is not None:
                self._terminate_record(rec)

    def _append_locked(self, rec: _PtyRecord, text: str) -> None:
        """Buffer decoded output, trimming the oldest bytes past the cap."""
        rec.buffer += text
        if len(rec.buffer) > self._max_buffer_chars:
            overflow = len(rec.buffer) - self._max_buffer_chars
            rec.buffer = rec.buffer[overflow:]
            rec.read_cursor = max(0, rec.read_cursor - overflow)
        rec.last_activity = time.time()

    def _drain_loop(self, rec: _PtyRecord) -> None:
        fd = rec.master_fd
        while not rec.closed:
            try:
                rlist, _, _ = select.select([fd], [], [], 0.15)
            except (OSError, ValueError):
                break
            if not rlist:
                if rec.closed or rec.proc.poll() is not None:
                    # Do one last non-blocking drain check before exiting.
                    try:
                        r2, _, _ = select.select([fd], [], [], 0.02)
                        if not r2:
                            break
                    except (OSError, ValueError):
                        break
                continue
            # Read and buffer inside one lock hold so a concurrent snapshot
            # flush can never observe a chunk that left the pty but has not
            # reached the buffer yet.
            with rec.lock:
                try:
                    chunk = os.read(fd, 4096)
                except OSError as exc:
                    if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EINTR):
                        continue
                    break
                if not chunk:
                    break
                self._append_locked(rec, rec.decoder.decode(chunk))

    def _flush_pending(self, rec: _PtyRecord) -> None:
        """Move bytes the exited child left in the pty into the shared buffer.

        A snapshot that reports a process as exited must not race the drain
        thread. On a loaded host (or one that revokes the pty once the session
        leader exits) the thread can lose the CPU long enough that a fixed short
        join gives up while the pty still holds the child's final output, and
        the caller then stops reading for good -- the tail is silently dropped.
        Draining here removes that window: both readers append under the same
        lock and share the record's incremental decoder, so no byte is lost or
        split across a multibyte boundary.
        """
        fd = rec.master_fd
        for _ in range(64):
            try:
                ready, _, _ = select.select([fd], [], [], 0.05)
            except (OSError, ValueError) as exc:
                logger.debug("_flush_pending: suppressed %s: %s", type(exc).__name__, exc)
                return
            if not ready:
                return
            with rec.lock:
                try:
                    chunk = os.read(fd, 65536)
                except OSError as exc:
                    logger.debug("_flush_pending: suppressed %s: %s", type(exc).__name__, exc)
                    return
                if not chunk:
                    return
                self._append_locked(rec, rec.decoder.decode(chunk))

    @staticmethod
    def _terminate_record(rec: _PtyRecord) -> None:
        rec.closed = True
        own_pgrp = os.getpgrp() if hasattr(os, "getpgrp") else -1
        if rec.proc.poll() is None:
            try:
                if rec.proc.pid and rec.proc.pid != own_pgrp:
                    os.killpg(rec.proc.pid, signal.SIGTERM)
                else:
                    rec.proc.terminate()
            except OSError:
                with contextlib.suppress(ProcessLookupError):
                    rec.proc.terminate()
            try:
                rec.proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                try:
                    if rec.proc.pid and rec.proc.pid != own_pgrp:
                        os.killpg(rec.proc.pid, signal.SIGKILL)
                    else:
                        rec.proc.kill()
                except OSError:
                    with contextlib.suppress(ProcessLookupError):
                        rec.proc.kill()
                try:
                    rec.proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    _log.warning("Timed out waiting for terminal process teardown", exc_info=True)
        if rec.owner is not None and rec.proc.pid and rec.proc.pid != own_pgrp:
            # An interactive shell may have exited with jobs still in its own group.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(rec.proc.pid, signal.SIGKILL)
        if rec.reader_thread is not None and rec.reader_thread.is_alive():
            rec.reader_thread.join(timeout=1.0)
        with contextlib.suppress(OSError):
            os.close(rec.master_fd)

    def _snapshot(self, rec: _PtyRecord, *, unread_only: bool = True, tail_chars: int = 8000) -> dict[str, Any]:
        rc = rec.proc.poll()
        if rec.owner is not None:
            tail_chars = self._max_buffer_chars
            if rc is not None and rec.reader_thread:
                # Report an exit only once the pty is actually empty: a fixed
                # join silently drops the child's final output when the drain
                # thread is starved.
                self._flush_pending(rec)
        with rec.lock:
            if unread_only:
                out = rec.buffer[rec.read_cursor :]
                rec.read_cursor = len(rec.buffer)
            else:
                out = rec.buffer[-tail_chars:]
        return {
            "pty_id": rec.pty_id,
            "pid": rec.proc.pid,
            "running": rc is None,
            "exit_code": rc,
            "output": out[-tail_chars:],
        }

    def start(
        self,
        command: str,
        *,
        cwd: str | None = None,
        initial_wait_s: float = 0.25,
        allow_network: bool = False,
        owner: object | None = None,
        cwd_fd: int | None = None,
    ) -> dict[str, Any]:
        if pty is None:
            raise PtySessionError("Interactive terminals are not supported on this host.")
        cmd = (command or "").strip()
        if not cmd:
            raise PtySessionError("command is required")
        work_dir = self._resolve_cwd(cwd)
        with self._lock:
            if self._closed:
                raise PtySessionError("This terminal has closed.")
            self._reap_idle_locked()
            active = [r for r in self._sessions.values() if r.proc.poll() is None]
            if len(active) >= self._max_sessions:
                raise PtySessionError(
                    f"Maximum active PTY sessions ({self._max_sessions}) reached; stop an existing session first."
                )
            rec = self._spawn(cmd, work_dir, allow_network, owner, cwd_fd)
            self._sessions[rec.pty_id] = rec

        wait_s = max(0.0, min(float(initial_wait_s), 5.0))
        if wait_s > 0:
            time.sleep(wait_s)
        return self._snapshot(rec, unread_only=True)

    def _spawn(
        self, cmd: str, work_dir: Path, allow_network: bool, owner: object | None, cwd_fd: int | None,
    ) -> _PtyRecord:
        argv: list[str] = ["/bin/sh", "-c", cmd]
        env = {k: v for k, v in os.environ.items() if k not in ("PYTHONHOME", "__PYVENV_LAUNCHER__")}
        private = getattr(self._sandbox, "workspace_only", False)
        if private:
            from .registry import workspace_command, workspace_shell_env

            env = workspace_shell_env(self._workspace)
            argv[2] = workspace_command(cmd, env["PATH"])
        pass_fds: tuple[int, ...] = ()
        if owner is not None:
            if cwd_fd is None or not work_dir.is_relative_to(self._workspace) or not os.path.samefile(work_dir, cwd_fd):
                raise PtySessionError("Choose a folder in the configured workspace.")
            # Change into the pinned descriptor after exec, without preexec_fn in
            # the threaded Gateway. Never source profile files or export server credentials.
            launcher = Path(__file__).with_name("_pty_shell.py")
            argv = [sys.executable, "-I", "-S", str(launcher), str(cwd_fd)]
            pass_fds = (cwd_fd,)
            env = {
                "PATH": os.defpath + ":/opt/homebrew/bin:/usr/local/bin",
                "HOME": "/var/empty",
                "HISTFILE": os.devnull,
                "TERM": "xterm-256color",
                "PS1": "$ ",
                "LC_CTYPE": "en_US.UTF-8",
            }
        if self._sandbox is not None:
            profile = SandboxProfile(workspace=self._workspace, allow_network=bool(allow_network))
            spec = self._sandbox.prepare(argv, profile)
            argv = list(spec.argv)

        master_fd, slave_fd = pty.openpty()
        env.setdefault("TERM", "xterm-256color")
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        try:
            if owner is not None or private:
                os.set_blocking(master_fd, False)
            proc = subprocess.Popen(
                argv,
                cwd=os.sep if owner is not None else str(work_dir),
                pass_fds=pass_fds,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                start_new_session=True,
                close_fds=True,
                env=env,
            )
        except Exception:
            os.close(master_fd)
            raise
        finally:
            os.close(slave_fd)

        pty_id = f"pty_{uuid.uuid4().hex[:8]}"
        rec = _PtyRecord(pty_id=pty_id, command=cmd[:240], cwd=work_dir, proc=proc, master_fd=master_fd, owner=owner)
        t = threading.Thread(target=self._drain_loop, args=(rec,), name=f"jaeger-{pty_id}", daemon=True)
        rec.reader_thread = t
        t.start()
        return rec

    def _record(self, pty_id: str, owner: object | None) -> _PtyRecord:
        with self._lock:
            rec = self._sessions.get(pty_id)
            if rec is None or rec.owner is not owner:
                raise PtySessionError(f"Unknown PTY session: {pty_id!r}")
            return rec

    def resize(self, pty_id: str, cols: int, rows: int, *, owner: object | None = None) -> None:
        """Resize the kernel PTY, retaining the same capability as input and output."""
        import termios

        if not (2 <= cols <= 500 and 2 <= rows <= 500):
            raise PtySessionError("Terminal dimensions must be between 2 and 500.")
        with self._lock:
            rec = self._record(pty_id, owner)
            termios.tcsetwinsize(rec.master_fd, (rows, cols))

    def send(
        self,
        pty_id: str,
        data: str,
        *,
        enter: bool = True,
        wait_s: float = 0.25,
        owner: object | None = None,
    ) -> dict[str, Any]:
        rec = self._record(pty_id, owner)
        if rec.proc.poll() is not None:
            return self._snapshot(rec, unread_only=True)
        payload = str(data or "")
        if enter and not payload.endswith(("\n", "\r")):
            payload += "\n"
        try:
            raw_bytes = payload.encode("utf-8")
            deadline = time.monotonic() + 0.5
            while raw_bytes:
                left = deadline - time.monotonic()
                if left <= 0 or not select.select([], [rec.master_fd], [], left)[1]:
                    raise PtySessionError("Terminal input queue is full.")
                with self._lock:
                    if rec.closed or self._sessions.get(pty_id) is not rec:
                        raise PtySessionError("Terminal closed.")
                    written = os.write(rec.master_fd, raw_bytes)
                    if written <= 0:
                        raise PtySessionError("Terminal closed.")
                    raw_bytes = raw_bytes[written:]
        except OSError as exc:
            raise PtySessionError(f"Failed writing to PTY {pty_id!r}: {exc}") from exc
        rec.last_activity = time.time()
        delay = max(0.0, min(float(wait_s), 5.0))
        if delay > 0:
            time.sleep(delay)
        return self._snapshot(rec, unread_only=True)

    def read(
        self,
        pty_id: str,
        *,
        wait_s: float = 0.1,
        tail_chars: int = 8000,
        full_tail: bool = False,
        owner: object | None = None,
    ) -> dict[str, Any]:
        rec = self._record(pty_id, owner)
        delay = max(0.0, min(float(wait_s), 5.0))
        if delay > 0 and rec.proc.poll() is None:
            time.sleep(delay)
        rec.last_activity = time.time()
        return self._snapshot(rec, unread_only=not full_tail, tail_chars=max(256, min(int(tail_chars), 32_000)))

    def list_sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            self._reap_idle_locked()
            items: list[dict[str, Any]] = []
            for rec in self._sessions.values():
                if rec.owner is not None:
                    continue
                rc = rec.proc.poll()
                items.append({
                    "pty_id": rec.pty_id,
                    "pid": rec.proc.pid,
                    "command": rec.command,
                    "running": rc is None,
                    "exit_code": rc,
                    "created_at": rec.created_at,
                })
            return items

    def stop(self, pty_id: str, *, owner: object | None = None) -> dict[str, Any]:
        with self._lock:
            rec = self._record(pty_id, owner)
            del self._sessions[pty_id]
        self._terminate_record(rec)
        return self._snapshot(rec, unread_only=False)

    def shutdown(self) -> None:
        """Revoke starts before draining children when a private turn ends."""
        with self._lock:
            self._closed = True
        self.close_all()

    def close_all(self) -> None:
        with self._lock:
            records = list(self._sessions.values())
            self._sessions.clear()
        for rec in records:
            self._terminate_record(rec)
