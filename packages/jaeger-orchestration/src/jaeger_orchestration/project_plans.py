"""Multi-step project plans on TaskBoard work_plans with owners, deliverables, dependencies, and restart recovery."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import logging
from pathlib import Path
import time
from typing import Any, Iterable, Mapping, Sequence

from jaeger_contracts.completion import normalize_completion

from .objective_planner import ObjectivePlan
from .orchestrator import _is_bare_intent_promise
from .roadmap_drift import Roadmap
from .task_board import (
    BoardError,
    TaskBoard,
    TaskBoardItem,
)

logger = logging.getLogger(__name__)

__all__ = [
    "DeliverableCheckResult",
    "ProjectStepSpec",
    "complete_project_step",
    "create_project_plan",
    "get_project_execution_summary",
    "list_project_plans",
    "plan_project_from_objective",
    "plan_project_from_roadmap",
    "resume_project_after_restart",
    "verify_step_deliverables",
]


@dataclass(frozen=True)
class ProjectStepSpec:
    """Declarative step inside a multi-step project plan."""

    key: str
    title: str
    brief: str
    owner: str
    deliverables: tuple[str, ...]
    depends_on: tuple[str, ...] = ()
    checks: tuple[dict[str, Any], ...] = ()
    priority: int = 2
    review_role: str = ""
    labels: dict[str, str] = field(default_factory=dict)

    def to_board_spec(self, project_id: str) -> dict[str, Any]:
        completion: dict[str, Any] = {"artifacts": list(self.deliverables)}
        if self.checks:
            completion["checks"] = [dict(c) for c in self.checks]
        merged_labels = {
            **self.labels,
            "project_id": project_id,
            "step_key": self.key,
            "step_owner": self.owner,
        }
        if self.review_role:
            merged_labels["review_role"] = self.review_role
        return {
            "key": self.key,
            "title": self.title,
            "brief": self.brief,
            "for_bot": self.owner,
            "priority": max(1, min(int(self.priority), 3)),
            "needs": list(self.depends_on),
            "labels": merged_labels,
            "completion": normalize_completion(completion),
        }


@dataclass(frozen=True)
class DeliverableCheckResult:
    """Structured result from verifying a step's declared deliverables on disk."""

    status: str
    artifacts: list[dict[str, Any]]
    error: str = ""
    checked_at: float = 0.0

    @property
    def ok(self) -> bool:
        return self.status == "verified"

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "status": self.status,
            "kind": "workspace_files",
            "artifacts": list(self.artifacts),
            "checked_at": self.checked_at,
        }
        if self.error:
            payload["error"] = self.error
        return payload


def _resolve_json_pointer(doc: Any, pointer: str) -> Any:
    if pointer in ("", "/"):
        return doc
    if not pointer.startswith("/"):
        raise ValueError(f"Invalid JSON pointer: {pointer}")
    cur = doc
    for raw_token in pointer.lstrip("/").split("/"):
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, Mapping) and token in cur:
            cur = cur[token]
        elif isinstance(cur, list):
            idx = int(token)
            cur = cur[idx]
        else:
            raise KeyError(f"JSON pointer not found: {pointer}")
    return cur


def _check_single_artifact(
    root: Path,
    rel_path: str,
    checks: Sequence[Mapping[str, Any]],
    *,
    started_at: float | None,
    clock_skew_s: float,
) -> tuple[dict[str, Any] | None, str]:
    probe = root
    for part in Path(rel_path).parts:
        probe = probe / part
        if probe.is_symlink():
            return None, f"Deliverable path uses a symlink: {rel_path}"
    target = (root / rel_path).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None, f"Deliverable escapes workspace: {rel_path}"
    if not target.is_file():
        return None, f"Expected deliverable missing: {rel_path}"
    try:
        stat = target.stat()
        raw_bytes = target.read_bytes()
    except OSError as exc:
        return None, f"Deliverable unreadable ({rel_path}): {exc}"
    if len(raw_bytes) == 0:
        return None, f"Deliverable is empty: {rel_path}"
    if started_at is not None and stat.st_mtime < (float(started_at) - float(clock_skew_s)):
        return None, f"Deliverable predates job start (stale): {rel_path}"
    if checks:
        try:
            parsed = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            return None, f"Deliverable JSON check failed ({rel_path}): {exc}"
        for chk in checks:
            pointer = str(chk.get("pointer") or "")
            expected = chk.get("equals")
            try:
                actual = _resolve_json_pointer(parsed, pointer)
            except (KeyError, ValueError, IndexError) as exc:
                return None, f"Deliverable check failed ({rel_path} {pointer}): {exc}"
            if actual != expected:
                return None, f"Deliverable check mismatch ({rel_path} {pointer}): expected {expected!r}, got {actual!r}"
    return {
        "path": rel_path,
        "sha256": hashlib.sha256(raw_bytes).hexdigest(),
        "bytes": len(raw_bytes),
        "mtime": stat.st_mtime,
    }, ""


