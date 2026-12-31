"""Root pytest configuration for the 100% standalone modular JaegerAI framework."""

from __future__ import annotations

import contextvars
import sys
from typing import Any

import pytest
from jaeger_tools.tool_registry import restore_registry, snapshot_registry

_MISSING = object()


def _snapshot_jaeger_contextvars() -> list[tuple[contextvars.ContextVar[Any], Any]]:
    """Capture current values of all loaded `jaeger_*` module-level ContextVars."""
    snaps: list[tuple[contextvars.ContextVar[Any], Any]] = []
    for mod_name, mod in list(sys.modules.items()):
        if not mod_name.startswith("jaeger_") or mod is None:
            continue
        mod_dict = getattr(mod, "__dict__", None)
        if not isinstance(mod_dict, dict):
            continue
        for value in mod_dict.values():
            if isinstance(value, contextvars.ContextVar):
                cur = value.get(_MISSING)
                if isinstance(cur, dict):
                    cur = dict(cur)
                elif isinstance(cur, set):
                    cur = set(cur)
                snaps.append((value, cur))
    return snaps


@pytest.fixture(autouse=True)
def _no_live_process_or_network_probes():
    """Keep tests off the live process table and network residency probes.

    Injects through the production seams ``set_orphan_portal_pid_provider`` (stack
    stop must never signal a real detached portal from a test) and
    ``set_network_engines_default`` (bootstrap must not probe oMLX/Ollama).
    """
    from jaeger_ai import stack_probe
    from jaeger_gateway.runtime_modules import runtime_bootstrap

    stack_probe.set_orphan_portal_pid_provider(lambda: [])
    runtime_bootstrap.set_network_engines_default(False)
    try:
        yield
    finally:
        stack_probe.set_orphan_portal_pid_provider(None)
        runtime_bootstrap.set_network_engines_default(None)


@pytest.fixture(autouse=True)
def _isolate_tool_registry():
    snap = snapshot_registry()
    cv_snaps = _snapshot_jaeger_contextvars()
    try:
        yield
    finally:
        restore_registry(snap)
        for cv, prev in cv_snaps:
            if prev is not _MISSING:
                cv.set(dict(prev) if isinstance(prev, dict) else set(prev) if isinstance(prev, set) else prev)
            else:
                try:
                    cv.get()
                except LookupError:
                    pass
                else:
                    # ContextVar had no default before the test; reset by setting None only if safe.
                    pass
