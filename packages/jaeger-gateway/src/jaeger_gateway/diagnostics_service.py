"""Canonical Gateway diagnostics & single-state-root truth service.

Extracted from `runtime.py` as part of the JaegerAI Product-Engineering Refactor
(Owns: state_dir sanity checks, droid-ptz / hardware capability truth snapshot;
 Must Not Own: HTTP routing, LLM prompts, or hardware actuation).
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
from typing import Any
import logging

logger = logging.getLogger(__name__)


def assess_state_dir(state_dir: str | Path) -> dict[str, Any]:
    """Check whether Gateway state_dir points to a temporary folder instead of canonical ~/.jaeger."""
    resolved = Path(state_dir).expanduser().resolve()
    canonical = (Path.home() / ".jaeger").resolve()
    tmp_roots = {Path("/tmp").resolve(), Path("/private/tmp").resolve(), Path(tempfile.gettempdir()).resolve()}
    raw_str = str(resolved)
    in_temp = any(resolved == root or root in resolved.parents for root in tmp_roots) or "/var/folders/" in raw_str
    in_pytest = bool(os.environ.get("PYTEST_CURRENT_TEST"))
    warnings: list[str] = []
    if in_temp and not in_pytest:
        warnings.append(
            f"Gateway is running in temporary state_dir '{resolved}' instead of canonical '{canonical}'. "
            "Memory, HomeKit credentials, enrolled people, and droid-ptz binaries may split-brain across processes."
        )
    return {
        "state_dir": str(resolved),
        "canonical_state_dir": str(canonical),
        "is_canonical": resolved == canonical,
        "is_temp_state_dir": in_temp,
        "warnings": warnings,
    }


def resolve_droid_ptz_truth() -> dict[str, Any]:
    """Inspect real live droid-ptz binary availability without running hardware actuation."""
    try:
        from jaeger_droid.host_droid import _resolve_droid_ptz

        ptz_path = _resolve_droid_ptz()
    except Exception:  # noqa: BLE001
        logger.debug("Handled exception", exc_info=True)
        ptz_path = None
    return {
        "installed": bool(ptz_path),
        "path": ptz_path or "",
        "install_hint": (
            ""
            if ptz_path
            else "Install droid-ptz / linkcam-cli to ~/.jaeger/droid/bin/droid-ptz to enable physical PTZ gimbal motion."
        ),
    }


def build_capability_truth(runtime: Any) -> dict[str, Any]:
    """Assemble a concise, truthful, read-only runtime capability snapshot for diagnostics & prompts."""
    state_info = assess_state_dir(getattr(runtime, "state_dir", Path.home() / ".jaeger"))
    ptz_info = resolve_droid_ptz_truth()

    droid = getattr(runtime, "droid", None)
    droid_awake = False
    droid_estop = False
    if droid is not None:
        try:
            obs = droid.observe()
            droid_awake = bool(obs.get("awake"))
            droid_estop = bool(obs.get("estop_latched"))
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)

    homekit_tools = 0
    registry = getattr(runtime, "tools", None)
    if registry is not None and hasattr(registry, "list_tools"):
        try:
            for td in registry.list_tools() or ():
                nm = str(td.get("name") or "").lower()
                if nm.startswith(("homekit_", "home_", "mcp_homeclaw")) or nm == "desk_light":
                    homekit_tools += 1
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)

    return {
        "state": state_info,
        "droid_ptz": ptz_info,
        "droid_awake": droid_awake,
        "droid_estop": droid_estop,
        "homekit_tools_count": homekit_tools,
        "warnings": list(state_info["warnings"]) + ([ptz_info["install_hint"]] if not ptz_info["installed"] else []),
    }


__all__ = ["assess_state_dir", "build_capability_truth", "resolve_droid_ptz_truth"]
