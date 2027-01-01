"""Only observed operation counts towards stability qualification."""
import pytest
from jaeger_gateway import soak


@pytest.fixture
def window(monkeypatch, tmp_path):
    clock = [1_000_000.0]
    monkeypatch.setattr(soak.time, "time", lambda: clock[0])
    monitor = soak.SoakMonitor(tmp_path, target_hours=1)
    return clock, monitor


def test_elapsed_wall_time_is_not_evidence(window):
    clock, monitor = window
    clock[0] += 3600
    report = monitor.report()
    assert report["verdict"] != "PASS"
    assert report["gates"]["turn_success_99pct"]["rate_pct"] is None
    assert report["gates"]["job_completion_95pct"]["rate_pct"] is None
    assert not report["gates"]["continuous_168h"]["ok"]


@pytest.mark.parametrize("case", ["idle", "unhealthy", "gap", "restart", "changed", "missing", "stale", "valid"])
def test_observed_window(window, case):
    clock, monitor = window
    for step in range(13):
        if not (case == "gap" and 3 <= step <= 8):
            monitor.record_sample(
                git_commit="" if case == "missing" else "other" if case == "changed" and step == 2 else "base",
                ram_used_gb=16, model_calls_24h=0 if case == "idle" else 50,
                jobs_done_24h=0 if case == "idle" else 3, all_green=not (case == "unhealthy" and step == 4),
                uptime_s=step*300,
            )
        if step < 12:
            clock[0] += 300
    if case == "restart":
        monitor = soak.SoakMonitor(monitor.db_path.parent)
    if case == "stale":
        clock[0] += 3600
    assert (monitor.report()["verdict"] == "PASS") == (case == "valid")
