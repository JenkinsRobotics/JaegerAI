"""Recurring multi-step workflow miner for draft Gateway Routine proposals.

Analyzes historical session/task tool-call sequences and timestamps to discover
repeated multi-step workflows (>= N distinct sessions) and infer a standard
5-field cron schedule with confidence and session provenance.

Strictly stdlib-only: zero upward imports so `jaeger-cognition` remains cleanly
layered. All emitted routines are drafts (`enabled: False`, `requires_owner_approval: True`).
"""

from __future__ import annotations

import hashlib
import logging
import math
import statistics
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, tzinfo
from typing import Any

logger = logging.getLogger(__name__)

_CRON_DOW_NAMES: dict[int, str] = {
    0: "Sun",
    1: "Mon",
    2: "Tue",
    3: "Wed",
    4: "Thu",
    5: "Fri",
    6: "Sat",
}


def _parse_timestamp(raw: Any) -> float:
    if raw is None or raw == "":
        return 0.0
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip()
    try:
        return float(text)
    except ValueError:
        logger.debug("Timestamp %r is not numeric; trying ISO-8601 parse", text, exc_info=True)
    try:
        iso = text[:-1] + "+00:00" if text.endswith("Z") else text
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.timestamp()
    except ValueError:
        logger.debug("Unparseable timestamp %r; defaulting to 0.0", text, exc_info=True)
        return 0.0


def _cron_dow(dt: datetime) -> int:
    """Convert Python weekday (Mon=0..Sun=6) to standard cron DOW (Sun=0..Sat=6)."""
    return (dt.weekday() + 1) % 7


def _circular_minute_stats(minutes: Sequence[int]) -> tuple[int, float]:
    """Return (circular_mean_minute_of_day, circular_std_minutes) across 0..1439."""
    if not minutes:
        return 9 * 60, 180.0
    if len(minutes) == 1:
        return int(minutes[0]) % 1440, 0.0
    two_pi = 2.0 * math.pi
    angles = [two_pi * (m % 1440) / 1440.0 for m in minutes]
    sin_mean = sum(math.sin(a) for a in angles) / len(angles)
    cos_mean = sum(math.cos(a) for a in angles) / len(angles)
    r = math.hypot(sin_mean, cos_mean)
    mean_angle = math.atan2(sin_mean, cos_mean) % two_pi
    mean_min = int(round((mean_angle / two_pi) * 1440.0)) % 1440
    # Compute shortest wrapped distance from mean for intuitive minute spread.
    diffs = [min((m - mean_min) % 1440, (mean_min - m) % 1440) for m in minutes]
    spread = math.sqrt(sum(d * d for d in diffs) / len(diffs))
    if r < 0.2:
        spread = max(spread, 240.0)
    return mean_min, spread


def infer_cron_schedule(
    timestamps: Sequence[float],
    *,
    tz: tzinfo = UTC,
) -> tuple[str, str, float]:
    """Infer `(suggested_cron, cadence_summary, schedule_consistency)` from unix timestamps."""
    valid = sorted(ts for ts in timestamps if ts > 0)
    if not valid:
        return "0 9 * * *", "recurring (no timestamps)", 0.35

    dts = [datetime.fromtimestamp(ts, tz=tz) for ts in valid]
    intervals_h = [(valid[i] - valid[i - 1]) / 3600.0 for i in range(1, len(valid))]
    med_interval_h = statistics.median(intervals_h) if intervals_h else 24.0

    # Hourly cadence check: ~40..85 min median spacing with consistent minute-of-hour.
    if len(valid) >= 3 and 0.65 <= med_interval_h <= 1.45:
        mins_of_hour = [dt.minute for dt in dts]
        med_min = int(round(statistics.median(mins_of_hour))) % 60
        spread_m = statistics.pstdev(mins_of_hour) if len(mins_of_hour) > 1 else 0.0
        if spread_m <= 15.0:
            snapped = (int(round(med_min / 5.0)) * 5) % 60 if spread_m > 2.0 else med_min
            consistency = round(math.exp(-spread_m / 30.0), 3)
            return f"{snapped} * * * *", f"hourly :{snapped:02d}", consistency

    mins_of_day = [dt.hour * 60 + dt.minute for dt in dts]
    mean_mod, spread_min = _circular_minute_stats(mins_of_day)
    if spread_min > 2.0:
        snapped_mod = (int(round(mean_mod / 5.0)) * 5) % 1440
    else:
        snapped_mod = mean_mod
    hour, minute = divmod(snapped_mod, 60)
    dows = {_cron_dow(dt) for dt in dts}
    tz_label = dts[0].tzname() or "UTC"
    time_label = f"{hour:02d}:{minute:02d} {tz_label}"
    time_consistency = math.exp(-spread_min / 90.0)

    if len(dows) == 1 and len(valid) >= 2 and med_interval_h >= 120.0:
        dow = next(iter(dows))
        cron = f"{minute} {hour} * * {dow}"
        summary = f"weekly {_CRON_DOW_NAMES[dow]} ~{time_label}"
        cadence_bonus = 1.0 if 140.0 <= med_interval_h <= 196.0 else 0.85
    elif dows and dows.issubset({1, 2, 3, 4, 5}) and len(dows) >= 2:
        cron = f"{minute} {hour} * * 1-5"
        summary = f"weekdays ~{time_label}"
        cadence_bonus = 1.0 if med_interval_h <= 48.0 else 0.8
    elif dows and dows.issubset({0, 6}) and len(valid) >= 2:
        cron = f"{minute} {hour} * * 0,6"
        summary = f"weekends ~{time_label}"
        cadence_bonus = 0.9
    elif len(valid) >= 2 and 16.0 <= med_interval_h <= 36.0:
        cron = f"{minute} {hour} * * *"
        summary = f"daily ~{time_label}"
        cadence_bonus = 1.0
    else:
        cron = f"{minute} {hour} * * *"
        summary = f"recurring ~{time_label}"
        cadence_bonus = 0.7

    return cron, summary, round(min(1.0, time_consistency * cadence_bonus), 3)


