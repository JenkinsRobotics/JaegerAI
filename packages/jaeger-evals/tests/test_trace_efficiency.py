"""Tests for LocalTraceStore (SQLite WAL) and cost-savings efficiency telemetry."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from jaeger_evals import (
    LocalTraceStore,
    TraceRecord,
    compute_savings_summary,
    estimate_cloud_equivalent_usd,
)


def _sample_records() -> list[TraceRecord]:
    return [
        TraceRecord(
            trace_id="tr_local_1",
            session_id="sess_1",
            timestamp_utc="2026-04-01T10:00:00+00:00",
            model="qwen3-8b-mlx",
            provider="mlx",
            residency="local",
            billing_mode="local",
            input_tokens=2000,
            cached_tokens=1000,
            output_tokens=500,
            ttft_ms=120.0,
            total_ms=800.0,
            tool_calls=1,
            outcome="ok",
            estimated_cloud_equivalent_usd=0.025,
            actual_cost_usd=0.0,
        ),
        TraceRecord(
            trace_id="tr_sub_1",
            session_id="sess_1",
            timestamp_utc="2026-04-01T10:05:00+00:00",
            model="claude-sonnet",
            provider="anthropic_cli",
            residency="cloud",
            billing_mode="included_subscription",
            input_tokens=4000,
            cached_tokens=3000,
            output_tokens=1000,
            ttft_ms=300.0,
            total_ms=1500.0,
            tool_calls=2,
            outcome="ok",
            estimated_cloud_equivalent_usd=0.060,
            actual_cost_usd=0.0,
        ),
        TraceRecord(
            trace_id="tr_metered_1",
            session_id="sess_2",
            timestamp_utc="2026-04-01T10:10:00+00:00",
            model="gpt-5",
            provider="openai",
            residency="cloud",
            billing_mode="metered_api",
            input_tokens=4000,
            cached_tokens=1000,
            output_tokens=500,
            ttft_ms=None,
            total_ms=2200.0,
            tool_calls=0,
            outcome="ok",
            estimated_cloud_equivalent_usd=0.035,
            actual_cost_usd=0.035,
        ),
    ]


def test_local_trace_store_wal_persistence_and_queries(tmp_path: Path) -> None:
    db_path = tmp_path / "evals" / "traces.sqlite3"
    records = _sample_records()

    with LocalTraceStore(db_path) as store:
        for rec in records:
            store.record(rec)

        assert store.count() == 3
        assert store.count(session_id="sess_1") == 2

        fetched = store.get("tr_local_1")
        assert fetched == records[0]
        assert store.get("missing_id") is None

        # Duplicate trace_id raises IntegrityError
        with pytest.raises(sqlite3.IntegrityError):
            store.record(records[0])

        by_provider = store.list_traces(provider="mlx")
        assert [r.trace_id for r in by_provider] == ["tr_local_1"]

        since = store.list_traces(since_utc="2026-04-01T10:05:00+00:00")
        assert [r.trace_id for r in since] == ["tr_metered_1", "tr_sub_1"]

        summary = store.summarize()
        assert summary.total_traces == 3
        assert summary.local_or_included_count == 2


def test_compute_savings_summary_metrics_and_provider_breakdown() -> None:
    summary = compute_savings_summary(_sample_records())

    assert summary.total_traces == 3
    assert summary.local_or_included_count == 2
    assert summary.local_or_included_ratio == pytest.approx(2 / 3, rel=1e-5)

    # Total input = 10_000, cached = 5_000 -> 0.5 cache hit rate
    assert summary.total_input_tokens == 10_000
    assert summary.total_cached_tokens == 5_000
    assert summary.total_output_tokens == 2_000
    assert summary.cache_hit_rate == pytest.approx(0.5, rel=1e-6)

    # Cloud equivalent = 0.120, actual = 0.035 -> savings = 0.085
    assert summary.total_estimated_cloud_equivalent_usd == pytest.approx(0.120, rel=1e-6)
    assert summary.total_actual_cost_usd == pytest.approx(0.035, rel=1e-6)
    assert summary.total_estimated_savings_usd == pytest.approx(0.085, rel=1e-6)

    # Medians: total_ms median of [800, 1500, 2200] = 1500; ttft_ms median of [120, 300] = 210
    assert summary.median_total_ms == pytest.approx(1500.0)
    assert summary.median_ttft_ms == pytest.approx(210.0)

    assert set(summary.per_provider.keys()) == {"anthropic_cli", "mlx", "openai"}
    assert summary.per_provider["mlx"].local_or_included_ratio == 1.0
    assert summary.per_provider["openai"].estimated_savings_usd == 0.0
    assert summary.per_provider["anthropic_cli"].cache_hit_rate == pytest.approx(0.75)

    as_dict = summary.to_dict()
    assert as_dict["total_traces"] == 3
    assert "mlx" in as_dict["per_provider"]


def test_compute_savings_summary_empty_and_estimator() -> None:
    empty = compute_savings_summary([])
    assert empty.total_traces == 0
    assert empty.local_or_included_ratio == 0.0
    assert empty.cache_hit_rate == 0.0
    assert empty.median_total_ms is None
    assert empty.median_ttft_ms is None

    est = estimate_cloud_equivalent_usd(1_000_000, 100_000, cached_tokens=500_000, reference_tier="frontier")
    # 0.5M * $3.00 + 0.5M * $0.30 + 0.1M * $15.00 = 1.50 + 0.15 + 1.50 = 3.15
    assert est == pytest.approx(3.15, rel=1e-6)