def _artifacts_drifted(
    fresh: Sequence[Mapping[str, Any]],
    prior: Sequence[Mapping[str, Any]] | None,
) -> bool:
    if prior is None:
        return False
    prior_map = {str(a.get("path") or ""): str(a.get("sha256") or "") for a in prior if isinstance(a, Mapping)}
    fresh_map = {str(a.get("path") or ""): str(a.get("sha256") or "") for a in fresh if isinstance(a, Mapping)}
    if set(prior_map) != set(fresh_map):
        return True
    for key, old_hash in prior_map.items():
        if old_hash and fresh_map.get(key) != old_hash:
            return True
    return False


def verify_step_deliverables(
    workspace: Path | str,
    completion: Mapping[str, Any] | None,
    *,
    started_at: float | None = None,
    prior_artifacts: Sequence[Mapping[str, Any]] | None = None,
    clock_skew_s: float = 1.0,
) -> DeliverableCheckResult:
    """Verify every declared deliverable exists, postdates job start, and passes checks."""
    now = time.time()
    if not completion:
        return DeliverableCheckResult(status="failed", artifacts=[], error="Step declares no deliverables.", checked_at=now)
    try:
        spec = normalize_completion(completion)
    except ValueError as exc:
        return DeliverableCheckResult(status="failed", artifacts=[], error=str(exc), checked_at=now)
    root = Path(workspace).expanduser().resolve()
    checks_by_path: dict[str, list[Mapping[str, Any]]] = {}
    for chk in spec.get("checks") or ():
        checks_by_path.setdefault(str(chk["path"]), []).append(chk)
    verified: list[dict[str, Any]] = []
    for rel in spec["artifacts"]:
        entry, err = _check_single_artifact(
            root,
            str(rel),
            checks_by_path.get(str(rel), ()),
            started_at=started_at,
            clock_skew_s=clock_skew_s,
        )
        if err or entry is None:
            return DeliverableCheckResult(status="failed", artifacts=verified, error=err, checked_at=now)
        verified.append(entry)
    if _artifacts_drifted(verified, prior_artifacts):
        return DeliverableCheckResult(
            status="failed",
            artifacts=verified,
            error="Recovered deliverable changed since prior verification receipt.",
            checked_at=now,
        )
    return DeliverableCheckResult(status="verified", artifacts=verified, checked_at=now)