def _format_step_label(step: str) -> str:
    clean = step.split(":", 1)[0].replace("_", " ").replace("-", " ").strip()
    return clean.title() if clean else "Step"


def _derive_routine_name(steps: Sequence[str], cadence_summary: str) -> str:
    cadence_prefix = cadence_summary.split(" ", 1)[0].title() if cadence_summary else "Recurring"
    labels = [_format_step_label(s) for s in steps[:3]]
    suffix = " -> ".join(labels)
    if len(steps) > 3:
        suffix += f" (+{len(steps) - 3})"
    return f"{cadence_prefix} {suffix}"


@dataclass(slots=True)
class ToolCallEvent:
    """Single historical tool invocation within a session or task."""

    tool_name: str
    session_id: str
    timestamp: float
    args_signature: str = ""
    status: str = "ok"
    task_id: str = ""

    def step_key(self, *, include_args_signature: bool = False) -> str:
        base = self.tool_name.strip()
        if include_args_signature and self.args_signature.strip():
            return f"{base}:{self.args_signature.strip()}"
        return base

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> ToolCallEvent:
        return cls(
            tool_name=str(raw.get("tool_name") or raw.get("tool") or raw.get("name") or "").strip(),
            session_id=str(raw.get("session_id") or raw.get("session") or raw.get("task_id") or "").strip(),
            timestamp=_parse_timestamp(raw.get("timestamp") if "timestamp" in raw else raw.get("ts")),
            args_signature=str(raw.get("args_signature") or raw.get("arg_kind") or "").strip(),
            status=str(raw.get("status") or "ok").strip().lower(),
            task_id=str(raw.get("task_id") or "").strip(),
        )


@dataclass(slots=True)
class SessionToolTrace:
    """Ordered sequence of tool calls for a single historical session."""

    session_id: str
    started_at: float
    steps: list[str]
    duration_s: float = 0.0

    @classmethod
    def from_mapping(cls, raw: Mapping[str, Any]) -> SessionToolTrace:
        sid = str(raw.get("session_id") or raw.get("session") or raw.get("id") or "").strip()
        ts = _parse_timestamp(raw.get("started_at") or raw.get("timestamp") or raw.get("ts"))
        raw_steps = raw.get("steps") or raw.get("tool_calls") or raw.get("tools") or []
        steps: list[str] = []
        for item in raw_steps:
            if isinstance(item, str) and item.strip():
                steps.append(item.strip())
            elif isinstance(item, Mapping):
                name = str(item.get("tool_name") or item.get("tool") or item.get("name") or "").strip()
                if name:
                    steps.append(name)
        return cls(
            session_id=sid,
            started_at=ts,
            steps=steps,
            duration_s=float(raw.get("duration_s") or 0.0),
        )


