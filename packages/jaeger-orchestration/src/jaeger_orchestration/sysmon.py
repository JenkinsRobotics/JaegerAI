"""Modular zero-sudo macOS/Linux System Monitor & Crash-Prevention Pressure Guard (iStat-grade).

Owns live CPU, Apple Silicon Metal GPU, unified RAM, Swap, Thermal state, and top-process
telemetry inside JaegerAI with zero external daemons or sudo prompts. Feeds rolling history
for UI sparklines, Menu Bar telemetry, and automatic WindowServer crash-prevention throttling.
"""

from __future__ import annotations

import os
import platform
import re
import subprocess
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable
import logging

logger = logging.getLogger(__name__)

__all__ = [
    "PressureAction",
    "SystemMonitor",
    "SystemSnapshot",
    "probe_system_snapshot",
]

_GPU_KEYS = (
    ("Device Utilization %", "gpu_utilization_pct"),
    ("Renderer Utilization %", "gpu_renderer_pct"),
    ("Tiler Utilization %", "gpu_tiler_pct"),
    ("In use system memory", "gpu_in_use_bytes"),
    ("Alloc system memory", "gpu_alloc_bytes"),
)

_SWAP_RE = re.compile(
    r"total\s*=\s*([0-9.]+)([KMG]?)\s+used\s*=\s*([0-9.]+)([KMG]?)\s+free\s*=\s*([0-9.]+)([KMG]?)",
    re.IGNORECASE,
)

_THERMAL_NAMES = {0: "nominal", 1: "fair", 2: "serious", 3: "critical"}


def _to_gb(val: float, unit: str) -> float:
    u = (unit or "M").upper()
    if u == "G":
        return val
    if u == "M":
        return val / 1024.0
    if u == "K":
        return val / (1024.0 * 1024.0)
    return val / (1024.0 ** 3)


