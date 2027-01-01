"""Single Gateway admission boundary for chat, board and unattended workers."""

import time
from collections.abc import Mapping
from typing import Any

from .planner_pair import validate_assignment, worker_receipt


def spawn_worker(rt, task, *, role, on_start=None, validate_result=None, on_complete=None, **options):
    """Install identity before execution and attach receipts before delivering each result."""
    registered = None

    def register(aid):
        nonlocal registered
        registered = aid
        if on_start:
            on_start(aid)
        rt._subagent_meta.setdefault(aid, {
            "agent_id": aid, "role": role, "started_at": time.time(),
            "task": options.get("title", "")[:240], "goal_id": options.get("goal_id", ""),
        })

    def validate(result):
        if validate_result:
            validate_result(result)
        else:
            validate_assignment(rt, result)

    def complete(result):
        # Errors before the first turn bypass the normal validation hook.
        if "execution" not in result and registered:
            worker_receipt(result, rt._subagent_meta.get(registered, {}))
        if on_complete:
            on_complete(result)

    try:
        return rt.subagents.spawn(task, role=role, on_start=register, validate_result=validate,
                                  on_complete=complete, **options)
    except Exception:
        if registered:
            rt._subagent_meta.pop(registered, None)
        raise


def worker_result(result: Mapping[str, Any]) -> dict[str, Any]:
    """Use the orchestrator's settled state for both awaited and polled results."""
    return {
        "status": result["status"],
        "verdict": result.get("verdict"),
        "steps": result.get("steps"),
        "content": str(result.get("content") or ""),
        **{key: result[key] for key in ("verification", "error", "contract", "execution") if result.get(key)},
    }
