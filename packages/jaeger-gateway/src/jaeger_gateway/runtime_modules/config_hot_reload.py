"""Zero-downtime JSON config hot-reloader for Jaeger Gateway.

Ported from Hermes Agent's change_watcher / plugin_reload pattern:
Watches ~/.jaeger/{model_routing,mcp_servers,bot_roster,modules}.json by content SHA-256
and triggers registered reload callbacks atomically without restarting the gateway.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

DEFAULT_WATCHED_CONFIGS: tuple[str, ...] = (
    "model_routing.json",
    "mcp_servers.json",
    "bot_roster.json",
    "modules.json",
)


def _file_digest(path: Path) -> str:
    if not path.is_file():
        return ""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        logger.debug("ConfigHotReloader could not hash %s", path, exc_info=True)
        return ""


@dataclass
class ConfigHotReloader:
    state_dir: Path
    filenames: tuple[str, ...] = DEFAULT_WATCHED_CONFIGS
    _digests: dict[str, str] = field(default_factory=dict)
    _callbacks: dict[str, list[Callable[[str, dict[str, Any]], None]]] = field(default_factory=dict)
    reload_count: int = 0
    last_reload_at: float | None = None
    last_errors: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.baseline()

    def baseline(self) -> None:
        for fn in self.filenames:
            self._digests[fn] = _file_digest(self.state_dir / fn)

    def on_change(self, filename: str, callback: Callable[[str, dict[str, Any]], None]) -> None:
        self._callbacks.setdefault(filename, []).append(callback)

    def poll_once(self) -> list[str]:
        """Check watched JSON files and invoke callbacks for any valid changed configs."""
        changed: list[str] = []
        for fn in self.filenames:
            path = self.state_dir / fn
            digest = _file_digest(path)
            if digest == self._digests.get(fn, ""):
                continue
            if not digest:
                self._digests[fn] = ""
                continue
            try:
                parsed = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(parsed, dict):
                    raise ValueError("Top-level JSON value must be an object")
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                # Fail-closed: keep prior digest/state if file is mid-write or invalid JSON
                self.last_errors[fn] = str(exc)
                logger.warning("ConfigHotReloader skipped invalid %s: %s", fn, exc)
                continue

            self._digests[fn] = digest
            self.last_errors.pop(fn, None)
            changed.append(fn)
            self.reload_count += 1
            self.last_reload_at = time.time()
            for cb in self._callbacks.get(fn, ()):
                try:
                    cb(fn, parsed)
                except Exception as exc:
                    self.last_errors[fn] = str(exc)
                    logger.warning("ConfigHotReloader callback error for %s: %s", fn, exc, exc_info=True)
        return changed

    def snapshot(self) -> dict[str, Any]:
        return {
            "watched": list(self.filenames),
            "reload_count": self.reload_count,
            "last_reload_at": self.last_reload_at,
            "errors": dict(self.last_errors),
        }
