"""Persistent JSON state and shared HTTP helpers for Jaeger's native phone bridge."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from aiohttp import web

_log = logging.getLogger(__name__)


async def read_json_object(request: web.Request) -> dict[str, Any]:
    """Parse a JSON request body as a dict, returning 400 on invalid input."""
    try:
        body = await request.json()
    except (ValueError, TypeError) as exc:
        raise web.HTTPBadRequest(
            text=json.dumps({"detail": "Invalid JSON body."}),
            content_type="application/json",
        ) from exc
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(
            text=json.dumps({"detail": "Expected a JSON object."}),
            content_type="application/json",
        )
    return body


def json_error(status: int, detail: str) -> web.Response:
    return web.json_response({"detail": detail}, status=status)


def no_store_json(payload: Any, *, status: int = 200) -> web.Response:
    return web.json_response(payload, status=status, headers={"Cache-Control": "no-store"})


class PhoneBridgeState:
    """Thread-safe JSON-backed state store for Jaeger's native phone API."""

    def __init__(self, state_dir: Path | None = None) -> None:
        self._lock = threading.RLock()
        self._path = (Path(state_dir) / "phone_bridge_state.json") if state_dir is not None else None
        self._data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if self._path is None or not self._path.is_file():
            return {}
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError) as exc:
            _log.warning("Could not load phone bridge state %s: %s", self._path, exc)
            return {}

    def _save_locked(self) -> None:
        if self._path is None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".phone_bridge_", suffix=".tmp", dir=str(self._path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(self._data, handle, indent=2, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self._path)
        except OSError as exc:
            _log.warning("Could not persist phone bridge state %s: %s", self._path, exc)
            try:
                os.unlink(tmp_name)
            except OSError:
                _log.debug("Could not unlink temp phone bridge state %s", tmp_name)

    @property
    def state_dir(self) -> Path | None:
        return self._path.parent if self._path is not None else None

    @property
    def data(self) -> dict[str, Any]:
        return self._data

    def save(self) -> None:
        with self._lock:
            self._save_locked()

    def get_section(self, key: str) -> dict[str, Any]:
        with self._lock:
            val = self._data.get(key)
            return json.loads(json.dumps(val)) if isinstance(val, dict) else {}

    def update_section(self, key: str, updater) -> dict[str, Any]:
        with self._lock:
            current = self._data.get(key)
            working = json.loads(json.dumps(current)) if isinstance(current, dict) else {}
            updated = updater(working)
            if not isinstance(updated, dict):
                updated = working
            self._data[key] = updated
            self._save_locked()
            return json.loads(json.dumps(updated))

    def set_section(self, key: str, value: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._data[key] = dict(value)
            self._save_locked()
            return dict(self._data[key])
