"""Independent phone credentials.

select_config never reads YAML. Documented keys only:
dashboard.basic_auth.username
dashboard.basic_auth.password_hash
"""
from __future__ import annotations

import os
from pathlib import Path

_ENV = "JAEGER_PHONE_HERMES_CONFIG"
_NAME = "phone-login.yaml"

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