def _coerce_step_spec(raw: ProjectStepSpec | Mapping[str, Any], default_owner: str, index: int) -> ProjectStepSpec:
    if isinstance(raw, ProjectStepSpec):
        owner = raw.owner.strip() or default_owner
        if not owner:
            raise BoardError("board_bad_input", f"Step #{index + 1} ({raw.key}) requires an owner.", status=400)
        return ProjectStepSpec(
            key=raw.key,
            title=raw.title,
            brief=raw.brief,
            owner=owner,
            deliverables=raw.deliverables,
            depends_on=raw.depends_on,
            checks=raw.checks,
            priority=raw.priority,
            review_role=raw.review_role,
            labels=dict(raw.labels),
        )
    if not isinstance(raw, Mapping):
        raise BoardError("board_bad_input", f"Step #{index + 1} must be an object.", status=400)
    key = str(raw.get("key") or f"step_{index + 1}").strip()
    title = str(raw.get("title") or "").strip()
    brief = str(raw.get("brief") or "").strip()
    owner = str(raw.get("owner") or raw.get("for_bot") or default_owner).strip()
    if not owner:
        raise BoardError("board_bad_input", f"Step {key!r} requires an owner (owner or for_bot).", status=400)
    completion = raw.get("completion") if isinstance(raw.get("completion"), Mapping) else {}
    raw_delivs = raw.get("deliverables") if "deliverables" in raw else completion.get("artifacts")
    if isinstance(raw_delivs, str):
        deliverables = (raw_delivs.strip(),) if raw_delivs.strip() else ()
    elif isinstance(raw_delivs, Sequence):
        deliverables = tuple(str(x).strip() for x in raw_delivs if str(x).strip())
    else:
        deliverables = ()
    if not deliverables:
        raise BoardError("board_bad_input", f"Step {key!r} requires at least one deliverable artifact.", status=400)
    raw_checks = raw.get("checks") if "checks" in raw else completion.get("checks")
    checks = tuple(dict(c) for c in (raw_checks or ()) if isinstance(c, Mapping))
    raw_deps = raw.get("depends_on") if "depends_on" in raw else raw.get("needs")
    depends_on = tuple(str(d).strip() for d in (raw_deps or ()) if str(d).strip())
    raw_labels = raw.get("labels") if isinstance(raw.get("labels"), Mapping) else {}
    labels = {str(k): str(v) for k, v in raw_labels.items()}
    return ProjectStepSpec(
        key=key,
        title=title,
        brief=brief,
        owner=owner,
        deliverables=deliverables,
        depends_on=depends_on,
        checks=checks,
        priority=int(raw.get("priority") or 2),
        review_role=str(raw.get("review_role") or "").strip(),
        labels=labels,
    )


def create_project_plan(
    board: TaskBoard,
    *,
    project_id: str,
    title: str,
    steps: Sequence[ProjectStepSpec | Mapping[str, Any]],
    owner: str = "",
    reason: str = "",
    plan_key: str = "",
    auto_run: bool = False,
) -> dict[str, Any]:
    """Create a validated multi-step project plan on TaskBoard work_plans."""
    pid = str(project_id or "").strip()
    if not pid:
        raise BoardError("board_bad_input", "project_id is required.", status=400)
    if not steps:
        raise BoardError("board_bad_input", "Provide at least one project step.", status=400)
    default_owner = str(owner or "").strip()
    coerced = [_coerce_step_spec(raw, default_owner, idx) for idx, raw in enumerate(steps)]
    board_specs = [spec.to_board_spec(pid) for spec in coerced]
    source: dict[str, Any] = {
        "kind": "project",
        "project_id": pid,
        "plan_key": str(plan_key or title).strip(),
        "owner": default_owner or coerced[0].owner,
    }
    plan = board.suggest_plan(
        source=source,
        title=str(title or "").strip(),
        reason=str(reason or f"Multi-step project plan for {pid}").strip(),
        items=board_specs,
    )
    if plan.get("items") != board_specs:
        raise BoardError(
            "board_conflict",
            "A project plan with this key already exists with different steps.",
            status=409,
        )
    if auto_run and plan.get("state") == "suggested":
        plan = board.move_plan(plan["id"], "run", is_owner=True)
    return plan


def list_project_plans(board: TaskBoard, project_id: str, *, limit: int | None = None) -> list[dict[str, Any]]:
    """Return all work_plans associated with a project_id without the 60-row global cap."""
    plans = board.list_plans_for_project(project_id)
    if limit is not None and limit >= 0:
        return plans[: int(limit)]
    return plans


def _step_view(item: TaskBoardItem, workspace: Path | None) -> dict[str, Any]:
    artifacts = list((item.completion or {}).get("artifacts") or ())
    live_check: dict[str, Any] | None = None
    if workspace is not None and item.completion:
        live_check = verify_step_deliverables(workspace, item.completion).to_dict()
    return {
        "item_id": item.item_id,
        "key": item.labels.get("step_key", ""),
        "title": item.title,
        "owner": item.for_bot or item.labels.get("step_owner", ""),
        "state": item.state,
        "depends_on": list(item.needs),
        "deliverables": artifacts,
        "verification": dict(item.verification or {}),
        "live_deliverable_check": live_check,
        "attempts": item.attempts,
        "later_at": item.later_at,
        "result": item.result,
    }


