from __future__ import annotations

import platform
import time

from jaeger_orchestration.sysmon import (
    SystemMonitor,
    SystemSnapshot,
    _compute_pressure,
    probe_system_snapshot,
)


def test_compute_pressure_levels():
    level, reasons = _compute_pressure(ram_used_pct=52.0, swap_used_gb=0.5, gpu_pct=20.0, thermal="nominal")
    assert level == "nominal"
    assert reasons == []

    level, reasons = _compute_pressure(ram_used_pct=80.0, swap_used_gb=6.0, gpu_pct=40.0, thermal="nominal")
    assert level == "elevated"
    assert any("Swap" in r for r in reasons)

    level, reasons = _compute_pressure(ram_used_pct=88.0, swap_used_gb=11.0, gpu_pct=55.0, thermal="serious")
    assert level == "high"
    assert any("Swap high" in r for r in reasons)
    assert any("Thermal" in r for r in reasons)

    level, reasons = _compute_pressure(ram_used_pct=95.0, swap_used_gb=20.0, gpu_pct=95.0, thermal="critical")
    assert level == "critical"
    assert any("Swap critical" in r for r in reasons)


def test_system_monitor_ring_buffer_and_pressure_cooldown(monkeypatch):
    calls: list[str] = []

    def fake_probe() -> SystemSnapshot:
        return SystemSnapshot(
            timestamp=time.time(),
            platform="Darwin arm64",
            cpu_cores=10,
            cpu_pct=42.0,
            load_avg=(2.1, 2.0, 1.8),
            gpu_utilization_pct=35.0,
            gpu_renderer_pct=30.0,
            gpu_tiler_pct=10.0,
            gpu_in_use_gb=3.2,
            gpu_alloc_gb=4.0,
            ram_total_gb=32.0,
            ram_used_gb=29.5,
            ram_available_gb=2.5,
            ram_used_pct=92.2,
            ram_wired_gb=5.0,
            ram_compressed_gb=4.5,
            swap_total_gb=16.0,
            swap_used_gb=12.5,
            thermal_state="serious",
            pressure_level="high",
            pressure_reasons=["Swap high (12.5 GB)"],
            vrm_recommended_fps=15,
            top_processes=[{"pid": 100, "name": "WindowServer", "cpu_pct": 12.0, "rss_mb": 450.0}],
        )

    monkeypatch.setattr("jaeger_orchestration.sysmon.probe_system_snapshot", fake_probe)

    def on_pressure(snap: SystemSnapshot) -> str:
        calls.append(snap.pressure_level)
        return "paused idle autonomy"

    mon = SystemMonitor(interval_s=5.0, history_size=12, on_pressure=on_pressure)
    mon.sample_now()
    mon.sample_now()  # Within 30s cooldown: should not invoke on_pressure again

    payload = mon.snapshot_payload()
    assert payload["ok"] is True
    assert payload["current"]["pressure_level"] == "high"
    assert payload["current"]["vrm_recommended_fps"] == 15
    assert len(payload["history"]) == 2
    assert calls == ["high"]
    assert len(payload["guard_actions"]) == 1
    assert payload["guard_actions"][0]["action"] == "auto_throttle"

    mon.record_action(level="high", action="manual_relief", detail="unloaded local model")
    payload2 = mon.snapshot_payload()
    assert len(payload2["guard_actions"]) == 2


def test_probe_system_snapshot_live():
    snap = probe_system_snapshot()
    assert snap.cpu_cores >= 1
    assert 0.0 <= snap.cpu_pct <= 100.0
    assert snap.ram_total_gb > 0
    assert 0.0 <= snap.ram_used_pct <= 100.0
    assert snap.pressure_level in {"nominal", "elevated", "high", "critical"}
    assert snap.vrm_recommended_fps in {0, 15, 30, 60}
    if platform.system() == "Darwin":
        assert 0.0 <= snap.gpu_utilization_pct <= 100.0
        assert len(snap.top_processes) >= 1