@dataclass(slots=True)
class RoutineProposal:
    """Draft Gateway Routine proposal discovered from recurring session workflows."""

    proposal_id: str
    name: str
    suggested_cron: str
    steps: list[str]
    confidence: float
    evidence_session_ids: list[str]
    occurrence_count: int
    cadence_summary: str
    average_duration_s: float = 0.0
    draft_routine: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "name": self.name,
            "suggested_cron": self.suggested_cron,
            "steps": list(self.steps),
            "confidence": self.confidence,
            "evidence_session_ids": list(self.evidence_session_ids),
            "occurrence_count": self.occurrence_count,
            "cadence_summary": self.cadence_summary,
            "average_duration_s": self.average_duration_s,
            "draft_routine": dict(self.draft_routine),
        }


class RecurringWorkflowMiner:
    """Mines recurring multi-step tool sequences and emits draft Gateway Routine proposals."""

    def __init__(
        self,
        *,
        min_occurrences: int = 3,
        min_steps: int = 2,
        max_steps: int = 6,
        collapse_consecutive_duplicates: bool = True,
        dedupe_subsequences: bool = True,
        include_failed: bool = False,
        include_args_signature: bool = False,
        tz: tzinfo = UTC,
    ) -> None:
        self.min_occurrences = max(2, int(min_occurrences))
        self.min_steps = max(2, int(min_steps))
        self.max_steps = max(self.min_steps, int(max_steps))
        self.collapse_consecutive_duplicates = bool(collapse_consecutive_duplicates)
        self.dedupe_subsequences = bool(dedupe_subsequences)
        self.include_failed = bool(include_failed)
        self.include_args_signature = bool(include_args_signature)
        self.tz = tz

    def _collapse(self, steps: Sequence[str]) -> list[str]:
        if not self.collapse_consecutive_duplicates:
            return [s for s in steps if s]
        out: list[str] = []
        for step in steps:
            if not step:
                continue
            if not out or out[-1] != step:
                out.append(step)
        return out

    def build_traces_from_events(
        self,
        events: Iterable[ToolCallEvent | Mapping[str, Any]],
    ) -> list[SessionToolTrace]:
        """Group raw tool-call events by session into ordered `SessionToolTrace` records."""
        grouped: dict[str, list[ToolCallEvent]] = {}
        for raw in events:
            ev = raw if isinstance(raw, ToolCallEvent) else ToolCallEvent.from_mapping(raw)
            if not ev.tool_name or not ev.session_id:
                continue
            if not self.include_failed and ev.status in {"error", "failed", "denied", "cancelled"}:
                continue
            grouped.setdefault(ev.session_id, []).append(ev)

        traces: list[SessionToolTrace] = []
        for sid, evs in grouped.items():
            evs.sort(key=lambda e: e.timestamp)
            raw_steps = [e.step_key(include_args_signature=self.include_args_signature) for e in evs]
            steps = self._collapse(raw_steps)
            if len(steps) < self.min_steps:
                continue
            started_at = evs[0].timestamp
            duration_s = max(0.0, evs[-1].timestamp - evs[0].timestamp) if len(evs) > 1 else 0.0
            traces.append(SessionToolTrace(session_id=sid, started_at=started_at, steps=steps, duration_s=duration_s))
        traces.sort(key=lambda t: (t.started_at, t.session_id))
        return traces

    def _normalize_traces(
        self,
        records: Iterable[ToolCallEvent | SessionToolTrace | Mapping[str, Any]],
    ) -> list[SessionToolTrace]:
        flat_events: list[ToolCallEvent | Mapping[str, Any]] = []
        traces: list[SessionToolTrace] = []
        for item in records:
            if isinstance(item, SessionToolTrace):
                collapsed = self._collapse(item.steps)
                if len(collapsed) >= self.min_steps:
                    traces.append(
                        SessionToolTrace(
                            session_id=item.session_id,
                            started_at=item.started_at,
                            steps=collapsed,
                            duration_s=item.duration_s,
                        )
                    )
            elif isinstance(item, ToolCallEvent):
                flat_events.append(item)
            elif isinstance(item, Mapping):
                if any(k in item for k in ("steps", "tool_calls", "tools")):
                    tr = SessionToolTrace.from_mapping(item)
                    collapsed = self._collapse(tr.steps)
                    if tr.session_id and len(collapsed) >= self.min_steps:
                        traces.append(
                            SessionToolTrace(
                                session_id=tr.session_id,
                                started_at=tr.started_at,
                                steps=collapsed,
                                duration_s=tr.duration_s,
                            )
                        )
                else:
                    flat_events.append(item)
        if flat_events:
            traces.extend(self.build_traces_from_events(flat_events))
        traces.sort(key=lambda t: (t.started_at, t.session_id))
        return traces

    @staticmethod
    def _is_contiguous_subsequence(sub: tuple[str, ...], full: tuple[str, ...]) -> bool:
        n, m = len(sub), len(full)
        if n >= m:
            return False
        for idx in range(m - n + 1):
            if full[idx : idx + n] == sub:
                return True
        return False

    def mine(
        self,
        records: Iterable[ToolCallEvent | SessionToolTrace | Mapping[str, Any]],
    ) -> list[RoutineProposal]:
        """Detect recurring multi-step workflows and return ranked `RoutineProposal` drafts."""
        traces = self._normalize_traces(records)
        if len(traces) < self.min_occurrences:
            return []

        # Map each contiguous step n-gram -> dict[session_id, SessionToolTrace] (max 1 hit/session).
        ngram_sessions: dict[tuple[str, ...], dict[str, SessionToolTrace]] = {}
        for tr in traces:
            seen_in_session: set[tuple[str, ...]] = set()
            upper = min(self.max_steps, len(tr.steps))
            for length in range(self.min_steps, upper + 1):
                for start in range(len(tr.steps) - length + 1):
                    seq = tuple(tr.steps[start : start + length])
                    if seq in seen_in_session:
                        continue
                    seen_in_session.add(seq)
                    ngram_sessions.setdefault(seq, {})[tr.session_id] = tr

        frequent: dict[tuple[str, ...], dict[str, SessionToolTrace]] = {
            seq: sess_map
            for seq, sess_map in ngram_sessions.items()
            if len(sess_map) >= self.min_occurrences
        }
        if not frequent:
            return []

        if self.dedupe_subsequences:
            kept: dict[tuple[str, ...], dict[str, SessionToolTrace]] = {}
            ordered_seqs = sorted(frequent.keys(), key=lambda s: (-len(s), -len(frequent[s]), s))
            for seq in ordered_seqs:
                sess_ids = set(frequent[seq].keys())
                dominated = any(
                    self._is_contiguous_subsequence(seq, longer) and sess_ids <= set(kept[longer].keys())
                    for longer in kept
                )
                if not dominated:
                    kept[seq] = frequent[seq]
            frequent = kept

        proposals: list[RoutineProposal] = []
        for seq, sess_map in frequent.items():
            ordered_traces = sorted(sess_map.values(), key=lambda t: (t.started_at, t.session_id))
            evidence_sids = [t.session_id for t in ordered_traces]
            timestamps = [t.started_at for t in ordered_traces if t.started_at > 0]
            durations = [t.duration_s for t in ordered_traces if t.duration_s > 0]
            avg_duration = round(sum(durations) / len(durations), 2) if durations else 0.0

            cron, cadence_summary, schedule_consistency = infer_cron_schedule(timestamps, tz=self.tz)
            freq_score = min(1.0, len(ordered_traces) / max(float(self.min_occurrences + 2), 5.0))
            step_richness = min(1.0, len(seq) / 4.0)
            confidence = round(
                min(0.99, 0.50 * freq_score + 0.35 * schedule_consistency + 0.15 * step_richness),
                3,
            )

            proposal_id = f"rtn_{hashlib.sha256('->'.join(seq).encode('utf-8')).hexdigest()[:12]}"
            name = _derive_routine_name(seq, cadence_summary)
            draft_routine = {
                "name": name,
                "cron": cron,
                "steps": list(seq),
                "enabled": False,
                "requires_owner_approval": True,
                "source": "recurring_workflow_miner",
                "evidence_session_ids": evidence_sids,
            }
            proposals.append(
                RoutineProposal(
                    proposal_id=proposal_id,
                    name=name,
                    suggested_cron=cron,
                    steps=list(seq),
                    confidence=confidence,
                    evidence_session_ids=evidence_sids,
                    occurrence_count=len(ordered_traces),
                    cadence_summary=cadence_summary,
                    average_duration_s=avg_duration,
                    draft_routine=draft_routine,
                )
            )

        proposals.sort(key=lambda p: (-p.confidence, -p.occurrence_count, -len(p.steps), p.proposal_id))
        return proposals

    def summarize_tool_frequencies(
        self,
        events: Iterable[ToolCallEvent | Mapping[str, Any]],
    ) -> dict[str, int]:
        """Return diagnostic counts per tool name across events."""
        counts: Counter[str] = Counter()
        for raw in events:
            ev = raw if isinstance(raw, ToolCallEvent) else ToolCallEvent.from_mapping(raw)
            if ev.tool_name:
                counts[ev.tool_name] += 1
        return dict(counts.most_common())


__all__ = [
    "RecurringWorkflowMiner",
    "RoutineProposal",
    "SessionToolTrace",
    "ToolCallEvent",
    "infer_cron_schedule",
]
