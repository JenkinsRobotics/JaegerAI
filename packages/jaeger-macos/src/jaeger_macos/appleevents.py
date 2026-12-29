"""Cross-process AppleEvents serializer & bounded osascript execution.

macOS GUI apps (Mail.app, Calendar.app, Contacts.app, Messages.app, System Events)
handle AppleEvents on a single main queue. Concurrent osascript calls from
parallel threads OR separate processes (Gateway, skills, helper scripts) contend
and time out simultaneously.

``appleevents_lock`` enforces BOTH a process-local ``threading.RLock`` AND an
interprocess ``fcntl.flock`` lockfile so separate processes serialize cleanly.
"""

from __future__ import annotations

import contextlib
import os
import platform
import re
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable, Iterator

from .computer_guard import check_app_automation_allowed

import logging
logger = logging.getLogger(__name__)

try:
    import fcntl
except ImportError:  # pragma: no cover — non-POSIX fallback
    fcntl = None  # type: ignore[assignment]

_THREAD_LOCKS_GUARD = threading.Lock()
_THREAD_LOCKS: dict[str, threading.RLock] = {}
_SAFE_TARGET = re.compile(r"[^a-z0-9_-]+")
_TELL_APP_RE = re.compile(r'tell\s+application\s+"([^"]+)"', re.IGNORECASE)


def _timeout_error(timeout_seconds: float, target: str) -> str:
    base = f"AppleScript timed out after {timeout_seconds}s."
    if (target or "").strip().lower() == "reminders":
        return (
            f"{base} This does not establish a permission denial. Retry with a small limit and one named list. "
            "If listing Reminders lists also fails, check System Settings > Privacy & Security > Automation."
        )
    return f"{base} Do not repeat without narrowing the query (smaller batch, named account)."


def _lock_dir() -> Path:
    override = os.environ.get("JAEGER_APPLEEVENTS_LOCK_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    state_root = os.environ.get("JAEGER_STATE_DIR") or os.environ.get("JAEGER_HOME")
    if state_root:
        return Path(state_root).expanduser() / "run"
    return Path.home() / ".jaeger" / "run"


def _thread_lock_for(key: str) -> threading.RLock:
    with _THREAD_LOCKS_GUARD:
        lock = _THREAD_LOCKS.get(key)
        if lock is None:
            lock = threading.RLock()
            _THREAD_LOCKS[key] = lock
        return lock


@contextlib.contextmanager
def appleevents_lock(target: str = "global") -> Iterator[None]:
    """Serialize AppleEvents across threads AND processes for ``target``."""
    slug = _SAFE_TARGET.sub("-", (target or "global").strip().lower()).strip("-") or "global"
    lock_file = _lock_dir() / f"appleevents-{slug}.lock"
    tlock = _thread_lock_for(str(lock_file))
    with tlock:
        fd: int | None = None
        try:
            lock_file.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(lock_file, os.O_CREAT | os.O_RDWR, 0o600)
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
        except OSError:
            # Read-only or restricted temp environment: retain in-process thread lock.
            if fd is not None:
                try:
                    os.close(fd)
                except OSError as exc:
                    logger.debug("appleevents_lock: suppressed %s: %s", type(exc).__name__, exc)
                fd = None
        try:
            yield
        finally:
            if fd is not None:
                try:
                    if fcntl is not None:
                        fcntl.flock(fd, fcntl.LOCK_UN)
                finally:
                    os.close(fd)


def escape_applescript(text: str) -> str:
    """Escape backslashes and double-quotes for an AppleScript string literal."""
    return (text or "").replace("\\", "\\\\").replace('"', '\\"')


def run_applescript(
    script: str,
    *,
    timeout_seconds: float = 25.0,
    target: str = "global",
    argv: list[str] | None = None,
    language: str = "AppleScript",
    runner: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """Run one bounded, cross-process-serialized ``osascript`` call. Never raises."""
    # Fail-closed guard against automating sensitive apps (credential managers, Keychain, System Settings)
    targets_to_check: list[str] = []
    if target and target.strip().lower() != "global":
        targets_to_check.append(target.strip())
    for m in _TELL_APP_RE.finditer(script or ""):
        app_ref = m.group(1).strip()
        if app_ref:
            targets_to_check.append(app_ref)
    for app_target in targets_to_check:
        decision = check_app_automation_allowed(app_target)
        if not decision.allowed:
            return {
                "ok": False,
                "success": False,
                "exit_code": 1,
                "timed_out": False,
                "raw_output": "",
                "moved_count": 0,
                "error": f"Blocked by ComputerUseGuard: {decision.reason}",
            }
    if platform.system() != "Darwin":
        return {
            "ok": False,
            "success": False,
            "exit_code": 1,
            "timed_out": False,
            "raw_output": "",
            "moved_count": 0,
            "error": "AppleScript is only available on macOS",
        }
    if shutil.which("osascript") is None:
        return {
            "ok": False,
            "success": False,
            "exit_code": 1,
            "timed_out": False,
            "raw_output": "",
            "moved_count": 0,
            "error": "osascript not on PATH (macOS-only utility)",
        }
    cmd = ["osascript", "-l", language, "-e", script]
    if argv:
        cmd.append("--")
        cmd.extend(argv)
    exec_fn = runner or subprocess.run
    try:
        with appleevents_lock(target):
            out = exec_fn(
                cmd,
                check=False,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "success": False,
            "exit_code": 124,
            "timed_out": True,
            "raw_output": "",
            "moved_count": 0,
            "error": _timeout_error(timeout_seconds, target),
        }
    except Exception as exc:  # noqa: BLE001
        logger.debug("run_applescript: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
        return {
            "ok": False,
            "success": False,
            "exit_code": 1,
            "timed_out": False,
            "raw_output": "",
            "moved_count": 0,
            "error": f"{type(exc).__name__}: {exc}",
        }
    raw = (getattr(out, "stdout", "") or "").strip()
    rc = int(getattr(out, "returncode", 1))
    if rc != 0:
        err = (getattr(out, "stderr", "") or getattr(out, "stdout", "") or "osascript failed").strip()
        return {
            "ok": False,
            "success": False,
            "exit_code": rc,
            "timed_out": False,
            "raw_output": raw,
            "moved_count": 0,
            "error": err,
        }
    return {
        "ok": True,
        "success": True,
        "exit_code": 0,
        "timed_out": False,
        "raw_output": raw,
        "moved_count": 0,
        "error": None,
    }