def get_project_execution_summary(
    board: TaskBoard,
    project_id: str,
    *,
    workspace: Path | str | None = None,
) -> dict[str, Any]:
    """Build a single roll-up of multi-step plans, owners, deliverables, dependencies, and blockers."""
    plans = list_project_plans(board, project_id)
    ws = Path(workspace).expanduser().resolve() if workspace else None
    counts: dict[str, int] = {
        "total": 0,
        "done": 0,
        "working": 0,
        "ready": 0,
        "waiting": 0,
        "needs_person": 0,
        "for_review": 0,
        "failed": 0,
        "cancelled": 0,
    }
    owners: set[str] = set()
    blockers: list[dict[str, Any]] = []
    next_ready: list[dict[str, Any]] = []
    plan_views: list[dict[str, Any]] = []
    for plan in plans:
        steps: list[dict[str, Any]] = []
        item_ids = list(plan.get("item_ids") or ())
        if not item_ids:
            for spec in plan.get("items") or ():
                if not isinstance(spec, Mapping):
                    continue
                completion = spec.get("completion") if isinstance(spec.get("completion"), Mapping) else {}
                artifacts = list((completion or {}).get("artifacts") or ())
                step_owner = str(spec.get("for_bot") or (spec.get("labels") or {}).get("step_owner") or "")
                if step_owner and plan.get("state") == "suggested":
                    owners.add(step_owner)
                steps.append({
                    "item_id": "",
                    "key": str(spec.get("key") or ""),
                    "title": str(spec.get("title") or ""),
                    "owner": step_owner,
                    "state": str(plan.get("state") or "suggested"),
                    "depends_on": list(spec.get("needs") or ()),
                    "deliverables": artifacts,
                    "verification": {},
                    "live_deliverable_check": None,
                    "attempts": 0,
                    "later_at": None,
                    "result": "",
                })
        for iid in item_ids:
            item = board.get(iid)
            if item is None:
                continue
            counts["total"] += 1
            counts[item.state] = counts.get(item.state, 0) + 1
            step_owner = item.for_bot or item.labels.get("step_owner", "")
            if step_owner:
                owners.add(step_owner)
            view = _step_view(item, ws)
            steps.append(view)
            if item.state in ("failed", "needs_person", "for_review"):
                blockers.append({"plan_id": plan["id"], "item_id": item.item_id, "title": item.title, "state": item.state, "detail": item.question or item.result})
            elif item.state == "ready" and plan.get("state") == "active":
                next_ready.append({"plan_id": plan["id"], "item_id": item.item_id, "title": item.title, "owner": step_owner})
        plan_views.append({
            "plan_id": plan["id"],
            "title": plan["title"],
            "state": plan["state"],
            "owner": str((plan.get("source") or {}).get("owner") or ""),
            "steps": steps,
        })
    return {
        "project_id": project_id,
        "plan_count": len(plan_views),
        "owners": sorted(owners),
        "counts": counts,
        "blockers": blockers,
        "next_ready": next_ready,
        "plans": plan_views,
    }


