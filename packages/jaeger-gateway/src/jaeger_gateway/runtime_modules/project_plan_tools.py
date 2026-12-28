"""Owner-gated agent tool handlers and prompt-context lookup for multi-step projects."""

from __future__ import annotations

import logging
from pathlib import Path
import re
from typing import Any, Mapping

from jaeger_contracts import AutonomyMode
from jaeger_orchestration import (
    BoardError,
    TaskBoard,
    audit_goal_continuation,
    complete_project_step,
    create_project_plan,
    get_project_execution_summary,
    list_project_plans,
    reclaim_stale_board_claims,
    resume_project_after_restart,
)

from ..projects_repo import ProjectsRepository
from .predictive_synthesis import (
    ACTIVE_RUN_CONTEXT,
    _TRUSTED_SUPERVISED_SESSION,
    plan_discovery_enabled,
    resolve_dispatch_session_id,
)

logger = logging.getLogger(__name__)

_NEGATIVE_INTENT_RE = re.compile(
    r"\b(?:do not|don't|don’t|never)\s+(?:start|build|run|execute|change|do|save|queue|propose)\b|"
    r"\b(?:cancel (?:that|it)|never mind|already (?:done|finished)|just (?:answer|explain))\b",
    flags=re.IGNORECASE,
)


def _require_local_owner_dispatch_turn(rt: Any, *, require_prompt: bool = True) -> dict[str, Any]:
    """Enforce the same interactive local owner-turn restriction as propose_work_plan."""
    ctx = ACTIVE_RUN_CONTEXT.get() or {}
    sid = ctx.get("session_id")
    dispatch_sid = resolve_dispatch_session_id(rt)
    if not ctx.get("owner_local") or not sid or sid != dispatch_sid or _TRUSTED_SUPERVISED_SESSION.get() != sid:
        raise PermissionError("Project plan mutations require an interactive local owner turn in the active Dispatch.")
    if hasattr(rt, "_workspace_for_session") and rt._workspace_for_session(sid).resolve() != rt.workspace.resolve():
        raise PermissionError("The plan board executes in the Gateway workspace, not this session's linked workspace.")
    if require_prompt:
        prompt = str(ctx.get("owner_prompt") or "").strip()
        has_slash_workflow = bool(ctx.get("slash_workflows"))
        if not prompt or prompt.startswith("[SCHEDULED JOB") or (prompt.startswith("/") and not has_slash_workflow):
            raise ValueError("A project plan needs a conversational owner request or signal.")
        if _NEGATIVE_INTENT_RE.search(prompt):
            raise ValueError("The owner did not ask to start or save work in this turn.")
    return ctx


def _workspace_for_project(rt: Any, project_id: str) -> Path:
    try:
        proj = ProjectsRepository(rt.store).get_project(project_id)
        root_str = str((proj or {}).get("root_path") or "").strip()
        if root_str:
            return Path(root_str).expanduser().resolve()
    except Exception:  # noqa: BLE001
        logger.debug("Project workspace lookup failed for %s", project_id, exc_info=True)
    return Path(rt.workspace).expanduser().resolve()


def propose_project_work_plan(rt: Any, args: Mapping[str, Any]) -> dict[str, Any]:
    """Extend propose_work_plan to support project_id while preserving owner-turn & Owner Autonomy gates."""
    project_id = str(args.get("project_id") or "").strip()
    if not project_id:
        return rt._propose_work_plan(args)
    ctx = _require_local_owner_dispatch_turn(rt, require_prompt=True)
    kind = args.get("kind")
    if kind not in ("requested", "inferred"):
        raise ValueError("Choose requested or inferred for the proposal kind.")
    if kind == "inferred" and not plan_discovery_enabled(rt):
        raise PermissionError("Inferred suggestions are disabled in the current initiative settings.")
    raw_review_only = args.get("review_only", False)
    if not isinstance(raw_review_only, bool):
        raise ValueError("review_only must be a boolean.")
    plan = create_project_plan(
        rt.task_board,
        project_id=project_id,
        title=str(args.get("title") or "").strip(),
        reason=str(args.get("reason") or "").strip(),
        steps=list(args.get("items") or ()),
        owner=str(args.get("owner") or "").strip(),
        plan_key=str(args.get("plan_key") or "").strip(),
        auto_run=False,
    )
    review_only = raw_review_only or bool(ctx.get("slash_plan_review_only"))
    auto_run = (
        kind == "requested"
        and not review_only
        and plan.get("state") == "suggested"
        and getattr(rt, "_autonomy_mode", AutonomyMode.WORKSPACE_SANDBOX) != AutonomyMode.ASK_ON_WRITE
        and rt.authorized_grants.get_settings().owner_autonomy
    )
    if auto_run:
        plan = rt.task_board.move_plan(plan["id"], "run", is_owner=True)
        if hasattr(rt, "board_dispatcher"):
            rt.board_dispatcher.poke()
        rt.global_bus.publish("work_plan.updated", {"plan_id": plan["id"], "state": plan["state"]})
        return {
            "ok": True,
            "project_id": project_id,
            "plan": plan,
            "auto_queued": True,
            "message": "Project plan auto-approved under Owner Autonomy and queued on the Task Board.",
        }
    rt.global_bus.publish("work_plan.updated", {"plan_id": plan["id"], "state": plan["state"]})
    return {
        "ok": True,
        "project_id": project_id,
        "plan": plan,
        "auto_queued": False,
        "message": "Project plan saved as suggested for owner review.",
    }


