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
from typing import Any, Callable, Mapping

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


def verify_token_revision(
    tokens: Any,
    token: str,
    info: Mapping[str, Any],
    config_path: str | Path | None,
    loader: Callable[[Path], dict[str, str]],
    *,
    current_rev: str | None = None,
) -> bool:
    """Verify a token's stored credential revision, migrating legacy 3-int stat tuples safely."""
    if config_path is None:
        return False
    cur_rev = current_rev if current_rev is not None else credential_revision(config_path, loader)
    if not cur_rev:
        return False
    stored_rev = info.get("revision")
    if stored_rev == cur_rev:
        return True
    if (
        isinstance(stored_rev, (list, tuple))
        and len(stored_rev) == 3
        and all(isinstance(x, int) and not isinstance(x, bool) for x in stored_rev)
    ):
        basic = loader(Path(config_path))
        username = str(basic.get("username") or "").strip()
        if username and str(info.get("user_id") or "") == f"basic:{username}":
            if tokens is not None and token:
                try:
                    tokens[token] = {**dict(info), "revision": cur_rev}
                except Exception:  # noqa: BLE001
                    _LOG.debug("Could not persist migrated phone token revision", exc_info=True)
            return True
    return False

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
