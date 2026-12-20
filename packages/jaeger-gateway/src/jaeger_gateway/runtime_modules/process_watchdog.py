"""Startup milestone tracker and child-process/MCP orphan reaper for Jaeger Gateway.

Ported from Hermes Agent's startup watchdog and process supervisor patterns:
- Records boot milestones and detects hung startup phases.
- Tracks spawned child MCP / worker PIDs in a JSON registry under ~/.jaeger/run/
  so stale orphans from a prior crash are cleanly terminated on startup and shutdown.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class BootMilestone:
    name: str
    elapsed_ms: int
    ok: bool = True
    detail: str = ""


@dataclass
class StartupWatchdog:
    state_dir: Path
    deadline_s: float = 45.0
    started_monotonic: float = field(default_factory=time.monotonic)
    milestones: list[BootMilestone] = field(default_factory=list)
    ready_at: float | None = None

    @property
    def registry_path(self) -> Path:
        return self.state_dir / "run" / "managed_children.json"

    def mark(self, name: str, *, ok: bool = True, detail: str = "") -> BootMilestone:
        elapsed_ms = int((time.monotonic() - self.started_monotonic) * 1000)
        ms = BootMilestone(name=name, elapsed_ms=elapsed_ms, ok=ok, detail=detail)
        self.milestones.append(ms)
        return ms

    def mark_ready(self) -> None:
        self.ready_at = time.time()
        self.mark("gateway_ready")

    def is_overdue(self) -> bool:
        if self.ready_at is not None:
            return False
        return (time.monotonic() - self.started_monotonic) > self.deadline_s

    def snapshot(self) -> dict[str, Any]:
        return {
            "ready": self.ready_at is not None,
            "ready_at": self.ready_at,
            "elapsed_ms": int((time.monotonic() - self.started_monotonic) * 1000),
            "deadline_s": self.deadline_s,
            "overdue": self.is_overdue(),
            "milestones": [asdict(m) for m in self.milestones],
        }

    def _load_registry(self) -> dict[str, dict[str, Any]]:
        if not self.registry_path.is_file():
            return {}
        try:
            data = json.loads(self.registry_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): v for k, v in data.items() if isinstance(v, dict)}
        except (OSError, json.JSONDecodeError):
            logger.debug("StartupWatchdog failed to load child registry %s", self.registry_path, exc_info=True)
        return {}

    def _save_registry(self, reg: dict[str, dict[str, Any]]) -> None:
        self.registry_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.registry_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(reg, indent=2), encoding="utf-8")
        tmp.replace(self.registry_path)

    def register_child(self, pid: int, *, kind: str, label: str = "") -> None:
        if pid <= 1:
            return
        reg = self._load_registry()
        reg[str(pid)] = {
            "pid": int(pid),
            "parent_pid": os.getpid(),
            "kind": kind,
            "label": label,
            "registered_at": time.time(),
        }
        self._save_registry(reg)

    def unregister_child(self, pid: int) -> None:
        reg = self._load_registry()
        if str(pid) in reg:
            del reg[str(pid)]
            self._save_registry(reg)

    def reap_stale_orphans(self, *, dry_run: bool = False) -> list[int]:
        """Terminate any managed child processes left behind by a previous gateway PID."""
        reg = self._load_registry()
        my_pid = os.getpid()
        reaped: list[int] = []
        kept: dict[str, dict[str, Any]] = {}
        for pid_str, info in reg.items():
            pid = int(info.get("pid") or 0)
            parent = int(info.get("parent_pid") or 0)
            if pid <= 1 or pid == my_pid:
                continue
            if parent == my_pid:
                kept[pid_str] = info
                continue
            try:
                os.kill(pid, 0)
            except (ProcessLookupError, PermissionError):
                logger.debug("StartupWatchdog skipping unreachable PID %d", pid)
                continue
            if not dry_run:
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    logger.debug("StartupWatchdog SIGTERM failed for PID %d", pid, exc_info=True)
            reaped.append(pid)
        if not dry_run:
            self._save_registry(kept)
        if reaped:
            logger.info("StartupWatchdog reaped %d stale child PID(s): %s", len(reaped), reaped)
        return reaped
