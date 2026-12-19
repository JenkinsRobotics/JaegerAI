"""Slice 4: Objective planner on TaskBoard DAG, permission-tier auto-execution gate, and single status roll-up.

Provides:
- PermissionTier & PermissionTierGate: cleared tiers (default: read_only, local_safe)
  run without prompts; higher tiers stop for owner approval (needs_person); hardware/actuation
  steps are ALWAYS routed to zero-side-effect simulation first (never physical actuator drivers).
- plan_objective: splits an objective into a validated DAG of 1..15 background steps with
  dependencies, permission-tier classification, gate decisions, and a DryRunReport preview.
- enqueue_objective & apply_objective_gate: in plan mode returns the plan preview only
  without mutating the board; in agent mode enqueues the DAG on TaskBoard, respects
  emergency stop (estop_active), holds unapproved steps in needs_person, and simulates
  hardware steps via DryRunSimulator.
- build_objective_rollup & list_objective_rollups: produces one single clean status roll-up
  listing done, simulated, waiting, working, needs_approval, and failed jobs for each objective.
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence

from .dry_run import DryRunReport, DryRunSimulator
from .task_board import BOARD_TERMINAL_STATES, BoardError, TaskBoard, TaskBoardItem

__all__ = [
    "DEFAULT_CLEARED_TIERS",
    "GateDecision",
    "ObjectivePlan",
    "ObjectiveStep",
    "PermissionTier",
    "PermissionTierGate",
    "apply_objective_gate",
    "build_objective_rollup",
    "classify_step_tier",
    "enqueue_objective",
    "halt_objective_on_estop",
    "list_objective_rollups",
    "plan_objective",
]


class PermissionTier(str, Enum):
    READ_ONLY = "read_only"
    LOCAL_SAFE = "local_safe"
    WORKSPACE_WRITE = "workspace_write"
    EXTERNAL_WRITE = "external_write"
    ACTUATION = "actuation"
    PRIVILEGED = "privileged"

    @classmethod
    def parse(cls, raw: str | PermissionTier | None) -> PermissionTier:
        if isinstance(raw, cls):
            return raw
        norm = str(raw or "").strip().lower().replace("-", "_").replace(" ", "_")
        for tier in cls:
            if norm == tier.value:
                return tier
        raise BoardError(
            "objective_bad_tier",
            f"Unsupported permission tier: {raw!r}. Expected one of: {', '.join(t.value for t in cls)}",
            status=400,
        )


DEFAULT_CLEARED_TIERS: frozenset[PermissionTier] = frozenset(
    {PermissionTier.READ_ONLY, PermissionTier.LOCAL_SAFE}
)

_ACTUATION_RE = re.compile(
    r"\b(actuat\w*|hardware|motor|servo|robot|droid|rover|drone|gripper|arm\s+move|physical\s+device|"
    r"move_robot|drive_motors|turn_on_relay|gpio|pan_tilt|headlight|chassis)\b",
    re.IGNORECASE,
)
_PRIVILEGED_RE = re.compile(
    r"\b(deploy|release|sudo|root|keychain|secret|credential|launchd|plist|rm\s+-rf|format\s+disk|"
    r"delete\s+prod|drop\s+table|restart\s+service|tailscale|ssh\s+config)\b",
    re.IGNORECASE,
)
_EXTERNAL_WRITE_RE = re.compile(
    r"\b(email|mail|send\s+message|slack|discord|telegram|matrix|post\s+to|publish|tweet|"
    r"git\s+push|open\s+pr|merge\s+pr|webhook|pay|purchase|checkout|charge|order|invoice|notify\s+external)\b",
    re.IGNORECASE,
)
_WORKSPACE_WRITE_RE = re.compile(
    r"\b(edit|write|patch|create\s+file|modify|refactor|implement|fix|update|add\s+route|commit|"
    r"install|delete|remove|migrate|rename)\b",
    re.IGNORECASE,
)
_LOCAL_SAFE_RE = re.compile(
    r"\b(test|pytest|vitest|lint|typecheck|tsc|build\s+check|verify|benchmark|dry[- ]run|simulate|format\s+check)\b",
    re.IGNORECASE,
)


def classify_step_tier(
    title: str,
    brief: str = "",
    action: str = "",
    *,
    explicit_tier: str | PermissionTier | None = None,
    is_hardware: bool | None = None,
) -> tuple[PermissionTier, bool]:
    """Classify a step into a PermissionTier and whether it targets hardware/actuation."""
    combined = f"{title} {brief} {action}".strip()
    hardware_detected = bool(is_hardware) or bool(_ACTUATION_RE.search(combined))

    if explicit_tier is not None and str(explicit_tier).strip():
        parsed = PermissionTier.parse(explicit_tier)
        if hardware_detected or parsed == PermissionTier.ACTUATION:
            return PermissionTier.ACTUATION, True
        return parsed, False

    if hardware_detected:
        return PermissionTier.ACTUATION, True
    if _PRIVILEGED_RE.search(combined):
        return PermissionTier.PRIVILEGED, False
    if _EXTERNAL_WRITE_RE.search(combined):
        return PermissionTier.EXTERNAL_WRITE, False
    if _WORKSPACE_WRITE_RE.search(combined):
        return PermissionTier.WORKSPACE_WRITE, False
    if _LOCAL_SAFE_RE.search(combined):
        return PermissionTier.LOCAL_SAFE, False
    return PermissionTier.READ_ONLY, False


@dataclass(frozen=True)
class GateDecision:
    step_key: str
    tier: PermissionTier
    decision: str  # auto_execute | require_approval | simulate_only
    simulation_only: bool
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "step_key": self.step_key,
            "tier": self.tier.value,
            "decision": self.decision,
            "simulation_only": self.simulation_only,
            "reason": self.reason,
        }


class PermissionTierGate:
    """Auto-execution gate over PermissionTier with mandatory simulation for hardware/actuation."""

    def __init__(self, cleared_tiers: Iterable[str | PermissionTier] | None = None) -> None:
        if cleared_tiers is None:
            parsed = set(DEFAULT_CLEARED_TIERS)
        else:
            parsed = {PermissionTier.parse(t) for t in cleared_tiers}
        # Safety invariant: physical actuation is NEVER cleared for direct auto-execution.
        parsed.discard(PermissionTier.ACTUATION)
        self.cleared_tiers: frozenset[PermissionTier] = frozenset(parsed)

    def evaluate_step(self, step: ObjectiveStep) -> GateDecision:
        if step.is_hardware or step.tier == PermissionTier.ACTUATION:
            return GateDecision(
                step_key=step.key,
                tier=PermissionTier.ACTUATION,
                decision="simulate_only",
                simulation_only=True,
                reason="Hardware/actuation step routed to simulation adapter only (physical drivers disabled).",
            )
        if step.tier in self.cleared_tiers:
            return GateDecision(
                step_key=step.key,
                tier=step.tier,
                decision="auto_execute",
                simulation_only=False,
                reason=f"Tier '{step.tier.value}' is cleared for autonomous execution.",
            )
        return GateDecision(
            step_key=step.key,
            tier=step.tier,
            decision="require_approval",
            simulation_only=False,
            reason=(
                f"Tier '{step.tier.value}' exceeds cleared tiers "
                f"({', '.join(sorted(t.value for t in self.cleared_tiers)) or 'none'}); owner approval required."
            ),
        )


@dataclass(frozen=True)
class ObjectiveStep:
    key: str
    title: str
    brief: str
    needs: tuple[str, ...] = ()
    tier: PermissionTier = PermissionTier.READ_ONLY
    for_bot: str = ""
    priority: int = 2
    is_hardware: bool = False
    action: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "title": self.title,
            "brief": self.brief,
            "needs": list(self.needs),
            "tier": self.tier.value,
            "for_bot": self.for_bot,
            "priority": self.priority,
            "is_hardware": self.is_hardware,
            "action": self.action,
        }


@dataclass(frozen=True)
class ObjectivePlan:
    objective_id: str
    title: str
    objective: str
    steps: tuple[ObjectiveStep, ...]
    decisions: tuple[GateDecision, ...]
    dry_run: DryRunReport
    cleared_tiers: tuple[str, ...] = field(default_factory=tuple)
    created_at: float = field(default_factory=time.time)

    def decision_by_key(self) -> dict[str, GateDecision]:
        return {d.step_key: d for d in self.decisions}

    def to_dict(self) -> dict[str, Any]:
        return {
            "objective_id": self.objective_id,
            "title": self.title,
            "objective": self.objective,
            "cleared_tiers": list(self.cleared_tiers),
            "created_at": self.created_at,
            "steps": [s.to_dict() for s in self.steps],
            "decisions": [d.to_dict() for d in self.decisions],
            "dry_run": self.dry_run.to_dict(),
        }


def _split_objective_text(objective: str) -> list[str]:
    text = str(objective or "").strip()
    if not text:
        return []
    raw_lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(raw_lines) > 1:
        cleaned = [re.sub(r"^(?:\d+[.)]\s+|[-*•]\s+)", "", ln).strip() for ln in raw_lines]
        cleaned = [c for c in cleaned if c]
        if cleaned:
            return cleaned[:15]
    clauses = re.split(r"\s*(?:;|\band\s+then\b|\bthen\b)\s*", text, flags=re.IGNORECASE)
    cleaned = [re.sub(r"^(?:\d+[.)]\s+|[-*•]\s+)", "", c).strip(" .") for c in clauses]
    cleaned = [c for c in cleaned if c]
    return (cleaned or [text])[:15]


def _validate_dag(steps: Sequence[ObjectiveStep]) -> None:
    by_key = {s.key: s for s in steps}
    for s in steps:
        for dep in s.needs:
            if dep not in by_key:
                raise BoardError("objective_bad_dep", f"Step '{s.key}' depends on unknown step '{dep}'.", status=400)
            if dep == s.key:
                raise BoardError("board_cycle", f"Step '{s.key}' cannot depend on itself.", status=400)

    visiting: set[str] = set()
    visited: set[str] = set()

    def _dfs(key: str) -> None:
        if key in visited:
            return
        if key in visiting:
            raise BoardError("board_cycle", f"Dependency cycle detected at step '{key}'.", status=400)
        visiting.add(key)
        for dep in by_key[key].needs:
            _dfs(dep)
        visiting.remove(key)
        visited.add(key)

    for s in steps:
        _dfs(s.key)


def plan_objective(
    objective: str,
    *,
    steps: Sequence[Mapping[str, Any]] | None = None,
    title: str = "",
    objective_id: str = "",
    cleared_tiers: Iterable[str | PermissionTier] | None = None,
    gate: PermissionTierGate | None = None,
) -> ObjectivePlan:
    """Split an objective into a validated DAG plan, evaluate permission tiers, and build a dry-run preview."""
    obj_text = " ".join(str(objective or "").split()).strip()
    if not obj_text:
        raise BoardError("objective_bad_input", "Provide an objective description.", status=400)

    obj_id = str(objective_id or "").strip() or f"obj_{uuid.uuid4().hex[:8]}"
    if not obj_id.startswith("obj_"):
        obj_id = f"obj_{obj_id}"
    obj_id = obj_id[:80]
    obj_title = (" ".join(str(title or "").split()).strip() or obj_text)[:120]

    active_gate = gate or PermissionTierGate(cleared_tiers)
    built_steps: list[ObjectiveStep] = []
    seen_keys: set[str] = set()

    if steps is not None:
        if not isinstance(steps, Sequence) or isinstance(steps, (str, bytes)) or not steps:
            raise BoardError("objective_bad_input", "Provide 1..15 steps when specifying explicit steps.", status=400)
        if len(steps) > 15:
            raise BoardError("objective_bad_input", "At most 15 steps per objective.", status=400)
        for idx, raw in enumerate(steps):
            if not isinstance(raw, Mapping):
                raise BoardError("objective_bad_input", f"Step #{idx + 1} must be an object.", status=400)
            s_key = str(raw.get("key") or f"step_{idx + 1}").strip()[:48]
            if not s_key or s_key in seen_keys:
                raise BoardError("objective_bad_input", f"Duplicate or empty step key: {s_key!r}", status=400)
            seen_keys.add(s_key)
            s_title = " ".join(str(raw.get("title") or "").split()).strip()[:140]
            if not s_title:
                raise BoardError("objective_bad_input", f"Step '{s_key}' needs a title.", status=400)
            s_brief = str(raw.get("brief") or s_title).strip()[:3000]
            s_action = str(raw.get("action") or "").strip()[:120]
            raw_needs = raw.get("needs") or ()
            if isinstance(raw_needs, str):
                s_needs = tuple(x.strip() for x in raw_needs.split(",") if x.strip())
            elif isinstance(raw_needs, Sequence):
                s_needs = tuple(str(x).strip() for x in raw_needs if str(x).strip())
            else:
                s_needs = ()
            tier, is_hw = classify_step_tier(
                s_title,
                s_brief,
                s_action,
                explicit_tier=raw.get("tier") or raw.get("permission_tier"),
                is_hardware=bool(raw.get("is_hardware")) if "is_hardware" in raw else None,
            )
            prio = max(1, min(int(raw.get("priority") or 2), 3))
            for_bot = str(raw.get("for_bot") or raw.get("for") or "").strip()[:64]
            built_steps.append(
                ObjectiveStep(
                    key=s_key,
                    title=s_title,
                    brief=s_brief,
                    needs=s_needs,
                    tier=tier,
                    for_bot=for_bot,
                    priority=prio,
                    is_hardware=is_hw,
                    action=s_action or tier.value,
                )
            )
    else:
        clauses = _split_objective_text(objective)
        if not clauses:
            raise BoardError("objective_bad_input", "Could not derive any steps from objective.", status=400)
        for idx, clause in enumerate(clauses):
            s_key = f"step_{idx + 1}"
            s_title = clause[:140]
            s_needs = (f"step_{idx}",) if idx > 0 else ()
            tier, is_hw = classify_step_tier(s_title, clause)
            built_steps.append(
                ObjectiveStep(
                    key=s_key,
                    title=s_title,
                    brief=clause[:3000],
                    needs=s_needs,
                    tier=tier,
                    priority=2,
                    is_hardware=is_hw,
                    action=tier.value,
                )
            )

    _validate_dag(built_steps)
    decisions = tuple(active_gate.evaluate_step(s) for s in built_steps)

    sim_steps = [
        {
            "id": s.key,
            "name": s.title,
            "action": f"hardware:{s.action}" if s.is_hardware else s.action or s.tier.value,
            "params": {"tier": s.tier.value, "needs": list(s.needs), "is_hardware": s.is_hardware},
        }
        for s in built_steps
    ]
    dry_run = DryRunSimulator().simulate_workflow(obj_title, sim_steps)

    return ObjectivePlan(
        objective_id=obj_id,
        title=obj_title,
        objective=obj_text,
        steps=tuple(built_steps),
        decisions=decisions,
        dry_run=dry_run,
        cleared_tiers=tuple(sorted(t.value for t in active_gate.cleared_tiers)),
    )


def apply_objective_gate(
    board: TaskBoard,
    objective_id: str,
    *,
    gate: PermissionTierGate | None = None,
    run_simulation_steps: bool = True,
) -> list[TaskBoardItem]:
    """Evaluate all ready items for objective_id under the permission-tier gate."""
    active_gate = gate or PermissionTierGate()
    simulator = DryRunSimulator()
    mutated: list[TaskBoardItem] = []

    for _ in range(16):
        progressed = False
        items = board.list_items(goal_id=objective_id, limit=200)
        for item in items:
            if item.state != "ready":
                continue
            if "[Owner answered]:" in (item.brief or ""):
                continue
            raw_tier = (item.labels or {}).get("permission_tier") or ""
            is_hw = str((item.labels or {}).get("simulation_only") or "").lower() == "true"
            step = ObjectiveStep(
                key=(item.labels or {}).get("step_key") or item.item_id,
                title=item.title,
                brief=item.brief,
                tier=PermissionTier.parse(raw_tier) if raw_tier else classify_step_tier(item.title, item.brief)[0],
                is_hardware=is_hw,
                action=raw_tier or "step",
            )
            decision = active_gate.evaluate_step(step)
            if decision.decision == "auto_execute":
                continue
            if decision.decision == "require_approval":
                board.move(item.item_id, "take", actor_kind="dispatcher", bot_id="permission_gate")
                updated = board.move(
                    item.item_id,
                    "ask",
                    actor_kind="dispatcher",
                    text=f"Approval required ({decision.tier.value}): {item.title}. {decision.reason}",
                )
                mutated.append(updated)
                progressed = True
            elif decision.decision == "simulate_only" and run_simulation_steps:
                sim_report = simulator.simulate_workflow(
                    item.title,
                    [
                        {
                            "id": step.key,
                            "name": item.title,
                            "action": f"hardware:{step.action}",
                            "params": {"objective_id": objective_id, "item_id": item.item_id, "simulation_only": True},
                        }
                    ],
                )
                sim = sim_report.steps[0]
                board.move(item.item_id, "take", actor_kind="dispatcher", bot_id="simulation_adapter")
                updated = board.move(
                    item.item_id,
                    "done",
                    actor_kind="dispatcher",
                    text=f"[SIMULATION ONLY] {sim.reason} (no physical actuator invoked)",
                    verification={
                        "status": "simulated",
                        "simulation_only": True,
                        "hardware_driver_called": False,
                        "simulated_step_id": sim.step_id,
                    },
                )
                mutated.append(updated)
                progressed = True
        if not progressed:
            break
    return mutated


def enqueue_objective(
    board: TaskBoard,
    plan: ObjectivePlan,
    *,
    mode: str = "agent",
    gate: PermissionTierGate | None = None,
    estop_active: bool = False,
    created_by: str = "owner",
    run_simulation_steps: bool = True,
) -> dict[str, Any]:
    """Enqueue an ObjectivePlan onto TaskBoard respecting mode, estop, and permission-tier gate."""
    norm_mode = str(mode or "agent").strip().lower()
    if norm_mode == "build":
        norm_mode = "agent"
    if norm_mode == "chat":
        raise BoardError(
            "mode_disallowed",
            "Chat mode is conversation-only and cannot plan or execute background jobs; switch to Plan or Agent mode.",
            status=409,
        )
    if norm_mode not in ("plan", "agent"):
        raise BoardError("mode_invalid", f"Unsupported mode {mode!r}; expected 'plan' or 'agent'.", status=400)

    if norm_mode == "plan":
        return {
            "ok": True,
            "mode": "plan",
            "enqueued": False,
            "objective_id": plan.objective_id,
            "plan": plan.to_dict(),
            "items": [],
            "rollup": None,
        }

    if estop_active:
        raise BoardError(
            "estop_active",
            "Emergency stop is active; objective dispatch is halted.",
            status=409,
        )

    decisions = plan.decision_by_key()
    specs: list[dict[str, Any]] = []
    for step in plan.steps:
        dec = decisions[step.key]
        specs.append(
            {
                "key": step.key,
                "title": step.title,
                "brief": step.brief,
                "needs": list(step.needs),
                "for_bot": step.for_bot,
                "priority": step.priority,
                "goal_id": plan.objective_id,
                "labels": {
                    "objective_title": plan.title[:80],
                    "step_key": step.key[:48],
                    "permission_tier": dec.tier.value,
                    "gate_decision": dec.decision,
                    "simulation_only": "true" if dec.simulation_only else "false",
                },
            }
        )

    board.add_batch(specs, created_by=created_by)
    active_gate = gate or PermissionTierGate(plan.cleared_tiers)
    apply_objective_gate(
        board,
        plan.objective_id,
        gate=active_gate,
        run_simulation_steps=run_simulation_steps,
    )
    current_items = board.list_items(goal_id=plan.objective_id, limit=200)
    rollup = build_objective_rollup(board, plan.objective_id, title=plan.title)
    return {
        "ok": True,
        "mode": "agent",
        "enqueued": True,
        "objective_id": plan.objective_id,
        "plan": plan.to_dict(),
        "items": [it.to_dict() for it in current_items],
        "rollup": rollup,
    }


def halt_objective_on_estop(
    board: TaskBoard,
    objective_id: str,
    *,
    reason: str = "Emergency stop engaged",
) -> dict[str, Any]:
    """Halt any running (working) jobs for objective_id when E-Stop is engaged."""
    halted_ids: list[str] = []
    items = board.list_items(goal_id=objective_id, limit=200)
    for item in items:
        if item.state == "working":
            board.move(
                item.item_id,
                "failed",
                actor_kind="owner",
                text=f"[ESTOP] {reason}",
                verification={"status": "halted_by_estop", "reason": reason},
            )
            halted_ids.append(item.item_id)
    rollup = build_objective_rollup(board, objective_id)
    return {"ok": True, "objective_id": objective_id, "halted_ids": halted_ids, "rollup": rollup}


def _rollup_from_items(objective_id: str, items: Sequence[TaskBoardItem], *, title: str = "") -> dict[str, Any]:  # health: allow JH008 -- merged from master Slice 4 objective planner
    counts = {
        "total": len(items),
        "done": 0,
        "simulated": 0,
        "working": 0,
        "ready": 0,
        "waiting": 0,
        "needs_approval": 0,
        "for_review": 0,
        "failed": 0,
        "cancelled": 0,
    }
    resolved_title = title
    jobs: list[dict[str, Any]] = []
    updated_at = 0.0

    for it in items:
        labels = it.labels or {}
        if not resolved_title and labels.get("objective_title"):
            resolved_title = str(labels["objective_title"])
        updated_at = max(updated_at, float(it.updated_at or 0.0))
        is_sim = (
            str(labels.get("simulation_only") or "").lower() == "true"
            or (isinstance(it.verification, Mapping) and bool(it.verification.get("simulation_only")))
        )
        if it.state == "done":
            counts["done"] += 1
            if is_sim:
                counts["simulated"] += 1
        elif it.state == "working":
            counts["working"] += 1
        elif it.state == "ready":
            counts["ready"] += 1
        elif it.state == "waiting":
            counts["waiting"] += 1
        elif it.state == "needs_person":
            counts["needs_approval"] += 1
        elif it.state == "for_review":
            counts["for_review"] += 1
        elif it.state == "failed":
            counts["failed"] += 1
        elif it.state == "cancelled":
            counts["cancelled"] += 1

        jobs.append(
            {
                "item_id": it.item_id,
                "step_key": labels.get("step_key") or it.item_id,
                "title": it.title,
                "state": it.state,
                "ledger_status": it.ledger_status,
                "permission_tier": labels.get("permission_tier") or "read_only",
                "gate_decision": labels.get("gate_decision") or "auto_execute",
                "simulation_only": is_sim,
                "needs": list(it.needs),
                "question": it.question,
                "result": it.result,
            }
        )

    all_settled = bool(items) and all(it.state in BOARD_TERMINAL_STATES for it in items)
    if not items:
        status = "empty"
    elif all_settled:
        if counts["failed"] > 0:
            status = "failed"
        elif counts["cancelled"] == counts["total"]:
            status = "cancelled"
        else:
            status = "completed"
    elif counts["needs_approval"] > 0 and counts["working"] == 0 and counts["ready"] == 0:
        status = "waiting_approval"
    else:
        status = "running"

    display_title = resolved_title or objective_id
    done_part = f"{counts['done']} done" + (f" ({counts['simulated']} simulated)" if counts["simulated"] else "")
    waiting_total = counts["waiting"] + counts["ready"]
    summary = (
        f"Objective '{display_title}' ({objective_id}): {status} — "
        f"{done_part}, {counts['working']} working, {waiting_total} waiting, "
        f"{counts['needs_approval']} needs approval, {counts['failed']} failed."
    )

    return {
        "objective_id": objective_id,
        "title": display_title,
        "status": status,
        "all_settled": all_settled,
        "updated_at": updated_at,
        "counts": counts,
        "summary": summary,
        "jobs": jobs,
    }


def build_objective_rollup(board: TaskBoard, objective_id: str, *, title: str = "") -> dict[str, Any]:
    """Build one single clean status roll-up for objective_id."""
    items = board.list_items(goal_id=objective_id, limit=200)
    return _rollup_from_items(objective_id, items, title=title)


def list_objective_rollups(board: TaskBoard, *, limit: int = 50) -> list[dict[str, Any]]:
    """List single-status roll-ups for all obj_* objectives on board."""
    all_items = board.list_items(limit=500)
    grouped: dict[str, list[TaskBoardItem]] = {}
    for it in all_items:
        gid = str(it.goal_id or "").strip()
        if gid.startswith("obj_"):
            grouped.setdefault(gid, []).append(it)
    rollups = [_rollup_from_items(gid, items) for gid, items in grouped.items()]
    rollups.sort(key=lambda r: float(r.get("updated_at") or 0.0), reverse=True)
    return rollups[: max(1, min(int(limit), 200))]