def _run_cmd(cmd: list[str], timeout: float = 1.5) -> str:
    try:
        return subprocess.check_output(cmd, text=True, stderr=subprocess.DEVNULL, timeout=timeout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        logger.debug("sysmon command failed (%s): %s", cmd[0] if cmd else "", exc)
        return ""


def _probe_macos_memory() -> dict[str, float]:
    out: dict[str, float] = {
        "ram_total_gb": 32.0,
        "ram_used_gb": 0.0,
        "ram_available_gb": 0.0,
        "ram_compressed_gb": 0.0,
        "ram_wired_gb": 0.0,
        "swap_total_gb": 0.0,
        "swap_used_gb": 0.0,
    }
    mem_raw = _run_cmd(["sysctl", "-n", "hw.memsize"]).strip()
    if mem_raw.isdigit():
        out["ram_total_gb"] = round(int(mem_raw) / (1024 ** 3), 2)

    vm_raw = _run_cmd(["vm_stat"])
    page_size = 16384
    m_ps = re.search(r"page size of (\d+) bytes", vm_raw)
    if m_ps:
        page_size = int(m_ps.group(1))
    pages: dict[str, int] = {}
    for line in vm_raw.splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        digits = v.strip().rstrip(".")
        if digits.isdigit():
            pages[k.strip().lower()] = int(digits)
    if pages:
        free = pages.get("pages free", 0)
        spec = pages.get("pages speculative", 0)
        inactive = pages.get("pages inactive", 0)
        purgeable = pages.get("pages purgeable", 0)
        wired = pages.get("pages wired down", 0)
        compressed = pages.get("pages occupied by compressor", 0)
        active = pages.get("pages active", 0)
        avail_bytes = (free + inactive + spec + purgeable) * page_size
        used_bytes = (active + wired + compressed) * page_size
        out["ram_available_gb"] = round(avail_bytes / (1024 ** 3), 2)
        out["ram_used_gb"] = round(min(out["ram_total_gb"], used_bytes / (1024 ** 3)), 2)
        out["ram_wired_gb"] = round((wired * page_size) / (1024 ** 3), 2)
        out["ram_compressed_gb"] = round((compressed * page_size) / (1024 ** 3), 2)

    swap_raw = _run_cmd(["sysctl", "-n", "vm.swapusage"]).strip()
    sm = _SWAP_RE.search(swap_raw)
    if sm:
        out["swap_total_gb"] = round(_to_gb(float(sm.group(1)), sm.group(2)), 2)
        out["swap_used_gb"] = round(_to_gb(float(sm.group(3)), sm.group(4)), 2)
    return out


def _probe_macos_gpu() -> dict[str, float]:
    out: dict[str, float] = {
        "gpu_utilization_pct": 0.0,
        "gpu_renderer_pct": 0.0,
        "gpu_tiler_pct": 0.0,
        "gpu_in_use_gb": 0.0,
        "gpu_alloc_gb": 0.0,
    }
    raw = _run_cmd(["ioreg", "-r", "-d", "1", "-w", "0", "-c", "IOAccelerator"], timeout=2.0)
    if not raw:
        return out
    parsed: dict[str, int] = {}
    for label, key in _GPU_KEYS:
        m = re.search(r'"' + re.escape(label) + r'"=(\d+)', raw)
        if m:
            parsed[key] = int(m.group(1))
    out["gpu_utilization_pct"] = float(min(100, parsed.get("gpu_utilization_pct", 0)))
    out["gpu_renderer_pct"] = float(min(100, parsed.get("gpu_renderer_pct", 0)))
    out["gpu_tiler_pct"] = float(min(100, parsed.get("gpu_tiler_pct", 0)))
    out["gpu_in_use_gb"] = round(parsed.get("gpu_in_use_bytes", 0) / (1024 ** 3), 2)
    out["gpu_alloc_gb"] = round(parsed.get("gpu_alloc_bytes", 0) / (1024 ** 3), 2)
    return out


def _probe_macos_thermal() -> str:
    try:
        import Foundation  # type: ignore[import-not-found]

        code = int(Foundation.NSProcessInfo.processInfo().thermalState())
        return _THERMAL_NAMES.get(code, "nominal")
    except (ImportError, AttributeError, RuntimeError, TypeError, ValueError) as exc:
        logger.debug("Foundation thermal probe unavailable: %s", exc)
    raw = _run_cmd(["pmset", "-g", "therm"], timeout=1.0).lower()
    if "cpu_speed_limit" in raw:
        m = re.search(r"cpu_speed_limit\s*=\s*(\d+)", raw)
        if m:
            lim = int(m.group(1))
            if lim < 50:
                return "critical"
            if lim < 75:
                return "serious"
            if lim < 95:
                return "fair"
    return "nominal"


def _probe_cpu_and_processes() -> tuple[float, tuple[float, float, float], list[dict[str, Any]]]:
    cores = max(1, os.cpu_count() or 1)
    try:
        load = tuple(round(x, 2) for x in os.getloadavg())
    except OSError:
        load = (0.0, 0.0, 0.0)

    raw = _run_cmd(["ps", "-Axo", "pid=,pcpu=,rss=,comm="], timeout=1.5)
    total_cpu = 0.0
    interesting: list[dict[str, Any]] = []
    watched_hints = ("windowserver", "webkit.gpu", "jaeger", "ollama", "python", "node")
    all_procs: list[dict[str, Any]] = []
    for line in raw.splitlines():
        parts = line.strip().split(None, 3)
        if len(parts) < 4:
            continue
        try:
            pid = int(parts[0])
            pcpu = float(parts[1])
            rss_kb = int(parts[2])
        except ValueError as exc:
            logger.debug("Skipping unparseable ps line: %s", exc)
            continue
        comm = parts[3].strip()
        name = os.path.basename(comm)
        total_cpu += pcpu
        rss_mb = round(rss_kb / 1024.0, 1)
        entry = {"pid": pid, "name": name, "cpu_pct": round(pcpu, 1), "rss_mb": rss_mb}
        all_procs.append(entry)
        low = comm.lower()
        if any(h in low for h in watched_hints):
            interesting.append(entry)

    cpu_pct = round(min(100.0, total_cpu / cores), 1)
    # Top 8 by RSS (prioritizing Jaeger/WindowServer/WebKit/Ollama + heaviest system consumers)
    seen: set[int] = set()
    top: list[dict[str, Any]] = []
    for row in sorted(interesting, key=lambda r: (r["rss_mb"], r["cpu_pct"]), reverse=True)[:5]:
        seen.add(row["pid"])
        top.append(row)
    for row in sorted(all_procs, key=lambda r: (r["rss_mb"], r["cpu_pct"]), reverse=True):
        if len(top) >= 8:
            break
        if row["pid"] not in seen:
            seen.add(row["pid"])
            top.append(row)
    return cpu_pct, (load[0], load[1], load[2]), top


def _compute_pressure(
    *,
    ram_used_pct: float,
    swap_used_gb: float,
    gpu_pct: float,
    thermal: str,
) -> tuple[str, list[str]]:
    reasons: list[str] = []
    level = "nominal"

    if swap_used_gb >= 18.0:
        level = "critical"
        reasons.append(f"Swap critical ({swap_used_gb:.1f} GB)")
    elif swap_used_gb >= 10.0:
        level = "high"
        reasons.append(f"Swap high ({swap_used_gb:.1f} GB)")
    elif swap_used_gb >= 5.0:
        level = "elevated"
        reasons.append(f"Swap rising ({swap_used_gb:.1f} GB)")

    if ram_used_pct >= 93.0:
        level = "critical"
        reasons.append(f"RAM {ram_used_pct:.0f}% full")
    elif ram_used_pct >= 86.0 and level != "critical":
        level = "high"
        reasons.append(f"RAM {ram_used_pct:.0f}% used")
    elif ram_used_pct >= 78.0 and level == "nominal":
        level = "elevated"
        reasons.append(f"RAM {ram_used_pct:.0f}% used")

    if thermal == "critical":
        level = "critical"
        reasons.append("Thermal state critical")
    elif thermal == "serious" and level != "critical":
        level = "high"
        reasons.append("Thermal throttling (serious)")
    elif thermal == "fair" and level == "nominal":
        level = "elevated"
        reasons.append("System warm (fair)")

    if gpu_pct >= 92.0 and level in ("nominal", "elevated"):
        level = "elevated"
        reasons.append(f"GPU heavily loaded ({gpu_pct:.0f}%)")

    return level, reasons


@dataclass(slots=True)
class PressureAction:
    timestamp: float
    level: str
    action: str
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class SystemSnapshot:
    timestamp: float
    platform: str
    cpu_cores: int
    cpu_pct: float
    load_avg: tuple[float, float, float]
    gpu_utilization_pct: float
    gpu_renderer_pct: float
    gpu_tiler_pct: float
    gpu_in_use_gb: float
    gpu_alloc_gb: float
    ram_total_gb: float
    ram_used_gb: float
    ram_available_gb: float
    ram_used_pct: float
    ram_wired_gb: float
    ram_compressed_gb: float
    swap_total_gb: float
    swap_used_gb: float
    thermal_state: str
    pressure_level: str
    pressure_reasons: list[str] = field(default_factory=list)
    vrm_recommended_fps: int = 60
    top_processes: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _probe_linux_memory() -> dict[str, float]:
    """Read real host RAM & swap from /proc/meminfo on Linux (zero external deps)."""
    info: dict[str, int] = {}
    try:
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                if ":" in line:
                    k, v = line.split(":", 1)
                    toks = v.strip().split()
                    if toks and toks[0].isdigit():
                        info[k] = int(toks[0])
    except (OSError, ValueError) as exc:
        logger.debug("Failed reading /proc/meminfo: %s", exc)
    total_gb = round(info.get("MemTotal", 0) / (1024**2), 2)
    avail_gb = round(info.get("MemAvailable", info.get("MemFree", 0)) / (1024**2), 2)
    used_gb = round(max(0.0, total_gb - avail_gb), 2)
    swap_total = round(info.get("SwapTotal", 0) / (1024**2), 2)
    swap_free = round(info.get("SwapFree", 0) / (1024**2), 2)
    return {
        "ram_total_gb": total_gb,
        "ram_used_gb": used_gb,
        "ram_available_gb": avail_gb,
        "ram_compressed_gb": 0.0,
        "ram_wired_gb": 0.0,
        "swap_total_gb": swap_total,
        "swap_used_gb": round(max(0.0, swap_total - swap_free), 2),
    }


def _probe_linux_thermal() -> str:
    """Read highest thermal zone temperature from /sys/class/thermal on Linux."""
    max_c = 0.0
    try:
        for zone in Path("/sys/class/thermal").glob("thermal_zone*/temp"):
            raw = zone.read_text(encoding="utf-8").strip()
            if raw.lstrip("-").isdigit():
                val = int(raw)
                deg_c = val / 1000.0 if val > 200 else float(val)
                max_c = max(max_c, deg_c)
    except (OSError, ValueError) as exc:
        logger.debug("Thermal zone read failed; assuming nominal: %s", exc)
        return "nominal"
    if max_c >= 90.0:
        return "critical"
    if max_c >= 80.0:
        return "serious"
    if max_c >= 70.0:
        return "fair"
    return "nominal"


def probe_system_snapshot() -> SystemSnapshot:
    """Collect a single live, zero-sudo snapshot of CPU, GPU, RAM, Swap, Thermal & Processes."""
    now = time.time()
    sys_name = platform.system()
    cores = max(1, os.cpu_count() or 1)
    cpu_pct, load_avg, top_procs = _probe_cpu_and_processes()
    if sys_name == "Darwin":
        mem = _probe_macos_memory()
        gpu = _probe_macos_gpu()
        thermal = _probe_macos_thermal()
    elif sys_name == "Linux" and os.path.isfile("/proc/meminfo"):
        mem = _probe_linux_memory()
        gpu = {
            "gpu_utilization_pct": 0.0,
            "gpu_renderer_pct": 0.0,
            "gpu_tiler_pct": 0.0,
            "gpu_in_use_gb": 0.0,
            "gpu_alloc_gb": 0.0,
        }
        thermal = _probe_linux_thermal()
    else:
        mem = {
            "ram_total_gb": 0.0,
            "ram_used_gb": 0.0,
            "ram_available_gb": 0.0,
            "ram_compressed_gb": 0.0,
            "ram_wired_gb": 0.0,
            "swap_total_gb": 0.0,
            "swap_used_gb": 0.0,
        }
        gpu = {
            "gpu_utilization_pct": 0.0,
            "gpu_renderer_pct": 0.0,
            "gpu_tiler_pct": 0.0,
            "gpu_in_use_gb": 0.0,
            "gpu_alloc_gb": 0.0,
        }
        thermal = "nominal"

    ram_total = max(1.0, mem["ram_total_gb"])
    ram_used_pct = round(min(100.0, (mem["ram_used_gb"] / ram_total) * 100.0), 1)
    pressure_level, reasons = _compute_pressure(
        ram_used_pct=ram_used_pct,
        swap_used_gb=mem["swap_used_gb"],
        gpu_pct=gpu["gpu_utilization_pct"],
        thermal=thermal,
    )
    if pressure_level == "critical":
        vrm_fps = 0
    elif pressure_level == "high":
        vrm_fps = 15
    elif pressure_level == "elevated":
        vrm_fps = 30
    else:
        vrm_fps = 60

    return SystemSnapshot(
        timestamp=now,
        platform=f"{sys_name} {platform.machine()}",
        cpu_cores=cores,
        cpu_pct=cpu_pct,
        load_avg=load_avg,
        gpu_utilization_pct=gpu["gpu_utilization_pct"],
        gpu_renderer_pct=gpu["gpu_renderer_pct"],
        gpu_tiler_pct=gpu["gpu_tiler_pct"],
        gpu_in_use_gb=gpu["gpu_in_use_gb"],
        gpu_alloc_gb=gpu["gpu_alloc_gb"],
        ram_total_gb=mem["ram_total_gb"],
        ram_used_gb=mem["ram_used_gb"],
        ram_available_gb=mem["ram_available_gb"],
        ram_used_pct=ram_used_pct,
        ram_wired_gb=mem["ram_wired_gb"],
        ram_compressed_gb=mem["ram_compressed_gb"],
        swap_total_gb=mem["swap_total_gb"],
        swap_used_gb=mem["swap_used_gb"],
        thermal_state=thermal,
        pressure_level=pressure_level,
        pressure_reasons=reasons,
        vrm_recommended_fps=vrm_fps,
        top_processes=top_procs,
    )


class SystemMonitor:
    """Continuous background monitor with 60-sample sparkline ring buffer and Pressure Guard hooks."""

    def __init__(
        self,
        *,
        interval_s: float = 3.0,
        history_size: int = 60,
        on_pressure: Callable[[SystemSnapshot], str | None] | None = None,
        on_sample: Callable[[SystemSnapshot], None] | None = None,
    ) -> None:
        self._interval_s = max(1.0, float(interval_s))
        self._on_pressure = on_pressure
        self._on_sample = on_sample
        self._lock = threading.RLock()
        self._history: deque[dict[str, Any]] = deque(maxlen=max(10, int(history_size)))
        self._actions: deque[PressureAction] = deque(maxlen=25)
        self._latest: SystemSnapshot | None = None
        self._last_relief_at: float = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> "SystemMonitor":
        if self._thread is not None and self._thread.is_alive():
            return self
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="jaeger-sysmon", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def sample_now(self) -> SystemSnapshot:
        snap = probe_system_snapshot()
        with self._lock:
            self._latest = snap
            self._history.append({
                "t": round(snap.timestamp, 1),
                "cpu": snap.cpu_pct,
                "gpu": snap.gpu_utilization_pct,
                "ram": snap.ram_used_pct,
                "swap": snap.swap_used_gb,
            })
        if self._on_sample is not None:
            try:
                self._on_sample(snap)
            except (RuntimeError, ValueError, TypeError, OSError) as exc:
                logger.warning("sysmon on_sample callback failed: %s", exc)
        if snap.pressure_level in ("high", "critical") and self._on_pressure is not None:
            now = time.time()
            # Avoid thrashing relief hooks: at most once every 30s
            if now - self._last_relief_at >= 30.0:
                self._last_relief_at = now
                try:
                    detail = self._on_pressure(snap)
                    if detail:
                        with self._lock:
                            self._actions.append(
                                PressureAction(
                                    timestamp=now,
                                    level=snap.pressure_level,
                                    action="auto_throttle",
                                    detail=detail,
                                )
                            )
                except (RuntimeError, ValueError, TypeError, OSError) as exc:
                    logger.warning("sysmon on_pressure callback failed: %s", exc)
        return snap

    def record_action(self, *, level: str, action: str, detail: str) -> None:
        with self._lock:
            self._actions.append(PressureAction(timestamp=time.time(), level=level, action=action, detail=detail))

    def snapshot_payload(self, *, fresh: bool = False) -> dict[str, Any]:
        with self._lock:
            snap = self._latest
        if snap is None or fresh or (time.time() - snap.timestamp > self._interval_s * 3):
            snap = self.sample_now()
        with self._lock:
            hist = list(self._history)
            acts = [a.to_dict() for a in self._actions]
        return {
            "ok": True,
            "current": snap.to_dict(),
            "history": hist,
            "guard_actions": acts,
        }

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.sample_now()
            except (RuntimeError, ValueError, TypeError, OSError) as exc:
                logger.warning("sysmon sample loop error: %s", exc)
            self._stop.wait(self._interval_s)
