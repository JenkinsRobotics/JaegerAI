"""Aggregate the Live Work snapshot from injected read-only sources."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from .plan_artifacts import PlanArtifactView, artifact_views_for_live_work
from .plan_supervision import (
    AgentProgressView,
    PlanSupervisionView,
    build_agent_progress,
    supervision_view_from_mapping,
)
from .step_run_links import resolve_run_link

from jaeger_contracts.live_work import (
    LIVE_WORK_SCHEMA,
    LiveWorkSnapshot,
    WorkHealthSummary,
    WorkModuleHealth,
    WorkPlan,
    WorkReceipt,
    WorkRun,
    WorkStep,
    WorkToolCall,
    map_status_health,
)


@dataclass(frozen=True)
class LiveWorkSources:
    module_statuses: Callable[[], Sequence[Any] | None]
    active_runs: Callable[[], Sequence[Mapping[str, Any]]]
    subagents: Callable[[], Sequence[Mapping[str, Any]]]
    open_tools: Callable[[str], Sequence[Mapping[str, Any]]]
    plans: Callable[[str | None], Sequence[Mapping[str, Any]]]
    receipts: Callable[[int], Sequence[Mapping[str, Any]]]
    latest_seq: Callable[[], int]
    run_links: Callable[[], Mapping[str, Mapping[str, Any]]] | None = None
    plan_artifacts: Callable[[str], Sequence[Mapping[str, Any]] | Mapping[str, Mapping[str, Any]]] | None = None
    plan_supervision: Callable[[str], Mapping[str, Any] | None] | None = None


@dataclass(frozen=True)
class EnrichedWorkPlan(WorkPlan):
    """WorkPlan extended with reviewable Antigravity-style artifacts and supervision state."""

    artifacts: tuple[PlanArtifactView, ...] = ()
    supervision: PlanSupervisionView | None = None

    def to_dict(self) -> dict[str, Any]:
        base = super().to_dict()
        base["artifacts"] = [a.to_dict() for a in self.artifacts]
        if self.supervision is not None:
            base["supervision"] = self.supervision.to_dict()
        return base


@dataclass(frozen=True)
class EnrichedLiveWorkSnapshot(LiveWorkSnapshot):
    """LiveWorkSnapshot extended with explicit per-agent progress."""

    agents: tuple[AgentProgressView, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        base = super().to_dict()
        base["agents"] = [a.to_dict() for a in self.agents]
        return base


def _text(value: Any) -> str:
    return str(value or "").strip()


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if hasattr(value, "to_dict"):
        raw = value.to_dict()
        if isinstance(raw, Mapping):
            return raw
    return {}


def _enum_text(value: Any) -> str:
    if hasattr(value, "value"):
        return str(value.value)
    return str(value or "")


def tool_file(payload: Mapping[str, Any]) -> str:
    args = payload.get("arguments") if isinstance(payload.get("arguments"), Mapping) else {}
    for key in ("path", "file_path", "target"):
        found = _text(args.get(key) or payload.get(key))
        if found:
            return found
    change = payload.get("file_change")
    if isinstance(change, Mapping):
        return _text(change.get("path"))
    return _text(payload.get("file"))


def tool_from_mapping(payload: Mapping[str, Any]) -> WorkToolCall:
    fraction = payload.get("fraction")
    return WorkToolCall(
        call_id=_text(payload.get("call_id")),
        tool=_text(payload.get("tool") or payload.get("tool_name")),
        file=tool_file(payload),
        summary=_text(payload.get("summary") or payload.get("tool") or payload.get("tool_name")),
        started_at=_float(payload.get("started_at")),
        progress=_text(payload.get("progress") or payload.get("message")),
        fraction=None if fraction is None else _float(fraction),
    )


def build_work_health_summary(raw: Sequence[Any] | None) -> WorkHealthSummary:
    if raw is None:
        return WorkHealthSummary(False, 0, 0, 0, 0, 0, (), 0)
    modules: list[WorkModuleHealth] = []
    counts = {"up": 0, "degraded": 0, "down": 0, "off": 0, "unknown": 0}
    defects = 0
    for item in raw:
        row = _mapping(item)
        status_health = _enum_text(row.get("health") or getattr(item, "health", "unknown")).lower() or "unknown"
        health = map_status_health(status_health)
        reasons = row.get("reasons") or getattr(item, "reasons", ()) or ()
        degraded_by = row.get("degraded_by") or getattr(item, "degraded_by", ()) or ()
        open_defects = tuple(_text(x) for x in (*tuple(reasons), *tuple(degraded_by)) if _text(x))
        last = row.get("last_evidence_at", getattr(item, "last_evidence_at", None))
        modules.append(
            WorkModuleHealth(
                module=_text(row.get("module") or getattr(item, "module", "")),
                health=health,
                status_health=status_health,
                maturity=_enum_text(row.get("maturity") or getattr(item, "maturity", "")),
                open_defects=open_defects,
                last_evidence_at=None if last is None else _float(last),
            )
        )
        counts[health] += 1
        defects += len(open_defects)
    return WorkHealthSummary(
        enabled=True,
        up=counts["up"],
        degraded=counts["degraded"],
        down=counts["down"],
        off=counts["off"],
        unknown=counts["unknown"],
        modules=tuple(modules),
        open_defect_count=defects,
    )


def _health(sources: LiveWorkSources) -> WorkHealthSummary:
    return build_work_health_summary(sources.module_statuses())


def _current_tool(sources: LiveWorkSources, session_id: str) -> WorkToolCall | None:
    if not session_id:
        return None
    opened = list(sources.open_tools(session_id) or ())
    if not opened:
        return None
    return tool_from_mapping(_mapping(opened[-1]))


def _runs(sources: LiveWorkSources) -> tuple[WorkRun, ...]:
    links = sources.run_links() if sources.run_links is not None else None
    runs: list[WorkRun] = []
    for item in sources.active_runs() or ():
        row = _mapping(item)
        run_id = _text(row.get("request_id") or row.get("run_id"))
        session_id = _text(row.get("session_id"))
        status = _text(row.get("status")) or "running"
        if status not in ("running", "waiting_approval", "queued"):
            status = "running"
        linked_plan, linked_step = resolve_run_link(run_id, links)
        runs.append(
            WorkRun(
                run_id=run_id,
                kind="turn",
                agent=_text(row.get("agent")) or "jaeger",
                session_id=session_id,
                generation=int(row.get("generation") or 0),
                status=status,  # type: ignore[arg-type]
                task=_text(row.get("task") or row.get("prompt")),
                plan_id=_text(row.get("plan_id")) or linked_plan,
                step_id=_text(row.get("step_id")) or linked_step,
                current_tool=_current_tool(sources, session_id),
                started_at=_float(row.get("started_at")),
            )
        )
    for item in sources.subagents() or ():
        row = _mapping(item)
        status_raw = _text(row.get("status")) or "running"
        if status_raw not in ("running", "waiting_approval", "queued"):
            continue
        run_id = _text(row.get("agent_id") or row.get("run_id"))
        session_id = _text(row.get("session_id"))
        linked_plan, linked_step = resolve_run_link(run_id, links)
        runs.append(
            WorkRun(
                run_id=run_id,
                kind="subagent",
                agent=_text(row.get("owner_agent") or row.get("role") or row.get("title") or row.get("agent_id")),
                session_id=session_id,
                generation=int(row.get("generation") or 0),
                status=status_raw,  # type: ignore[arg-type]
                task=_text(row.get("task") or row.get("title")),
                plan_id=_text(row.get("plan_id") or row.get("goal_id")) or linked_plan,
                step_id=_text(row.get("step_id")) or linked_step,
                current_tool=_current_tool(sources, session_id) or _current_tool(sources, run_id),
                started_at=_float(row.get("started_at")),
            )
        )
    return tuple(runs)


def _verification(step: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    detail = step.get("verification") if isinstance(step.get("verification"), Mapping) else {}
    detail = dict(detail)
    live = step.get("live_deliverable_check")
    if isinstance(live, Mapping):
        detail = {**detail, "live_deliverable_check": dict(live)}
    state = _text(step.get("state"))
    status = _text(detail.get("status")).lower()
    live_ok = live.get("ok") if isinstance(live, Mapping) else None
    if status == "verified" or live_ok is True:
        return "verified", detail
    if state == "failed" or live_ok is False or status in ("failed", "fail"):
        return "failed", detail
    if state == "done":
        return "pending", detail
    return "unverified", detail


def _step(plan_id: str, project_id: str, raw: Mapping[str, Any]) -> WorkStep:
    labels = raw.get("labels") if isinstance(raw.get("labels"), Mapping) else {}
    completion = raw.get("completion") if isinstance(raw.get("completion"), Mapping) else {}
    deliverables = raw.get("deliverables")
    if not isinstance(deliverables, (list, tuple)):
        deliverables = completion.get("artifacts") or ()
    verification, detail = _verification(raw)
    state = _text(raw.get("state"))
    owner = _text(labels.get("step_owner") or raw.get("owner") or raw.get("for_bot"))
    return WorkStep(
        step_id=_text(raw.get("item_id") or raw.get("step_id")),
        plan_id=plan_id,
        project_id=_text(labels.get("project_id") or raw.get("project_id") or project_id),
        key=_text(labels.get("step_key") or raw.get("key") or raw.get("task_key")),
        title=_text(raw.get("title")),
        state=state,
        owner=owner,
        holder=_text(raw.get("holder")),
        deliverables=tuple(_text(x) for x in deliverables if _text(x)),
        verification=verification,  # type: ignore[arg-type]
        verification_detail=detail,
        result=_text(raw.get("result")),
        active=state == "working",
        updated_at=_float(raw.get("updated_at")),
    )


def _plans(sources: LiveWorkSources, project_id: str | None) -> tuple[WorkPlan, ...]:
    plans: list[WorkPlan] = []
    for item in sources.plans(project_id) or ():
        row = _mapping(item)
        plan_id = _text(row.get("plan_id") or row.get("id"))
        source = row.get("source") if isinstance(row.get("source"), Mapping) else {}
        pid = _text(row.get("project_id") or source.get("project_id"))
        steps = tuple(
            _step(plan_id, pid, _mapping(step))
            for step in (row.get("steps") or ())
            if isinstance(step, Mapping) or hasattr(step, "to_dict")
        )
        done = sum(1 for step in steps if step.state == "done")
        verified = sum(1 for step in steps if step.verification == "verified")
        raw_arts = sources.plan_artifacts(plan_id) if sources.plan_artifacts is not None else row.get("artifacts")
        step_dicts = tuple(s.to_dict() for s in steps)
        artifacts = artifact_views_for_live_work(raw_arts, plan_id=plan_id, steps=step_dicts)
        raw_sup = sources.plan_supervision(plan_id) if sources.plan_supervision is not None else row.get("supervision")
        supervision = supervision_view_from_mapping(raw_sup if isinstance(raw_sup, Mapping) else None)
        plans.append(
            EnrichedWorkPlan(
                plan_id=plan_id,
                project_id=pid,
                title=_text(row.get("title")),
                state=_text(row.get("state")),
                steps=steps,
                done=int(row.get("done") if row.get("done") is not None else done),
                verified=int(row.get("verified") if row.get("verified") is not None else verified),
                total=int(row.get("total") if row.get("total") is not None else len(steps)),
                artifacts=artifacts,
                supervision=supervision,
            )
        )
    return tuple(plans)


def _receipts(sources: LiveWorkSources, limit: int) -> tuple[WorkReceipt, ...]:
    capped = max(1, min(int(limit), 50))
    rows: list[WorkReceipt] = []
    for item in sources.receipts(capped) or ():
        row = _mapping(item)
        kind = _text(row.get("kind")) or "step_verify"
        outcome = _text(row.get("outcome")).lower()
        if outcome not in ("pass", "fail"):
            outcome = "fail"
        checks = row.get("checks") if isinstance(row.get("checks"), (list, tuple)) else ()
        rows.append(
            WorkReceipt(
                receipt_id=_text(row.get("receipt_id")),
                kind=kind,  # type: ignore[arg-type]
                subject=_text(row.get("subject")),
                outcome=outcome,  # type: ignore[arg-type]
                verifier=_text(row.get("verifier")),
                checks=tuple(dict(c) for c in checks if isinstance(c, Mapping)),
                recorded_at=_float(row.get("recorded_at")),
            )
        )
    rows.sort(key=lambda item: item.recorded_at, reverse=True)
    return tuple(rows[:capped])


def build_live_work_snapshot(
    sources: LiveWorkSources,
    *,
    project_id: str | None = None,
    receipts_limit: int = 20,
) -> LiveWorkSnapshot:
    """Read cursor first, then sources, so changes during the read replay after it."""
    cursor = int(sources.latest_seq())
    health = _health(sources)
    runs = _runs(sources)
    plans = _plans(sources, project_id)
    receipts = _receipts(sources, receipts_limit)
    agents = build_agent_progress(runs, plans)
    return EnrichedLiveWorkSnapshot(
        schema=LIVE_WORK_SCHEMA,
        cursor=cursor,
        generated_at=time.time(),
        health=health,
        runs=runs,
        plans=plans,
        receipts=receipts,
        agents=agents,
    )


__all__ = [
    "AgentProgressView",
    "EnrichedLiveWorkSnapshot",
    "EnrichedWorkPlan",
    "LiveWorkSources",
    "PlanArtifactView",
    "PlanSupervisionView",
    "build_live_work_snapshot",
    "tool_file",
    "tool_from_mapping",
]
