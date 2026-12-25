"""Local SQLite WAL execution trace store and cost-savings telemetry.

Adapted from OpenJarvis Contributors (Stanford Hazy Research / Scaling
Intelligence Lab, Apache License, Version 2.0) for JaegerAI's standalone
``jaeger-evals`` package (zero external infrastructure dependencies).
"""

from __future__ import annotations

import sqlite3
import statistics
import threading
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

_CREATE_TRACES_TABLE = """\
CREATE TABLE IF NOT EXISTS local_execution_traces (
    id                              INTEGER PRIMARY KEY AUTOINCREMENT,
    trace_id                        TEXT    NOT NULL UNIQUE,
    session_id                      TEXT    NOT NULL,
    timestamp_utc                   TEXT    NOT NULL,
    model                           TEXT    NOT NULL,
    provider                        TEXT    NOT NULL,
    residency                       TEXT    NOT NULL,
    billing_mode                    TEXT    NOT NULL,
    input_tokens                    INTEGER NOT NULL DEFAULT 0,
    cached_tokens                   INTEGER NOT NULL DEFAULT 0,
    output_tokens                   INTEGER NOT NULL DEFAULT 0,
    ttft_ms                         REAL,
    total_ms                        REAL    NOT NULL DEFAULT 0.0,
    tool_calls                      INTEGER NOT NULL DEFAULT 0,
    outcome                         TEXT    NOT NULL DEFAULT 'ok',
    estimated_cloud_equivalent_usd  REAL    NOT NULL DEFAULT 0.0,
    actual_cost_usd                 REAL    NOT NULL DEFAULT 0.0
);
"""

_CREATE_INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_traces_session_ts ON local_execution_traces (session_id, timestamp_utc);",
    "CREATE INDEX IF NOT EXISTS idx_traces_provider_model ON local_execution_traces (provider, model);",
)

