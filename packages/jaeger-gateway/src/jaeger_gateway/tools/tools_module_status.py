"""Read-only ``module_status`` agent tool for querying evidence-backed JaegerAI module status.

Registered only when ``JAEGER_MODULE_STATUS_ENABLED`` is enabled and
``rt.module_status`` is initialized. Strictly read-only: never mutates module
status, code, or runtime state.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..runtime_modules.module_status_adapter import is_module_status_enabled
from . import ToolRegFn

_VALID_MODES = ("module", "all", "impact", "priorities")


def register_module_status_tools(rt: Any, reg: ToolRegFn) -> None:
    """Register the read-only ``module_status`` tool when the feature flag is ON."""
    if not is_module_status_enabled() or getattr(rt, "module_status", None) is None:
        return

    def _module_status(args: Mapping[str, Any]) -> dict[str, Any]:
        adapter = getattr(rt, "module_status", None)
        if adapter is None:
            return {"ok": False, "error": "module_status adapter is not initialized"}
        service = adapter.service

        mode = str(args.get("mode") or "all").strip().lower()
        if mode == "all":
            statuses = service.status_answer(None)
            return {
                "ok": True,
                "mode": "all",
                "total_modules": len(statuses),
                "modules": [s.to_dict() for s in statuses],
            }

        if mode == "module":
            module_name = str(args.get("module") or "").strip()
            if not module_name:
                return {"ok": False, "error": "'module' is required when mode='module'"}
            statuses = service.status_answer(module_name)
            return {
                "ok": True,
                "mode": "module",
                "module": statuses[0].to_dict(),
            }

        if mode == "impact":
            raw_paths = args.get("paths")
            if raw_paths is None:
                paths: list[str] = []
            elif isinstance(raw_paths, str):
                paths = [raw_paths.strip()] if raw_paths.strip() else []
            elif isinstance(raw_paths, Sequence) and not isinstance(raw_paths, (bytes, bytearray)):
                paths = [str(p).strip() for p in raw_paths if str(p).strip()]
            else:
                return {"ok": False, "error": "'paths' must be an array of repository path strings"}
            report = service.plan_impact(paths)
            return {
                "ok": True,
                "mode": "impact",
                "impact": report.to_dict(),
            }

        if mode == "priorities":
            priorities = service.repair_priorities()
            return {
                "ok": True,
                "mode": "priorities",
                "priorities": [p.to_dict() for p in priorities],
                "advisory_only": True,
            }

        return {
            "ok": False,
            "error": f"Invalid mode {mode!r}; expected one of: {', '.join(_VALID_MODES)}",
        }

    reg(
        "module_status",
        (
            "Read-only query of JaegerAI's evidence-backed module catalog status, "
            "changed-path blast radius (impact), and advisory repair priorities."
        ),
        {
            "type": "object",
            "properties": {
                "mode": {
                    "type": "string",
                    "enum": list(_VALID_MODES),
                    "default": "all",
                    "description": (
                        "Query mode: 'all' for full module catalog status, 'module' for a "
                        "single package, 'impact' for changed-path blast radius, or "
                        "'priorities' for advisory repair priorities."
                    ),
                },
                "module": {
                    "type": "string",
                    "description": "Module/package name (e.g. 'jaeger-gateway') when mode='module'.",
                },
                "paths": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Repository paths to analyze when mode='impact'.",
                },
            },
        },
        _module_status,
        read_only=True,
        source="jaeger-status",
    )


__all__ = ["register_module_status_tools"]
