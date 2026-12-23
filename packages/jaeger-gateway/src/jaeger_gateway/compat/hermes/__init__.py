"""Dedicated Hermes iOS & Web compatibility adapter boundary for Jaeger Gateway."""

from __future__ import annotations

import importlib
import importlib.abc
import importlib.machinery
import sys
from pathlib import Path
from types import ModuleType
from typing import Sequence

from .adapter import (
    HERMES_ADAPTER_KEY,
    HermesCompatAdapter,
    dispatch_roomlink_request,
    hermes_compat_enabled,
    register_hermes_adapter,
    register_hermes_compat_adapter,
)

_COMPAT_DIR = Path(__file__).resolve().parent
_LEGACY_PREFIX = "jaeger_gateway."
_TARGET_PREFIX = "jaeger_gateway.compat.hermes."


class _AliasLoader(importlib.abc.Loader):
    def __init__(self, target_name: str) -> None:
        self._target_name = target_name

    def create_module(self, spec: importlib.machinery.ModuleSpec) -> ModuleType:
        target = importlib.import_module(self._target_name)
        sys.modules[spec.name] = target
        return target

    def exec_module(self, module: ModuleType) -> None:
        return None


class _LegacyHermesCompatFinder(importlib.abc.MetaPathFinder):
    """Redirect legacy `jaeger_gateway.phone_*` / `routes_hermes*` imports to `compat.hermes`."""

    def find_spec(
        self,
        fullname: str,
        path: Sequence[str] | None = None,
        target: ModuleType | None = None,
    ) -> importlib.machinery.ModuleSpec | None:
        _ = (path, target)
        if not fullname.startswith(_LEGACY_PREFIX):
            return None
        tail = fullname[len(_LEGACY_PREFIX):]
        if "." in tail:
            return None
        if not (tail.startswith("phone_") or tail.startswith("routes_hermes")):
            return None
        if not (_COMPAT_DIR / f"{tail}.py").is_file():
            return None
        return importlib.machinery.ModuleSpec(fullname, _AliasLoader(f"{_TARGET_PREFIX}{tail}"))


def install_legacy_import_aliases() -> None:
    """Install the idempotent read-only import alias finder for moved Hermes compat modules."""
    if not any(isinstance(f, _LegacyHermesCompatFinder) for f in sys.meta_path):
        sys.meta_path.append(_LegacyHermesCompatFinder())


__all__ = [
    "HERMES_ADAPTER_KEY",
    "HermesCompatAdapter",
    "dispatch_roomlink_request",
    "hermes_compat_enabled",
    "install_legacy_import_aliases",
    "register_hermes_adapter",
    "register_hermes_compat_adapter",
]