_INSERT_TRACE = """\
INSERT INTO local_execution_traces (
    trace_id, session_id, timestamp_utc, model, provider, residency,
    billing_mode, input_tokens, cached_tokens, output_tokens, ttft_ms,
    total_ms, tool_calls, outcome, estimated_cloud_equivalent_usd,
    actual_cost_usd
) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

# Reference cloud API rates (USD per 1M tokens) for optional equivalent estimates.
REFERENCE_CLOUD_RATES_PER_1M: dict[str, dict[str, float]] = {
    "frontier": {"input": 3.00, "cached_input": 0.30, "output": 15.00},
    "balanced": {"input": 1.25, "cached_input": 0.125, "output": 5.00},
    "fast": {"input": 0.30, "cached_input": 0.03, "output": 1.20},
}


def _parse_utc_dt(raw: str) -> datetime | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError as exc:
        import logging

        logging.getLogger(__name__).debug("Unparseable trace timestamp %r: %s", text, exc)
        return None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def estimate_cloud_equivalent_usd(
    input_tokens: int,
    output_tokens: int,
    *,
    cached_tokens: int = 0,
    reference_tier: str = "frontier",
) -> float:
    """Estimate metered cloud API equivalent cost (USD) for a token workload."""
    rates = REFERENCE_CLOUD_RATES_PER_1M.get(reference_tier, REFERENCE_CLOUD_RATES_PER_1M["frontier"])
    safe_input = max(0, int(input_tokens))
    safe_cached = min(safe_input, max(0, int(cached_tokens)))
    uncached_input = safe_input - safe_cached
    safe_output = max(0, int(output_tokens))
    cost = (
        (uncached_input / 1_000_000.0) * rates["input"]
        + (safe_cached / 1_000_000.0) * rates["cached_input"]
        + (safe_output / 1_000_000.0) * rates["output"]
    )
    return round(cost, 6)


@dataclass(frozen=True)
class TraceRecord:
    """Single local/cloud execution trace record for efficiency telemetry."""

    trace_id: str
    session_id: str
    timestamp_utc: str
    model: str
    provider: str
    residency: str
    billing_mode: str
    input_tokens: int = 0
    cached_tokens: int = 0
    output_tokens: int = 0
    ttft_ms: float | None = None
    total_ms: float = 0.0
    tool_calls: int = 0
    outcome: str = "ok"
    estimated_cloud_equivalent_usd: float = 0.0
    actual_cost_usd: float = 0.0

    def is_local_or_included(self) -> bool:
        """Return True if served locally or under an included subscription."""
        res = (self.residency or "").strip().lower()
        bill = (self.billing_mode or "").strip().lower()
        return res == "local" or bill in {"local", "included_subscription", "included", "subscription"}

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ProviderEfficiencySummary:
    """Per-provider efficiency and savings breakdown."""

    provider: str
    trace_count: int
    local_or_included_count: int
    local_or_included_ratio: float
    total_input_tokens: int
    total_cached_tokens: int
    total_output_tokens: int
    cache_hit_rate: float
    estimated_cloud_equivalent_usd: float
    actual_cost_usd: float
    estimated_savings_usd: float
    median_total_ms: float | None


@dataclass(frozen=True)
class SavingsSummary:
    """Aggregated local/included efficiency and cost-savings telemetry."""

    total_traces: int = 0
    local_or_included_count: int = 0
    local_or_included_ratio: float = 0.0
    total_input_tokens: int = 0
    total_cached_tokens: int = 0
    total_output_tokens: int = 0
    cache_hit_rate: float = 0.0
    total_estimated_cloud_equivalent_usd: float = 0.0
    total_actual_cost_usd: float = 0.0
    total_estimated_savings_usd: float = 0.0
    median_total_ms: float | None = None
    median_ttft_ms: float | None = None
    per_provider: dict[str, ProviderEfficiencySummary] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _safe_ratio(numerator: float, denominator: float) -> float:
    if denominator <= 0:
        return 0.0
    return round(min(1.0, max(0.0, numerator / denominator)), 6)


def compute_savings_summary(records: Sequence[TraceRecord]) -> SavingsSummary:
    """Compute local/included ratio, savings, cache hit rate, median latency, and provider breakdown."""
    if not records:
        return SavingsSummary()

    total_traces = len(records)
    local_or_included = sum(1 for r in records if r.is_local_or_included())
    total_input = sum(max(0, r.input_tokens) for r in records)
    total_cached = sum(min(max(0, r.input_tokens), max(0, r.cached_tokens)) for r in records)
    total_output = sum(max(0, r.output_tokens) for r in records)
    total_cloud_eq = sum(max(0.0, r.estimated_cloud_equivalent_usd) for r in records)
    total_actual = sum(max(0.0, r.actual_cost_usd) for r in records)
    total_savings = max(0.0, total_cloud_eq - total_actual)

    latencies = [r.total_ms for r in records if r.total_ms is not None]
    ttfts = [r.ttft_ms for r in records if r.ttft_ms is not None]

    by_provider: dict[str, list[TraceRecord]] = {}
    for rec in records:
        key = (rec.provider or "unknown").strip() or "unknown"
        by_provider.setdefault(key, []).append(rec)

    per_provider: dict[str, ProviderEfficiencySummary] = {}
    for prov, group in sorted(by_provider.items()):
        p_count = len(group)
        p_local = sum(1 for r in group if r.is_local_or_included())
        p_in = sum(max(0, r.input_tokens) for r in group)
        p_cached = sum(min(max(0, r.input_tokens), max(0, r.cached_tokens)) for r in group)
        p_out = sum(max(0, r.output_tokens) for r in group)
        p_cloud_eq = sum(max(0.0, r.estimated_cloud_equivalent_usd) for r in group)
        p_actual = sum(max(0.0, r.actual_cost_usd) for r in group)
        p_latencies = [r.total_ms for r in group if r.total_ms is not None]
        per_provider[prov] = ProviderEfficiencySummary(
            provider=prov,
            trace_count=p_count,
            local_or_included_count=p_local,
            local_or_included_ratio=_safe_ratio(p_local, p_count),
            total_input_tokens=p_in,
            total_cached_tokens=p_cached,
            total_output_tokens=p_out,
            cache_hit_rate=_safe_ratio(p_cached, p_in),
            estimated_cloud_equivalent_usd=round(p_cloud_eq, 6),
            actual_cost_usd=round(p_actual, 6),
            estimated_savings_usd=round(max(0.0, p_cloud_eq - p_actual), 6),
            median_total_ms=round(float(statistics.median(p_latencies)), 3) if p_latencies else None,
        )

    return SavingsSummary(
        total_traces=total_traces,
        local_or_included_count=local_or_included,
        local_or_included_ratio=_safe_ratio(local_or_included, total_traces),
        total_input_tokens=total_input,
        total_cached_tokens=total_cached,
        total_output_tokens=total_output,
        cache_hit_rate=_safe_ratio(total_cached, total_input),
        total_estimated_cloud_equivalent_usd=round(total_cloud_eq, 6),
        total_actual_cost_usd=round(total_actual, 6),
        total_estimated_savings_usd=round(total_savings, 6),
        median_total_ms=round(float(statistics.median(latencies)), 3) if latencies else None,
        median_ttft_ms=round(float(statistics.median(ttfts)), 3) if ttfts else None,
        per_provider=per_provider,
    )


class LocalTraceStore:
    """Thread-safe embedded SQLite WAL store for local execution traces."""

    def __init__(self, db_path: str | Path) -> None:
        raw = str(db_path)
        self._db_path = ":memory:" if raw == ":memory:" else str(Path(raw).expanduser())
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        if self._db_path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
        self._conn.execute(_CREATE_TRACES_TABLE)
        for stmt in _CREATE_INDEXES:
            self._conn.execute(stmt)
        self._conn.commit()

    def __enter__(self) -> LocalTraceStore:
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def record(self, trace: TraceRecord) -> None:
        """Persist a single ``TraceRecord``."""
        ts = trace.timestamp_utc or _utc_now_iso()
        with self._lock, self._conn:
            self._conn.execute(
                _INSERT_TRACE,
                (
                    trace.trace_id,
                    trace.session_id,
                    ts,
                    trace.model,
                    trace.provider,
                    trace.residency,
                    trace.billing_mode,
                    int(trace.input_tokens),
                    int(trace.cached_tokens),
                    int(trace.output_tokens),
                    float(trace.ttft_ms) if trace.ttft_ms is not None else None,
                    float(trace.total_ms),
                    int(trace.tool_calls),
                    trace.outcome,
                    float(trace.estimated_cloud_equivalent_usd),
                    float(trace.actual_cost_usd),
                ),
            )

    def get(self, trace_id: str) -> TraceRecord | None:
        """Retrieve a trace by ``trace_id``, or ``None`` if absent."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM local_execution_traces WHERE trace_id = ?",
                (trace_id,),
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def list_traces(
        self,
        *,
        session_id: str | None = None,
        provider: str | None = None,
        model: str | None = None,
        residency: str | None = None,
        since_utc: str | None = None,
        limit: int = 500,
    ) -> list[TraceRecord]:
        """List stored traces matching optional filters, newest first."""
        clauses: list[str] = []
        params: list[Any] = []
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if provider is not None:
            clauses.append("provider = ?")
            params.append(provider)
        if model is not None:
            clauses.append("model = ?")
            params.append(model)
        if residency is not None:
            clauses.append("residency = ?")
            params.append(residency)
        since_dt = _parse_utc_dt(since_utc) if since_utc is not None else None
        if since_utc is not None and since_dt is None:
            clauses.append("timestamp_utc >= ?")
            params.append(since_utc)
        where = " AND ".join(clauses) if clauses else "1=1"
        cap = max(1, int(limit))
        if since_dt is not None:
            sql = f"SELECT * FROM local_execution_traces WHERE {where} ORDER BY timestamp_utc DESC, id DESC"
            with self._lock:
                rows = self._conn.execute(sql, params).fetchall()
            matched: list[TraceRecord] = []
            for row in rows:
                rec = self._row_to_record(row)
                rec_dt = _parse_utc_dt(rec.timestamp_utc)
                if rec_dt is not None and rec_dt >= since_dt:
                    matched.append(rec)
                    if len(matched) >= cap:
                        break
            return matched
        sql = f"SELECT * FROM local_execution_traces WHERE {where} ORDER BY timestamp_utc DESC, id DESC LIMIT ?"
        params.append(cap)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_record(row) for row in rows]

    def count(self, *, session_id: str | None = None) -> int:
        """Count stored traces, optionally scoped to *session_id*."""
        with self._lock:
            if session_id is not None:
                row = self._conn.execute(
                    "SELECT COUNT(*) FROM local_execution_traces WHERE session_id = ?",
                    (session_id,),
                ).fetchone()
            else:
                row = self._conn.execute("SELECT COUNT(*) FROM local_execution_traces").fetchone()
        return int(row[0]) if row else 0

    def summarize(
        self,
        *,
        session_id: str | None = None,
        since_utc: str | None = None,
        limit: int = 10_000,
    ) -> SavingsSummary:
        """Compute a ``SavingsSummary`` over stored traces."""
        records = self.list_traces(session_id=session_id, since_utc=since_utc, limit=limit)
        return compute_savings_summary(records)

    def close(self) -> None:
        """Close the SQLite connection."""
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> TraceRecord:
        return TraceRecord(
            trace_id=str(row["trace_id"]),
            session_id=str(row["session_id"]),
            timestamp_utc=str(row["timestamp_utc"]),
            model=str(row["model"]),
            provider=str(row["provider"]),
            residency=str(row["residency"]),
            billing_mode=str(row["billing_mode"]),
            input_tokens=int(row["input_tokens"]),
            cached_tokens=int(row["cached_tokens"]),
            output_tokens=int(row["output_tokens"]),
            ttft_ms=float(row["ttft_ms"]) if row["ttft_ms"] is not None else None,
            total_ms=float(row["total_ms"]),
            tool_calls=int(row["tool_calls"]),
            outcome=str(row["outcome"]),
            estimated_cloud_equivalent_usd=float(row["estimated_cloud_equivalent_usd"]),
            actual_cost_usd=float(row["actual_cost_usd"]),
        )


__all__ = [
    "LocalTraceStore",
    "ProviderEfficiencySummary",
    "REFERENCE_CLOUD_RATES_PER_1M",
    "SavingsSummary",
    "TraceRecord",
    "compute_savings_summary",
    "estimate_cloud_equivalent_usd",
]