def complete_project_step(
    board: TaskBoard,
    item_id: str,
    *,
    workspace: Path | str,
    summary: str = "",
    assignment_runtime: Any = None,
    mutating_tool_calls: int | None = None,
    allow_writes: bool = True,
    actor_kind: str = "owner",
) -> dict[str, Any]:
    """Verify deliverables for a working step in an active plan before marking it done."""
    item = board.get(item_id)
    if item is None:
        raise BoardError("board_not_found", f"Unknown step {item_id!r}.", status=404)
    if item.goal_id and board.is_plan_paused(item.goal_id):
        raise BoardError(
            "board_plan_paused",
            "Cannot verify completion for a step in a paused or cancelled plan.",
            status=409,
        )
    if item.state != "working":
        raise BoardError(
            "board_bad_move",
            f"Only a working step can be verified complete (current state: {item.state}).",
            status=409,
        )
    cleaned_summary = str(summary or "").strip()
    if cleaned_summary and _is_bare_intent_promise(cleaned_summary) and (mutating_tool_calls or 0) == 0:
        raise BoardError(
            "board_bare_intent",
            "Bare intent promise rejected: execute the work and produce verified deliverables before completing.",
            status=400,
        )
    if allow_writes and mutating_tool_calls is not None and mutating_tool_calls == 0 and not item.completion:
        raise BoardError(
            "board_unverified_completion",
            "Cannot mark step done with zero mutating tool calls and no verified deliverables.",
            status=400,
        )
    effective_started_at = _resolve_job_started_at(item, assignment_runtime)
    check = verify_step_deliverables(workspace, item.completion, started_at=effective_started_at)
    if not check.ok:
        raise BoardError("board_deliverable_failed", check.error or "Deliverable verification failed.", status=409)
    before_ready = {i.item_id for i in board.list_items(state="ready", limit=200)}
    updated = board.move(
        item_id,
        "done",
        actor_kind=actor_kind,
        text=cleaned_summary or f"Verified deliverables: {', '.join(a['path'] for a in check.artifacts)}",
        verification=check.to_dict(),
    )
    after_ready = {i.item_id for i in board.list_items(state="ready", limit=200)}
    unlocked = sorted(after_ready - before_ready)
    return {
        "ok": True,
        "item": updated.to_dict(),
        "verification": check.to_dict(),
        "unlocked_item_ids": unlocked,
    }


def _resolve_job_started_at(item: TaskBoardItem, assignment_runtime: Any) -> float | None:
    if assignment_runtime is not None and hasattr(assignment_runtime, "list_assignments"):
        try:
            records = assignment_runtime.list_assignments(board_item_id=item.item_id, limit=1)
            if records:
                rec = records[0]
                for attr in ("started_at", "created_at"):
                    val = getattr(rec, attr, None)
                    if isinstance(val, (int, float)) and val > 0:
                        return float(val)
        except (AttributeError, KeyError, RuntimeError, TypeError, ValueError, OSError) as exc:
            logger.debug("Assignment lookup failed for %s: %s", item.item_id, exc)
    if item.holder_since and item.holder_since > 0:
        return float(item.holder_since)
    return None


def _reconcile_working_step(
    board: TaskBoard,
    item: TaskBoardItem,
    workspace: Path,
    assignment_runtime: Any,
    reopen_on_failure: bool,
) -> tuple[str, dict[str, Any]]:
    started_at = _resolve_job_started_at(item, assignment_runtime)
    check = verify_step_deliverables(workspace, item.completion, started_at=started_at)
    if check.ok:
        board.move(
            item.item_id,
            "done",
            actor_kind="dispatcher",
            text=f"Restart recovery verified deliverables: {', '.join(a['path'] for a in check.artifacts)}",
            verification=check.to_dict(),
        )
        return "verified_done", {"item_id": item.item_id, "title": item.title, "verification": check.to_dict()}
    if reopen_on_failure:
        board.move(
            item.item_id,
            "release",
            actor_kind="dispatcher",
            text=f"Reopened after restart: {check.error}",
        )
        return "reopened", {"item_id": item.item_id, "title": item.title, "reason": check.error}
    board.move(
        item.item_id,
        "failed",
        actor_kind="dispatcher",
        text=f"Blocked after restart: {check.error}",
        verification=check.to_dict(),
    )
    return "blocked", {"item_id": item.item_id, "title": item.title, "reason": check.error}


