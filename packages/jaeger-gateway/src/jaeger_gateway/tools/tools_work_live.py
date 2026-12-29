"""Read-only work_live_snapshot tool returning the same JSON as GET /v1/work/live."""

from __future__ import annotations

from typing import Any

from ..runtime_modules.live_work_wiring import snapshot_for_runtime


def register_work_live_tools(runtime: Any, reg: Any) -> None:
    from .chat_tasks import register_chat_tasks

    register_chat_tasks(runtime, reg)

    def _snapshot(args: Any) -> dict[str, Any]:
        project_id = str((args or {}).get("project_id") or "").strip() or None
        return snapshot_for_runtime(runtime, project_id=project_id, receipts_limit=20)

    reg(
        "work_live_snapshot",
        (
            "Read-only Live Work snapshot (jaeger.work.live.v1): module health, active runs, "
            "plans and steps, and verification receipts. Call it before starting, claiming, "
            "or verifying a plan step."
        ),
        {
            "type": "object",
            "properties": {
                "project_id": {
                    "type": "string",
                    "description": "Optional project id to limit plans to one project.",
                },
            },
        },
        _snapshot,
        read_only=True,
        source="platform",
    )


__all__ = ["register_work_live_tools"]
