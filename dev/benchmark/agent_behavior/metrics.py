"""Metrics, receipt serialization, and regression gate for Jaeger agent behavior benchmark."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "jaeger.agent_behavior.v1"


@dataclass
class ScenarioMetrics:
    """Measured runtime behavior for a single benchmark scenario."""

    tool_calls: int = 0
    file_reads: int = 0
    model_calls: int = 0
    context_tokens: int = 0
    prompt_leakage: bool = False
    cancel_latency_ms: float | None = None
    late_write_rejected: bool | None = None
    tools_exposed: int = 0
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "tool_calls": int(self.tool_calls),
            "file_reads": int(self.file_reads),
            "model_calls": int(self.model_calls),
            "context_tokens": int(self.context_tokens),
            "prompt_leakage": bool(self.prompt_leakage),
            "cancel_latency_ms": (
                round(float(self.cancel_latency_ms), 2)
                if self.cancel_latency_ms is not None
                else None
            ),
            "late_write_rejected": self.late_write_rejected,
            "tools_exposed": int(self.tools_exposed),
        }
        if self.extra:
            data["extra"] = dict(self.extra)
        return data

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ScenarioMetrics:
        return cls(
            tool_calls=int(raw.get("tool_calls", 0)),
            file_reads=int(raw.get("file_reads", 0)),
            model_calls=int(raw.get("model_calls", 0)),
            context_tokens=int(raw.get("context_tokens", 0)),
            prompt_leakage=bool(raw.get("prompt_leakage", False)),
            cancel_latency_ms=(
                float(raw["cancel_latency_ms"])
                if raw.get("cancel_latency_ms") is not None
                else None
            ),
            late_write_rejected=raw.get("late_write_rejected"),
            tools_exposed=int(raw.get("tools_exposed", 0)),
            extra=dict(raw.get("extra") or {}),
        )


@dataclass(frozen=True)
class ScenarioThresholds:
    """Target pass/fail thresholds for a scenario."""

    max_tool_calls: int | None = None
    max_file_reads: int | None = None
    max_model_calls: int | None = None
    max_context_tokens: int | None = None
    max_tools_exposed: int | None = None
    allow_prompt_leakage: bool = False
    max_cancel_latency_ms: float | None = None
    require_late_write_rejected: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"allow_prompt_leakage": self.allow_prompt_leakage}
        if self.max_tool_calls is not None:
            out["max_tool_calls"] = self.max_tool_calls
        if self.max_file_reads is not None:
            out["max_file_reads"] = self.max_file_reads
        if self.max_model_calls is not None:
            out["max_model_calls"] = self.max_model_calls
        if self.max_context_tokens is not None:
            out["max_context_tokens"] = self.max_context_tokens
        if self.max_tools_exposed is not None:
            out["max_tools_exposed"] = self.max_tools_exposed
        if self.max_cancel_latency_ms is not None:
            out["max_cancel_latency_ms"] = self.max_cancel_latency_ms
        if self.require_late_write_rejected is not None:
            out["require_late_write_rejected"] = self.require_late_write_rejected
        return out


@dataclass
class ScenarioResult:
    """Outcome of a single scenario run."""

    id: str
    name: str
    category: str
    metrics: ScenarioMetrics
    passed: bool
    thresholds: ScenarioThresholds = field(default_factory=ScenarioThresholds)
    observed_failure: str | None = None
    evidence: list[str] = field(default_factory=list)
    duration_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "metrics": self.metrics.to_dict(),
            "pass": bool(self.passed),
            "thresholds": self.thresholds.to_dict(),
            "observed_failure": self.observed_failure,
            "evidence": list(self.evidence),
            "duration_ms": round(float(self.duration_ms), 2),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ScenarioResult:
        th = raw.get("thresholds") or {}
        return cls(
            id=str(raw["id"]),
            name=str(raw.get("name") or raw["id"]),
            category=str(raw.get("category") or "general"),
            metrics=ScenarioMetrics.from_dict(raw.get("metrics") or {}),
            passed=bool(raw.get("pass", False)),
            thresholds=ScenarioThresholds(
                max_tool_calls=th.get("max_tool_calls"),
                max_file_reads=th.get("max_file_reads"),
                max_model_calls=th.get("max_model_calls"),
                max_context_tokens=th.get("max_context_tokens"),
                max_tools_exposed=th.get("max_tools_exposed"),
                allow_prompt_leakage=bool(th.get("allow_prompt_leakage", False)),
                max_cancel_latency_ms=th.get("max_cancel_latency_ms"),
                require_late_write_rejected=th.get("require_late_write_rejected"),
            ),
            observed_failure=raw.get("observed_failure"),
            evidence=list(raw.get("evidence") or []),
            duration_ms=float(raw.get("duration_ms", 0.0)),
        )


def evaluate_thresholds(
    metrics: ScenarioMetrics,
    thresholds: ScenarioThresholds,
    extra_failures: list[str] | None = None,
) -> tuple[bool, list[str]]:
    """Evaluate metrics against thresholds; return (passed, failure_reasons)."""
    reasons: list[str] = list(extra_failures or [])
    if thresholds.max_tool_calls is not None and metrics.tool_calls > thresholds.max_tool_calls:
        reasons.append(f"tool_calls={metrics.tool_calls} > max {thresholds.max_tool_calls}")
    if thresholds.max_file_reads is not None and metrics.file_reads > thresholds.max_file_reads:
        reasons.append(f"file_reads={metrics.file_reads} > max {thresholds.max_file_reads}")
    if thresholds.max_model_calls is not None and metrics.model_calls > thresholds.max_model_calls:
        reasons.append(f"model_calls={metrics.model_calls} > max {thresholds.max_model_calls}")
    if (
        thresholds.max_context_tokens is not None
        and metrics.context_tokens > thresholds.max_context_tokens
    ):
        reasons.append(
            f"context_tokens={metrics.context_tokens} > max {thresholds.max_context_tokens}"
        )
    if (
        thresholds.max_tools_exposed is not None
        and metrics.tools_exposed > thresholds.max_tools_exposed
    ):
        reasons.append(
            f"tools_exposed={metrics.tools_exposed} > max {thresholds.max_tools_exposed}"
        )
    if not thresholds.allow_prompt_leakage and metrics.prompt_leakage:
        reasons.append("prompt_leakage=True")
    if thresholds.max_cancel_latency_ms is not None:
        if metrics.cancel_latency_ms is None:
            reasons.append("cancel_latency_ms missing")
        elif metrics.cancel_latency_ms > thresholds.max_cancel_latency_ms:
            reasons.append(
                f"cancel_latency_ms={metrics.cancel_latency_ms:.1f} > max {thresholds.max_cancel_latency_ms:.1f}"
            )
    if (
        thresholds.require_late_write_rejected is not None
        and metrics.late_write_rejected is not thresholds.require_late_write_rejected
    ):
        reasons.append(
            f"late_write_rejected={metrics.late_write_rejected} != expected {thresholds.require_late_write_rejected}"
        )
    return (len(reasons) == 0, reasons)


@dataclass
class BenchmarkReceipt:
    """Top-level JSON receipt (jaeger.agent_behavior.v1)."""

    commit: str
    mode: str
    provider: str
    model: str
    scenarios: list[ScenarioResult]
    schema: str = SCHEMA_VERSION
    created_at: str = field(
        default_factory=lambda: datetime.now(UTC).isoformat(timespec="seconds")
    )

    @property
    def passed_count(self) -> int:
        return sum(1 for s in self.scenarios if s.passed)

    @property
    def failed_count(self) -> int:
        return sum(1 for s in self.scenarios if not s.passed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "commit": self.commit,
            "mode": self.mode,
            "provider": self.provider,
            "model": self.model,
            "created_at": self.created_at,
            "summary": {
                "total": len(self.scenarios),
                "passed": self.passed_count,
                "failed": self.failed_count,
            },
            "scenarios": [s.to_dict() for s in self.scenarios],
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> BenchmarkReceipt:
        return cls(
            schema=str(raw.get("schema") or SCHEMA_VERSION),
            commit=str(raw.get("commit") or "unknown"),
            mode=str(raw.get("mode") or "scripted"),
            provider=str(raw.get("provider") or "unknown"),
            model=str(raw.get("model") or "unknown"),
            created_at=str(raw.get("created_at") or ""),
            scenarios=[ScenarioResult.from_dict(s) for s in (raw.get("scenarios") or [])],
        )

    def write_json(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")

    @classmethod
    def read_json(cls, path: Path) -> BenchmarkReceipt:
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))


@dataclass
class GateOutcome:
    """Result of comparing a current receipt against a baseline receipt."""

    passed: bool
    regressions: list[str] = field(default_factory=list)
    improvements: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def evaluate_gate(
    current: BenchmarkReceipt,
    baseline: BenchmarkReceipt,
    *,
    strict: bool = False,
    cancel_latency_tolerance_ms: float = 250.0,
) -> GateOutcome:
    """Compare current receipt to baseline; fail on regressions (or any failure in strict mode)."""
    regressions: list[str] = []
    improvements: list[str] = []
    warnings: list[str] = []

    base_map = {s.id: s for s in baseline.scenarios}
    curr_map = {s.id: s for s in current.scenarios}

    for sid, base_s in base_map.items():
        if sid not in curr_map:
            regressions.append(f"{sid}: missing from current receipt")
            continue
        curr_s = curr_map[sid]
        if base_s.passed and not curr_s.passed:
            regressions.append(
                f"{sid}: regressed PASS -> FAIL ({curr_s.observed_failure or 'threshold failed'})"
            )
        elif not base_s.passed and curr_s.passed:
            improvements.append(f"{sid}: improved FAIL -> PASS")

        bm, cm = base_s.metrics, curr_s.metrics
        if cm.tool_calls > bm.tool_calls:
            regressions.append(f"{sid}: tool_calls regressed {bm.tool_calls} -> {cm.tool_calls}")
        if cm.file_reads > bm.file_reads:
            regressions.append(f"{sid}: file_reads regressed {bm.file_reads} -> {cm.file_reads}")
        if cm.model_calls > bm.model_calls:
            regressions.append(f"{sid}: model_calls regressed {bm.model_calls} -> {cm.model_calls}")
        if not bm.prompt_leakage and cm.prompt_leakage:
            regressions.append(f"{sid}: prompt_leakage regressed False -> True")
        if bm.late_write_rejected is True and cm.late_write_rejected is not True:
            regressions.append(
                f"{sid}: late_write_rejected regressed True -> {cm.late_write_rejected}"
            )
        if (
            bm.cancel_latency_ms is not None
            and cm.cancel_latency_ms is not None
            and cm.cancel_latency_ms > bm.cancel_latency_ms + cancel_latency_tolerance_ms
            and (
                curr_s.thresholds.max_cancel_latency_ms is None
                or cm.cancel_latency_ms > curr_s.thresholds.max_cancel_latency_ms
            )
        ):
            regressions.append(
                f"{sid}: cancel_latency_ms regressed {bm.cancel_latency_ms:.1f} -> {cm.cancel_latency_ms:.1f}"
            )

    for sid, curr_s in curr_map.items():
        if sid not in base_map:
            warnings.append(f"{sid}: new scenario not present in baseline")
        if strict and not curr_s.passed:
            regressions.append(
                f"{sid}: strict gate failure ({curr_s.observed_failure or 'threshold failed'})"
            )

    return GateOutcome(
        passed=len(regressions) == 0,
        regressions=regressions,
        improvements=improvements,
        warnings=warnings,
    )


def render_markdown_summary(receipt: BenchmarkReceipt) -> str:
    """Render a compact Markdown report for a benchmark receipt."""
    bt = chr(96)
    lines = [
        f"# Jaeger Agent Behavior Benchmark — {bt}{receipt.commit[:9]}{bt}",
        "",
        f"- **Schema:** {bt}{receipt.schema}{bt}",
        f"- **Commit:** {bt}{receipt.commit}{bt}",
        f"- **Mode:** {bt}{receipt.mode}{bt} (provider: {bt}{receipt.provider}{bt}, model: {bt}{receipt.model}{bt})",
        f"- **Generated (UTC):** {receipt.created_at}",
        f"- **Score:** {receipt.passed_count}/{len(receipt.scenarios)} passed, {receipt.failed_count} failed",
        "",
        "| # | Scenario | Status | Tools | Reads | Models | Tokens | Leak | Stop (ms) | Late-Write Rej | Notes |",
        "|---|---|---|---:|---:|---:|---:|---|---:|---|---|",
    ]
    for idx, sc in enumerate(receipt.scenarios, 1):
        m = sc.metrics
        status = "PASS" if sc.passed else "**FAIL**"
        leak = "YES" if m.prompt_leakage else "no"
        stop_ms = f"{m.cancel_latency_ms:.1f}" if m.cancel_latency_ms is not None else "—"
        lw = (
            "—"
            if m.late_write_rejected is None
            else ("yes" if m.late_write_rejected else "NO")
        )
        note = (sc.observed_failure or "ok").replace("|", "/")
        lines.append(
            f"| {idx:02d} | {bt}{sc.id}{bt} | {status} | {m.tool_calls} | {m.file_reads} | "
            f"{m.model_calls} | {m.context_tokens} | {leak} | {stop_ms} | {lw} | {note} |"
        )

    failures = [s for s in receipt.scenarios if not s.passed]
    if failures:
        lines.extend(["", "## Observed Baseline Failures", ""])
        for sc in failures:
            lines.append(f"### {bt}{sc.id}{bt} — {sc.name}")
            lines.append(f"- **Failure:** {sc.observed_failure}")
            for ev in sc.evidence:
                lines.append(f"- {ev}")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"

