"""Battery & Power Management subsystem implementing jaeger_contracts.PowerManagerPort.

Key Droid OS power invariants:
1. Honest telemetry: when no verified OS battery or station telemetry is available (or
   readings go stale), report ``tier=DroidPowerTier.UNKNOWN``, ``telemetry_known=False`` —
   NEVER fabricate optimistic healthy power.
2. Runtime estimation from measured draw: ``estimated_runtime_min = (usable_wh * pct/100) / watts * 60``
   minus configured orderly-shutdown reserve.
3. Progressive load-shedding state machine (``NORMAL -> ECO -> LOW_POWER -> CRITICAL_SHUTDOWN``)
   firing registered callbacks to throttle vision, unload heavy models, park permitted
   actuators, checkpoint SQLite WAL, and initiate orderly host shutdown.
"""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from jaeger_contracts import DroidPowerTier, PowerSnapshot
import logging

logger = logging.getLogger(__name__)


def _probe_host_battery() -> PowerSnapshot:
    """Inspect native macOS (pmset) or Linux (/sys/class/power_supply) power status."""
    now = time.time()
    sys_name = platform.system()
    if sys_name == "Darwin":
        try:
            out = subprocess.check_output(["pmset", "-g", "batt"], text=True, timeout=1.5)
            m_pct = re.search(r"(\d+)%", out)
            if not m_pct:
                # Desktop Mac (e.g., Mac Studio) on AC/battery station with no USB-HID UPS
                return PowerSnapshot(
                    tier=DroidPowerTier.UNKNOWN,
                    source="ac" if "AC Power" in out else "unknown",
                    telemetry_known=False,
                    driver="macos_pmset",
                    ts_wall=now,
                    note="No internal battery or USB-HID UPS telemetry detected; external station state unknown.",
                )
            pct = float(m_pct.group(1))
            charging = "charging" in out.lower() and "discharging" not in out.lower()
            source = "ac" if "AC Power" in out else "battery"
            m_rem = re.search(r"(\d+):(\d+)\s+remaining", out)
            rem_min = (int(m_rem.group(1)) * 60 + int(m_rem.group(2))) if m_rem else None
            return PowerSnapshot(
                tier=DroidPowerTier.NORMAL,
                source=source,
                telemetry_known=True,
                percent=pct,
                estimated_runtime_min=float(rem_min) if rem_min is not None else None,
                charging=charging,
                driver="macos_pmset",
                ts_wall=now,
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("_probe_host_battery: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            return PowerSnapshot(
                tier=DroidPowerTier.UNKNOWN,
                source="unknown",
                telemetry_known=False,
                driver="macos_pmset",
                ts_wall=now,
                note=f"pmset_probe_failed:{exc}",
            )

    if sys_name == "Linux":
        base = Path("/sys/class/power_supply")
        if base.is_dir():
            for dev in sorted(base.iterdir()):
                cap_file = dev / "capacity"
                if cap_file.is_file():
                    try:
                        pct = float(cap_file.read_text(encoding="utf-8").strip())
                        st_text = (dev / "status").read_text(encoding="utf-8").strip().lower() if (dev / "status").is_file() else ""
                        power_uw = float((dev / "power_now").read_text(encoding="utf-8").strip()) if (dev / "power_now").is_file() else None
                        watts = round(power_uw / 1_000_000.0, 2) if power_uw and power_uw > 0 else None
                        return PowerSnapshot(
                            tier=DroidPowerTier.NORMAL,
                            source="ac" if st_text in ("charging", "full") else "battery",
                            telemetry_known=True,
                            percent=pct,
                            watts_draw=watts,
                            charging=st_text == "charging",
                            driver=f"linux_sysfs:{dev.name}",
                            ts_wall=now,
                        )
                    except Exception as exc:  # noqa: BLE001
                        logger.debug("_probe_host_battery: suppressed %s: %s", type(exc).__name__, exc, exc_info=True)
                        continue
    return PowerSnapshot(
        tier=DroidPowerTier.UNKNOWN,
        source="unknown",
        telemetry_known=False,
        driver="host_probe",
        ts_wall=now,
        note="No host battery telemetry available.",
    )


class SimulatedPowerDriver:
    """Deterministic simulated battery/power-station driver for A07 and load-shedding tests."""

    def __init__(
        self,
        *,
        percent: float | None = 100.0,
        watts_draw: float = 65.0,
        usable_wh: float = 1000.0,
        charging: bool = False,
        telemetry_known: bool = True,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._lock = threading.RLock()
        self._percent = 0.0 if percent is None else float(percent)
        self._watts_draw = float(watts_draw)
        self._usable_wh = float(usable_wh)
        self._charging = bool(charging)
        self._telemetry_known = bool(telemetry_known) and (percent is not None)
        self._clock = clock
        self._sample_ts = clock()

    def set_state(
        self,
        *,
        percent: float | None = None,
        watts_draw: float | None = None,
        usable_wh: float | None = None,
        charging: bool | None = None,
        telemetry_known: bool | None = None,
        sample_ts: float | None = None,
    ) -> None:
        with self._lock:
            if percent is not None:
                self._percent = max(0.0, min(100.0, float(percent)))
            if watts_draw is not None:
                self._watts_draw = max(0.0, float(watts_draw))
            if usable_wh is not None:
                self._usable_wh = max(0.0, float(usable_wh))
            if charging is not None:
                self._charging = bool(charging)
            if telemetry_known is not None:
                self._telemetry_known = bool(telemetry_known)
            self._sample_ts = self._clock() if sample_ts is None else float(sample_ts)

    def read(self) -> PowerSnapshot:
        with self._lock:
            if not self._telemetry_known:
                return PowerSnapshot(
                    tier=DroidPowerTier.UNKNOWN,
                    source="unknown",
                    telemetry_known=False,
                    driver="simulated_power",
                    ts_wall=self._sample_ts,
                    note="Simulated telemetry unavailable.",
                )
            rem_min = None
            if self._watts_draw > 0.1 and self._usable_wh > 0.0:
                rem_wh = self._usable_wh * (self._percent / 100.0)
                rem_min = round((rem_wh / self._watts_draw) * 60.0, 1)
            return PowerSnapshot(
                tier=DroidPowerTier.NORMAL,
                source="ac" if self._charging else "station",
                telemetry_known=True,
                percent=self._percent,
                watts_draw=self._watts_draw,
                usable_wh=self._usable_wh,
                estimated_runtime_min=rem_min,
                charging=self._charging,
                driver="simulated_power",
                ts_wall=self._sample_ts,
            )


class StationFilePowerDriver:
    """Reads external battery station telemetry from a local JSON file written by a UPS/BMS bridge."""

    def __init__(self, path: Path | str, *, usable_wh: float | None = None) -> None:
        self._path = Path(path).expanduser()
        self._usable_wh = usable_wh

    def read(self) -> PowerSnapshot:
        if not self._path.is_file():
            return PowerSnapshot(
                tier=DroidPowerTier.UNKNOWN,
                source="unknown",
                telemetry_known=False,
                driver="station_file",
                note=f"Telemetry file not found: {self._path}",
            )
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(data, Mapping) or "percent" not in data:
                raise ValueError("missing percent field")
            pct = max(0.0, min(100.0, float(data["percent"])))
            watts = float(data["watts_draw"]) if data.get("watts_draw") is not None else None
            usable = float(data.get("usable_wh") or self._usable_wh or 0.0) or None
            rem = None
            if watts and watts > 0.1 and usable:
                rem = round(((usable * (pct / 100.0)) / watts) * 60.0, 1)
            return PowerSnapshot(
                tier=DroidPowerTier.NORMAL,
                source=str(data.get("source") or "station"),
                telemetry_known=True,
                percent=pct,
                watts_draw=watts,
                usable_wh=usable,
                estimated_runtime_min=rem,
                charging=bool(data.get("charging", False)),
                driver="station_file",
                ts_wall=float(data.get("ts_wall") or self._path.stat().st_mtime),
            )
        except Exception as exc:  # noqa: BLE001
            logger.debug("read: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            return PowerSnapshot(
                tier=DroidPowerTier.UNKNOWN,
                source="unknown",
                telemetry_known=False,
                driver="station_file",
                note=f"station_parse_error:{exc}",
            )


class PowerManager:
    """Classifies power tiers, estimates runtime with shutdown reserve, and runs load-shedding hooks."""

    def __init__(
        self,
        *,
        driver: Any = None,
        eco_pct: float = 35.0,
        low_power_pct: float = 20.0,
        critical_shutdown_pct: float = 10.0,
        shutdown_reserve_min: float = 5.0,
        stale_after_s: float = 30.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._lock = threading.RLock()
        self._driver = driver
        self._eco_pct = float(eco_pct)
        self._low_power_pct = float(low_power_pct)
        self._critical_pct = float(critical_shutdown_pct)
        self._shutdown_reserve_min = max(0.0, float(shutdown_reserve_min))
        self._stale_after_s = max(1.0, float(stale_after_s))
        self._clock = clock
        self._last_snapshot = PowerSnapshot()
        self._last_tier = DroidPowerTier.UNKNOWN
        self._hooks: list[tuple[str, Callable[[DroidPowerTier, PowerSnapshot], None]]] = []
        self._transitions: list[dict[str, Any]] = []

    def register_shedding_hook(
        self,
        name: str,
        hook: Callable[[DroidPowerTier, PowerSnapshot], None],
    ) -> None:
        with self._lock:
            self._hooks.append((name, hook))

    def _classify(self, raw: PowerSnapshot, now: float) -> PowerSnapshot:
        age = max(0.0, now - float(raw.ts_wall or 0.0))
        stale = (not raw.telemetry_known) or (age > self._stale_after_s)
        if not raw.telemetry_known or raw.percent is None or stale:
            return PowerSnapshot(
                tier=DroidPowerTier.UNKNOWN,
                source=raw.source if not stale else "unknown",
                telemetry_known=False,
                percent=raw.percent if raw.telemetry_known else None,
                watts_draw=raw.watts_draw,
                usable_wh=raw.usable_wh,
                estimated_runtime_min=None,
                charging=raw.charging,
                stale=stale,
                driver=raw.driver,
                ts_wall=raw.ts_wall,
                note=raw.note or ("stale_power_telemetry" if stale else "unknown_power_telemetry"),
            )
        pct = float(raw.percent)
        if raw.charging:
            tier = DroidPowerTier.NORMAL
        elif pct <= self._critical_pct:
            tier = DroidPowerTier.CRITICAL_SHUTDOWN
        elif pct <= self._low_power_pct:
            tier = DroidPowerTier.LOW_POWER
        elif pct <= self._eco_pct:
            tier = DroidPowerTier.ECO
        else:
            tier = DroidPowerTier.NORMAL
        usable_min = raw.estimated_runtime_min
        if usable_min is not None:
            usable_min = round(max(0.0, usable_min - self._shutdown_reserve_min), 1)
        return PowerSnapshot(
            tier=tier,
            source=raw.source,
            telemetry_known=True,
            percent=pct,
            watts_draw=raw.watts_draw,
            usable_wh=raw.usable_wh,
            estimated_runtime_min=usable_min,
            charging=raw.charging,
            stale=False,
            driver=raw.driver,
            ts_wall=raw.ts_wall,
            note=raw.note,
        )

    def sample(self) -> PowerSnapshot:
        now = self._clock()
        raw = self._driver.read() if self._driver is not None else _probe_host_battery()
        classified = self._classify(raw, now)
        hooks_to_run: list[tuple[str, Callable[[DroidPowerTier, PowerSnapshot], None]]] = []
        with self._lock:
            prev = self._last_tier
            self._last_snapshot = classified
            if classified.tier != prev:
                self._last_tier = classified.tier
                self._transitions.append({
                    "from": prev.value,
                    "to": classified.tier.value,
                    "percent": classified.percent,
                    "ts": now,
                })
                self._transitions = self._transitions[-50:]
                hooks_to_run = list(self._hooks)
        for _name, fn in hooks_to_run:
            try:
                fn(classified.tier, classified)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        return classified

    def status(self) -> Mapping[str, Any]:
        snap = self.sample()
        with self._lock:
            return {
                **snap.to_dict(),
                "thresholds": {
                    "eco_pct": self._eco_pct,
                    "low_power_pct": self._low_power_pct,
                    "critical_shutdown_pct": self._critical_pct,
                    "shutdown_reserve_min": self._shutdown_reserve_min,
                    "stale_after_s": self._stale_after_s,
                },
                "transitions": list(self._transitions[-10:]),
            }


__all__ = [
    "PowerManager",
    "SimulatedPowerDriver",
    "StationFilePowerDriver",
]