def resume_project_after_restart(
    board: TaskBoard,
    *,
    project_id: str,
    workspace: Path | str,
    assignment_runtime: Any = None,
    active_item_ids: Iterable[str] = (),
    reopen_on_failure: bool = True,
    recheck_done: bool = False,
) -> dict[str, Any]:
    """Re-verify deliverables for interrupted steps after restart and resume unfinished project plans."""
    root = Path(workspace).expanduser().resolve()
    active_ids = frozenset(str(x) for x in active_item_ids)
    plans = list_project_plans(board, project_id)
    verified_done: list[dict[str, Any]] = []
    reopened: list[dict[str, Any]] = []
    blocked: list[dict[str, Any]] = []
    skipped_active: list[dict[str, Any]] = []
    stale_done: list[dict[str, Any]] = []
    paused_plans: list[str] = []

    for plan in plans:
        plan_id = plan["id"]
        if plan.get("state") in ("paused", "cancelled", "dismissed"):
            paused_plans.append(plan_id)
            continue
        for iid in plan.get("item_ids") or ():
            item = board.get(iid)
            if item is None:
                continue
            if item.state == "working":
                if item.item_id in active_ids:
                    skipped_active.append({"item_id": item.item_id, "title": item.title, "reason": "worker still active"})
                    continue
                bucket, detail = _reconcile_working_step(board, item, root, assignment_runtime, reopen_on_failure)
                if bucket == "verified_done":
                    verified_done.append(detail)
                elif bucket == "reopened":
                    reopened.append(detail)
                else:
                    blocked.append(detail)
            elif recheck_done and item.state == "done" and item.completion:
                prior = item.verification.get("artifacts") if isinstance(item.verification, Mapping) else None
                check = verify_step_deliverables(root, item.completion, prior_artifacts=prior)
                if not check.ok:
                    stale_done.append({"item_id": item.item_id, "title": item.title, "reason": check.error})

    summary = get_project_execution_summary(board, project_id, workspace=root)
    return {
        "ok": True,
        "project_id": project_id,
        "verified_done": verified_done,
        "reopened": reopened,
        "blocked": blocked,
        "skipped_active": skipped_active,
        "stale_done": stale_done,
        "paused_plans": paused_plans,
        "ready_to_dispatch": summary["next_ready"],
        "summary": summary,
    }


def plan_project_from_objective(
    board: TaskBoard,
    *,
    project_id: str,
    objective_plan: ObjectivePlan,
    owner: str = "systems_principal",
    artifact_dir: str = "deliverables",
    auto_run: bool = False,
) -> dict[str, Any]:
    """Convert an ObjectivePlan DAG into a multi-step TaskBoard project plan with deliverables."""
    steps: list[ProjectStepSpec] = []
    for step in objective_plan.steps:
        artifact = f"{artifact_dir.rstrip('/')}/{objective_plan.objective_id}/{step.key}.md"
        steps.append(
            ProjectStepSpec(
                key=step.key,
                title=step.title,
                brief=step.brief or step.title,
                owner=step.for_bot or owner,
                deliverables=(artifact,),
                depends_on=tuple(step.needs),
                priority=step.priority,
                labels={"objective_id": objective_plan.objective_id, "permission_tier": step.tier.value},
            )
        )
    return create_project_plan(
        board,
        project_id=project_id,
        title=objective_plan.title,
        reason=f"Objective plan {objective_plan.objective_id}: {objective_plan.objective}"[:900],
        steps=steps,
        owner=owner,
        plan_key=objective_plan.objective_id,
        auto_run=auto_run,
    )


def plan_project_from_roadmap(
    board: TaskBoard,
    *,
    project_id: str,
    roadmap: Roadmap,
    owner: str = "systems_principal",
    artifact_dir: str = "deliverables",
    auto_run: bool = False,
) -> dict[str, Any]:
    """Convert a Roadmap's milestones into a multi-step TaskBoard project plan (up to 15 milestones)."""
    steps: list[ProjectStepSpec] = []
    for ms in list(roadmap.milestones)[:15]:
        artifact = f"{artifact_dir.rstrip('/')}/{roadmap.roadmap_id}/{ms.milestone_id}.md"
        steps.append(
            ProjectStepSpec(
                key=ms.milestone_id,
                title=ms.title,
                brief=ms.description or ms.title,
                owner=ms.owner or owner,
                deliverables=(artifact,),
                depends_on=tuple(ms.depends_on),
                priority=2,
                labels={"roadmap_id": roadmap.roadmap_id, "milestone_id": ms.milestone_id},
            )
        )
    return create_project_plan(
        board,
        project_id=project_id,
        title=roadmap.title,
        reason=f"Roadmap {roadmap.roadmap_id}: {roadmap.description or roadmap.title}"[:900],
        steps=steps,
        owner=owner,
        plan_key=roadmap.roadmap_id,
        auto_run=auto_run,
    )
