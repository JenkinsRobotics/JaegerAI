"""Pure DAG validation, critical path, schedule drift detection, and re-planning helpers."""

from __future__ import annotations

import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

SECONDS_PER_DAY = 86_400.0

MILESTONE_STATUSES: frozenset[str] = frozenset(
    {"planned", "in_progress", "blocked", "completed", "slipped", "cancelled"}
)
MILESTONE_TERMINAL: frozenset[str] = frozenset({"completed", "cancelled"})
ROADMAP_STATUSES: frozenset[str] = frozenset({"draft", "active", "at_risk", "completed", "archived"})


class RoadmapError(ValueError):
    """Structured error raised on invalid roadmap/milestone mutations or DAG cycles."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Milestone:
    milestone_id: str
    roadmap_id: str
    title: str
    description: str
    owner: str
    status: str
    target_start_at: float
    target_due_at: float
    actual_start_at: float | None = None
    actual_completed_at: float | None = None
    depends_on: tuple[str, ...] = ()
    objective_ids: tuple[str, ...] = ()
    progress_pct: float = 0.0
    priority: int = 2
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Roadmap:
    roadmap_id: str
    title: str
    horizon: str
    description: str
    status: str
    start_at: float
    end_at: float
    milestones: tuple[Milestone, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {**asdict(self), "milestones": [m.to_dict() for m in self.milestones]}


@dataclass(frozen=True)
class ScheduleDriftItem:
    milestone_id: str
    title: str
    severity: str
    expected_progress_pct: float
    actual_progress_pct: float
    progress_gap_pct: float
    slip_days: float
    blocking_dependencies: tuple[str, ...] = ()
    downstream_impacted: tuple[str, ...] = ()
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ReplanRecommendation:
    action: str
    priority: int
    milestone_ids: tuple[str, ...]
    rationale: str
    suggested_shift_days: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DriftReport:
    roadmap_id: str
    evaluated_at: float
    overall_health: str
    critical_path: tuple[str, ...]
    max_slip_days: float
    drifting_milestones: tuple[ScheduleDriftItem, ...]
    recommendations: tuple[ReplanRecommendation, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "roadmap_id": self.roadmap_id,
            "evaluated_at": self.evaluated_at,
            "overall_health": self.overall_health,
            "critical_path": list(self.critical_path),
            "max_slip_days": self.max_slip_days,
            "drifting_milestones": [d.to_dict() for d in self.drifting_milestones],
            "recommendations": [r.to_dict() for r in self.recommendations],
        }


def validate_milestone_dag(dep_map: Mapping[str, Sequence[str]]) -> None:
    for mid, deps in dep_map.items():
        for dep in deps:
            if dep == mid:
                raise RoadmapError("roadmap_cycle", f"Milestone '{mid}' cannot depend on itself.")
            if dep not in dep_map:
                raise RoadmapError("unknown_dependency", f"Milestone '{mid}' depends on unknown milestone '{dep}'.")

    visiting: set[str] = set()
    visited: set[str] = set()

    def _dfs(node: str) -> None:
        if node in visited:
            return
        if node in visiting:
            raise RoadmapError("roadmap_cycle", f"Dependency cycle detected at milestone '{node}'.")
        visiting.add(node)
        for dep in dep_map[node]:
            _dfs(dep)
        visiting.remove(node)
        visited.add(node)

    for mid in dep_map:
        _dfs(mid)


def build_children_map(milestones: Sequence[Milestone]) -> dict[str, list[str]]:
    children: dict[str, list[str]] = {m.milestone_id: [] for m in milestones}
    for m in milestones:
        for dep in m.depends_on:
            children[dep].append(m.milestone_id)
    return children


def downstream_dependents(target_id: str, children_map: Mapping[str, list[str]]) -> tuple[str, ...]:
    seen: list[str] = []
    stack = list(children_map.get(target_id, ()))
    while stack:
        cur = stack.pop(0)
        if cur in seen:
            continue
        seen.append(cur)
        stack.extend(children_map.get(cur, ()))
    return tuple(seen)


def compute_topological_order(milestones: Sequence[Milestone]) -> list[Milestone]:
    by_id = {m.milestone_id: m for m in milestones}
    indegree = {m.milestone_id: len(m.depends_on) for m in milestones}
    children = build_children_map(milestones)
    ready = sorted((mid for mid, deg in indegree.items() if deg == 0), key=lambda k: (by_id[k].target_start_at, k))
    ordered: list[Milestone] = []
    while ready:
        cur = ready.pop(0)
        ordered.append(by_id[cur])
        for nxt in children[cur]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
                ready.sort(key=lambda k: (by_id[k].target_start_at, k))
    return ordered


def compute_critical_path(milestones: Sequence[Milestone]) -> list[str]:
    ordered = compute_topological_order(milestones)
    if not ordered:
        return []
    best_len: dict[str, float] = {}
    best_prev: dict[str, str | None] = {}
    for m in ordered:
        dur = max(SECONDS_PER_DAY, m.target_due_at - m.target_start_at)
        if not m.depends_on:
            best_len[m.milestone_id], best_prev[m.milestone_id] = dur, None
        else:
            prev_id = max(m.depends_on, key=lambda d: best_len.get(d, 0.0))
            best_len[m.milestone_id] = best_len.get(prev_id, 0.0) + dur
            best_prev[m.milestone_id] = prev_id
    path: list[str] = []
    cur: str | None = max(best_len, key=lambda k: best_len[k])
    while cur is not None:
        path.append(cur)
        cur = best_prev[cur]
    path.reverse()
    return path


def _eval_milestone_drift(
    m: Milestone,
    *,
    ts: float,
    minor_gap_pct: float,
    major_gap_pct: float,
    by_id: Mapping[str, Milestone],
    children: Mapping[str, list[str]],
) -> ScheduleDriftItem | None:
    duration = max(1.0, m.target_due_at - m.target_start_at)
    expected = 0.0 if ts <= m.target_start_at else (100.0 if ts >= m.target_due_at else round(((ts - m.target_start_at) / duration) * 100.0, 2))
    gap = round(max(0.0, expected - m.progress_pct), 2)
    blockers = tuple(
        d for d in m.depends_on
        if by_id[d].status != "completed" and (ts >= by_id[d].target_due_at or by_id[d].status in ("blocked", "slipped"))
    )
    downstream = downstream_dependents(m.milestone_id, children)

    if ts > m.target_due_at:
        slip = round((ts - m.target_due_at) / SECONDS_PER_DAY, 2)
        return ScheduleDriftItem(
            m.milestone_id, m.title, "overdue", 100.0, m.progress_pct, gap, slip,
            blockers, downstream, f"Past due by {slip:.1f}d at {m.progress_pct:.0f}% completion.",
        )
    if blockers:
        dep_slip = round(max(max(0.0, (ts - by_id[d].target_due_at) / SECONDS_PER_DAY) for d in blockers), 2)
        return ScheduleDriftItem(
            m.milestone_id, m.title, "blocked_chain", expected, m.progress_pct, gap, dep_slip,
            blockers, downstream, f"Blocked by unfinished upstream dependencies: {', '.join(blockers)}.",
        )
    if gap >= major_gap_pct:
        proj = round(((gap / 100.0) * duration) / SECONDS_PER_DAY, 2)
        return ScheduleDriftItem(
            m.milestone_id, m.title, "major_drift", expected, m.progress_pct, gap, proj,
            (), downstream, f"Behind linear schedule by {gap:.1f}% (projected slip ~{proj:.1f}d).",
        )
    if gap >= minor_gap_pct or m.status in ("blocked", "slipped"):
        proj = round(((gap / 100.0) * duration) / SECONDS_PER_DAY, 2)
        return ScheduleDriftItem(
            m.milestone_id, m.title, "minor_drift", expected, m.progress_pct, gap, proj,
            (), downstream, f"Tracking {gap:.1f}% behind pace (status={m.status}).",
        )
    return None


def analyze_roadmap_drift(
    rm: Roadmap,
    *,
    now: float | None = None,
    minor_gap_pct: float = 15.0,
    major_gap_pct: float = 35.0,
) -> DriftReport:
    """Compute schedule drift and actionable re-planning recommendations for a Roadmap."""
    ts = float(now if now is not None else time.time())
    crit = tuple(compute_critical_path(rm.milestones))
    crit_set = set(crit)
    by_id = {m.milestone_id: m for m in rm.milestones}
    children = build_children_map(rm.milestones)

    drifts: list[ScheduleDriftItem] = []
    for m in rm.milestones:
        if m.status in MILESTONE_TERMINAL:
            continue
        item = _eval_milestone_drift(
            m, ts=ts, minor_gap_pct=minor_gap_pct, major_gap_pct=major_gap_pct, by_id=by_id, children=children
        )
        if item is not None:
            drifts.append(item)

    recs: list[ReplanRecommendation] = []
    for item in drifts:
        m = by_id[item.milestone_id]
        if item.blocking_dependencies:
            recs.append(ReplanRecommendation(
                "unblock_dependency", 1, item.blocking_dependencies + (item.milestone_id,),
                f"Resolve stalled upstream milestones ({', '.join(item.blocking_dependencies)}) before '{m.title}' misses its window.",
                item.slip_days,
            ))
        if item.downstream_impacted and item.slip_days > 0:
            shift = max(1.0, round(item.slip_days, 1))
            recs.append(ReplanRecommendation(
                "shift_target_dates", 1 if item.milestone_id in crit_set else 2,
                (item.milestone_id,) + item.downstream_impacted,
                f"Cascade a +{shift:.1f}d date shift from '{m.title}' across {len(item.downstream_impacted)} dependent milestone(s).",
                shift,
            ))
        if item.milestone_id in crit_set and item.severity in ("overdue", "major_drift"):
            recs.append(ReplanRecommendation(
                "accelerate_critical_path", 1, (item.milestone_id,),
                f"'{m.title}' is on the roadmap critical path; focus capacity or break into narrower 1-15 step ObjectivePlans.",
                item.slip_days,
            ))
        if item.progress_gap_pct >= 35.0 or len(m.objective_ids) > 1:
            recs.append(ReplanRecommendation(
                "split_objective", 2, (item.milestone_id,),
                f"Decompose '{m.title}' into narrower 1-15 step ObjectivePlans to retire schedule risk.",
            ))
        if m.priority >= 3 and item.slip_days > 0 and rm.end_at - m.target_due_at < 14 * SECONDS_PER_DAY:
            recs.append(ReplanRecommendation(
                "descope_or_defer", 3, (item.milestone_id,),
                f"Low-priority milestone '{m.title}' is slipping near the roadmap horizon; defer to the next cycle.",
                item.slip_days,
            ))
    recs.sort(key=lambda r: (r.priority, r.action, r.milestone_ids))

    max_slip = round(max((d.slip_days for d in drifts), default=0.0), 2)
    if rm.milestones and all(m.status in MILESTONE_TERMINAL for m in rm.milestones):
        health = "completed"
    elif any(d.severity in ("overdue", "major_drift") for d in drifts):
        health = "off_track"
    elif drifts:
        health = "at_risk"
    else:
        health = "on_track"

    return DriftReport(rm.roadmap_id, ts, health, crit, max_slip, tuple(drifts), tuple(recs))
