"""Independent phone credentials.

select_config never reads YAML. Documented keys only:
dashboard.basic_auth.username
dashboard.basic_auth.password_hash
"""
from __future__ import annotations

import hashlib
import logging
import os
from pathlib import Path
from typing import Callable

_LOG = logging.getLogger(__name__)
_ENV = "JAEGER_PHONE_HERMES_CONFIG"
_NAME = "phone-login.yaml"
_REV_CACHE: dict[str, tuple[tuple[int, int, int], str | None]] = {}


def credential_revision(config_path: str | Path, loader: Callable[[Path], dict[str, str]]) -> str | None:
    """Return a stat-cached digest of basic_auth credentials so unrelated config edits never log out paired devices."""
    path = Path(config_path)
    try:
        st = path.stat()
    except OSError:
        _LOG.debug("Login config revision unavailable (missing or unreadable config)")
        return None
    stat_key = (st.st_ino, st.st_mtime_ns, st.st_size)
    key = str(path)
    cached = _REV_CACHE.get(key)
    if cached is not None and cached[0] == stat_key:
        return cached[1]
    basic = loader(path)
    u = str(basic.get("username") or "").strip()
    h = str(basic.get("password_hash") or "").strip()
    s = str(basic.get("secret") or "").strip()
    digest = hashlib.sha256(f"{u}\0{h}\0{s}".encode("utf-8")).hexdigest() if (u and h) else None
    _REV_CACHE[key] = (stat_key, digest)
    return digest

def select_config(store, explicit) -> Path:
    if explicit is not None:
        return Path(explicit)
    env = os.environ.get(_ENV)
    if env:
        return Path(env)
    default = Path.home() / ".jaeger" / _NAME
    if getattr(store, "db_path", None) is not None:
        candidate = Path(store.db_path).parent / _NAME
        if candidate.exists() or candidate.is_symlink():
            return candidate
        default = candidate
    legacy = Path.home() / ".hermes" / "config.yaml"
    if legacy.exists():
        return legacy
    return default