def project_board_list(rt: Any, *, state: str = "", project_id: str = "") -> dict[str, Any]:
    """List board items and, when project_id is given, include multi-step project summary & scoped audit."""
    base = rt._task_board_list(state=state)
    pid = str(project_id or "").strip()
    if not pid:
        return base
    ws = _workspace_for_project(rt, pid)
    summary = get_project_execution_summary(rt.task_board, pid, workspace=ws)
    plan_ids = [p["id"] for p in list_project_plans(rt.task_board, pid)]
    active_ids = list(getattr(rt, "_active_board_items", {}).keys())
    continuation = audit_goal_continuation(rt.task_board, active_item_ids=active_ids, goal_ids=plan_ids)
    return {**base, "project_id": pid, "summary": summary, "continuation": continuation}


def project_board_update(
    rt: Any,
    *,
    item_id: str = "",
    move: str = "",
    text: str = "",
    minutes: float | None = None,
    project_id: str = "",
    plan_id: str = "",
    reopen_on_failure: bool = True,
) -> dict[str, Any]:
    """Extend task_board_update with owner-gated project plan actions, step verification, and restart resume."""
    move_norm = str(move or "").strip().lower()
    if move_norm not in ("verify_step", "resume_project", "plan_run", "plan_pause", "plan_resume", "plan_cancel", "plan_dismiss"):
        return rt._task_board_update(item_id=item_id, move=move, text=text, minutes=minutes)
    _require_local_owner_dispatch_turn(rt, require_prompt=False)
    pid = str(project_id or "").strip()
    if not pid:
        return {"ok": False, "error": "project_id is required for project plan moves."}
    ws = _workspace_for_project(rt, pid)
    try:
        if move_norm == "verify_step":
            item = rt.task_board.get(item_id)
            if item is None or item.labels.get("project_id") != pid:
                return {"ok": False, "error": f"Step {item_id!r} not found for project {pid!r}."}
            res = complete_project_step(
                rt.task_board,
                item_id,
                workspace=ws,
                summary=text,
                assignment_runtime=getattr(rt, "assignments", None),
            )
            if hasattr(rt, "board_dispatcher"):
                rt.board_dispatcher.poke()
            return res
        if move_norm == "resume_project":
            res = resume_project_after_restart(
                rt.task_board,
                project_id=pid,
                workspace=ws,
                assignment_runtime=getattr(rt, "assignments", None),
                reopen_on_failure=reopen_on_failure,
            )
            plan_ids = [p["id"] for p in list_project_plans(rt.task_board, pid)]
            active_ids = list(getattr(rt, "_active_board_items", {}).keys())
            res["stale_reclaim"] = reclaim_stale_board_claims(
                rt.task_board,
                active_item_ids=active_ids,
                goal_ids=plan_ids,
            )
            if hasattr(rt, "board_dispatcher"):
                rt.board_dispatcher.poke()
            return res
        owned_ids = {p["id"] for p in list_project_plans(rt.task_board, pid)}
        if plan_id not in owned_ids:
            return {"ok": False, "error": f"Plan {plan_id!r} not found for project {pid!r}."}
        action = move_norm.removeprefix("plan_")
        plan = rt.task_board.move_plan(plan_id, action, is_owner=True)
        if action in ("run", "resume") and hasattr(rt, "board_dispatcher"):
            rt.board_dispatcher.poke()
        rt.global_bus.publish("work_plan.updated", {"plan_id": plan["id"], "state": plan["state"]})
        return {"ok": True, "project_id": pid, "plan": plan}
    except BoardError as exc:
        return {"ok": False, "code": exc.code, "error": str(exc)}


def resolve_project_summary_for_context(
    store: Any,
    board: TaskBoard | None,
    workspace: Path | str | None,
    *,
    session_id: str = "",
    project_id: str = "",
) -> dict[str, Any] | None:
    """Resolve active multi-step project summary for prompt injection (D6)."""
    if store is None:
        return None
    try:
        repo = ProjectsRepository(store)
        resolved_pid = str(project_id or "").strip()
        if not resolved_pid and session_id:
            linked = repo.projects_for_session(session_id)
            if linked:
                resolved_pid = str(linked[0].get("project_id") or "").strip()
        if not resolved_pid and workspace is not None:
            ws_resolved = Path(workspace).expanduser().resolve()
            for proj in repo.list_projects(limit=200):
                root = str(proj.get("root_path") or "").strip()
                if root and Path(root).expanduser().resolve() == ws_resolved:
                    resolved_pid = str(proj.get("project_id") or "").strip()
                    break
        if not resolved_pid:
            return None
        tb = board if board is not None else TaskBoard(Path(store.db_path).expanduser().resolve().parent)
        summary = get_project_execution_summary(tb, resolved_pid, workspace=workspace)
        return summary if summary.get("plan_count", 0) > 0 else None
    except Exception:  # noqa: BLE001
        logger.debug("Project summary context resolution failed", exc_info=True)
        return None
