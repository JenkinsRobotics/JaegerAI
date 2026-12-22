"""Persistent SHA-256-hashed token store for Jaeger's Hermes iPhone bridge.

Preserves paired iPhone access and refresh sessions across Gateway restarts and
`./jaeger update` rollouts without writing raw bearer/refresh tokens to disk.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import tempfile
import threading
import time
from collections.abc import Iterator, MutableMapping
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _digest(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _normalize_loaded_entry(entry: dict[str, Any]) -> dict[str, Any]:
    out = dict(entry)
    rev = out.get("revision")
    if isinstance(rev, list):
        out["revision"] = tuple(rev)
    return out


class PhoneTokenStore(MutableMapping[str, dict[str, Any]]):
    """MutableMapping storing phone bridge tokens by SHA-256 hash on disk (0600)."""

    def __init__(self, state_dir: Path | None = None) -> None:
        self._lock = threading.RLock()
        self._path: Path | None = (Path(state_dir) / "phone_bridge_tokens.json") if state_dir is not None else None
        self._data: dict[str, dict[str, Any]] = {}
        self._load()

    def _key(self, token: str) -> str:
        # Allow callers iterating over stored keys (already 64-hex digests) as well as raw tokens.
        if len(token) == 64 and all(c in "0123456789abcdef" for c in token):
            return token
        return _digest(token)

    def _load(self) -> None:
        if self._path is None or not self._path.is_file():
            return
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            logger.debug("Could not read phone_bridge_tokens.json; starting empty", exc_info=True)
            return
        if not isinstance(raw, dict):
            return
        now = time.time()
        loaded: dict[str, dict[str, Any]] = {}
        for key, val in raw.items():
            if not isinstance(key, str) or not isinstance(val, dict):
                continue
            exp = val.get("expires_at")
            if isinstance(exp, (int, float)) and float(exp) <= now:
                continue
            loaded[key] = _normalize_loaded_entry(val)
        self._data = loaded

    def _save_locked(self) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                dir=self._path.parent, delete=False, mode="w", encoding="utf-8"
            ) as fp:
                json.dump(self._data, fp, indent=2)
                fp.write("\n")
                tmp_name = fp.name
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, self._path)
        except OSError:
            logger.debug("Failed persisting phone_bridge_tokens.json", exc_info=True)

    def __getitem__(self, token: str) -> dict[str, Any]:
        with self._lock:
            return self._data[self._key(token)]

    def __setitem__(self, token: str, value: dict[str, Any]) -> None:
        with self._lock:
            stored = dict(value)
            if isinstance(stored.get("refresh_for"), str) and stored["refresh_for"]:
                stored["refresh_for"] = self._key(stored["refresh_for"])
            self._data[self._key(token)] = stored
            self._save_locked()

    def __delitem__(self, token: str) -> None:
        with self._lock:
            del self._data[self._key(token)]
            self._save_locked()

    def __iter__(self) -> Iterator[str]:
        with self._lock:
            return iter(list(self._data.keys()))

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)

    def revoke_pair(self, token: str) -> None:
        """Remove an access token and any refresh token pointing to it."""
        with self._lock:
            k = self._key(token)
            changed = self._data.pop(k, None) is not None
            for rk in [key for key, info in self._data.items() if info.get("refresh_for") == k]:
                self._data.pop(rk, None)
                changed = True
            if changed:
                self._save_locked()
