"""Strictly local-only, explicit-path-only Apple Health XML workout parser.

Adapted from OpenJarvis Contributors (Stanford Hazy Research / Scaling
Intelligence Lab, Apache License, Version 2.0) with JaegerAI's fail-closed
privacy invariants:
- NEVER touches ``~/Library/Health/`` automatically (explicitly denied).
- NEVER uploads or transmits health data (``cloud_upload_allowed=False``).
- Extracts ONLY approved workout summary records via streaming ``iterparse``.
- Distinguishes ``status: "ok" | "unavailable" | "denied"`` and NEVER invents
  zeros for missing fields or missing files.
- Stamps every payload with ``taint_labels: ["health", "user_private"]``.
"""

from __future__ import annotations

import logging
import math
import os
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

logger = logging.getLogger(__name__)

HEALTH_TAINT_LABELS: tuple[str, str] = ("health", "user_private")

HealthExportStatus = Literal["ok", "unavailable", "denied"]

_ENERGY_STAT_TYPE = "HKQuantityTypeIdentifierActiveEnergyBurned"
_DISTANCE_STAT_PREFIX = "HKQuantityTypeIdentifierDistance"


def _parse_health_date(raw: str) -> datetime | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M:%S %z")
    except ValueError:
        try:
            return datetime.fromisoformat(text)
        except ValueError as exc:
            logger.debug("Ignoring unparseable Apple Health timestamp %r: %s", text, exc)
            return None


def _is_before_since(start: datetime, since: datetime | None) -> bool:
    if since is None:
        return False
    aware_since = since if since.tzinfo is not None else since.replace(tzinfo=timezone.utc)
    aware_start = start if start.tzinfo is not None else start.replace(tzinfo=timezone.utc)
    return aware_start < aware_since


def _to_optional_float(raw: str | None) -> float | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        val = float(cleaned)
    except ValueError as exc:
        logger.debug("Ignoring non-numeric Apple Health value %r: %s", cleaned, exc)
        return None
    return val if math.isfinite(val) else None


def _convert_duration_to_minutes(value: float | None, unit: str | None) -> float | None:
    if value is None:
        return None
    norm = (unit or "min").strip().lower()
    if norm in {"min", "minute", "minutes", "m"}:
        return round(value, 3)
    if norm in {"s", "sec", "second", "seconds"}:
        return round(value / 60.0, 3)
    if norm in {"hr", "hrs", "h", "hour", "hours"}:
        return round(value * 60.0, 3)
    return None


def _convert_energy_to_kcal(value: float | None, unit: str | None) -> float | None:
    if value is None:
        return None
    raw_unit = (unit or "kcal").strip()
    if raw_unit == "cal":
        return round(value / 1000.0, 3)
    norm = raw_unit.lower()
    if norm in {"kcal", "cal"}:
        return round(value, 3)
    if norm == "kj":
        return round(value / 4.184, 3)
    return None


def _convert_distance_to_km(value: float | None, unit: str | None) -> float | None:
    if value is None:
        return None
    norm = (unit or "km").strip().lower()
    if norm == "km":
        return round(value, 4)
    if norm in {"mi", "mile", "miles"}:
        return round(value * 1.60934, 4)
    if norm in {"m", "meter", "meters"}:
        return round(value / 1000.0, 4)
    return None


def _normalize_activity_type(raw: str | None) -> str:
    text = (raw or "").strip()
    if text.startswith("HKWorkoutActivityType"):
        return text[len("HKWorkoutActivityType"):]
    return text or "Unknown"


def _norm_path_for_guard(p: Path) -> str:
    s = os.path.normcase(os.path.normpath(str(p)))
    return s.casefold() if sys.platform == "darwin" else s


def _is_forbidden_system_health_path(path: Path) -> bool:
    """Fail-closed guard ensuring ~/Library/Health is never read automatically."""
    try:
        resolved = path.expanduser().resolve()
        forbidden_root = (Path.home() / "Library" / "Health").resolve()
    except OSError:
        return True
    for candidate in (path.expanduser(), resolved):
        cand_norm = _norm_path_for_guard(candidate)
        forb_norm = _norm_path_for_guard(forbidden_root)
        if cand_norm == forb_norm or cand_norm.startswith(forb_norm + os.sep):
            return True
    return False


@dataclass(frozen=True)
class WorkoutSummaryRecord:
    """Approved Apple Health workout summary record with taint metadata."""

    workout_activity_type: str
    duration_min: float | None
    start_date: str
    end_date: str | None
    total_energy_kcal: float | None
    total_distance_km: float | None
    source_name: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "workout_activity_type": self.workout_activity_type,
            "duration_min": self.duration_min,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "total_energy_kcal": self.total_energy_kcal,
            "total_distance_km": self.total_distance_km,
            "source_name": self.source_name,
            "taint_labels": list(HEALTH_TAINT_LABELS),
            "cloud_upload_allowed": False,
        }


@dataclass(frozen=True)
class HealthExportResult:
    """Result envelope for local Apple Health XML workout extraction."""

    status: HealthExportStatus
    workouts: tuple[WorkoutSummaryRecord, ...] = ()
    reason: str | None = None
    source_path: str | None = None

    @property
    def taint_labels(self) -> list[str]:
        return list(HEALTH_TAINT_LABELS)

    @property
    def cloud_upload_allowed(self) -> bool:
        return False

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "reason": self.reason,
            "source_path": self.source_path,
            "workout_count": len(self.workouts) if self.status == "ok" else None,
            "workouts": [w.to_dict() for w in self.workouts],
            "taint_labels": list(HEALTH_TAINT_LABELS),
            "cloud_upload_allowed": False,
        }


def _extract_workout_record(elem: ET.Element) -> WorkoutSummaryRecord | None:
    start_raw = (elem.get("startDate") or "").strip()
    if not start_raw:
        return None

    duration_min = _convert_duration_to_minutes(
        _to_optional_float(elem.get("duration")),
        elem.get("durationUnit"),
    )
    energy_kcal = _convert_energy_to_kcal(
        _to_optional_float(elem.get("totalEnergyBurned")),
        elem.get("totalEnergyBurnedUnit"),
    )
    distance_km = _convert_distance_to_km(
        _to_optional_float(elem.get("totalDistance")),
        elem.get("totalDistanceUnit"),
    )

    # Newer Apple Health exports place totals inside child <WorkoutStatistics> tags.
    for child in elem:
        if child.tag != "WorkoutStatistics":
            continue
        stat_type = child.get("type") or ""
        if energy_kcal is None and stat_type == _ENERGY_STAT_TYPE:
            energy_kcal = _convert_energy_to_kcal(
                _to_optional_float(child.get("sum")),
                child.get("unit"),
            )
        elif distance_km is None and stat_type.startswith(_DISTANCE_STAT_PREFIX):
            distance_km = _convert_distance_to_km(
                _to_optional_float(child.get("sum")),
                child.get("unit"),
            )

    end_raw = (elem.get("endDate") or "").strip() or None
    source_raw = (elem.get("sourceName") or "").strip() or None

    return WorkoutSummaryRecord(
        workout_activity_type=_normalize_activity_type(elem.get("workoutActivityType")),
        duration_min=duration_min,
        start_date=start_raw,
        end_date=end_raw,
        total_energy_kcal=energy_kcal,
        total_distance_km=distance_km,
        source_name=source_raw,
    )


def parse_apple_health_workouts(
    export_path: str | Path | None,
    *,
    since: datetime | None = None,
    limit: int | None = 500,
) -> HealthExportResult:
    """Stream-parse approved workout summaries from an explicit local ``export.xml``.

    Never discovers or reads ``~/Library/Health/``. Returns ``status="unavailable"``
    when the path is missing or invalid, ``status="denied"`` when access is refused
    or points to ``~/Library/Health/``, and ``status="ok"`` on success.
    """
    if export_path is None or not str(export_path).strip():
        return HealthExportResult(
            status="unavailable",
            reason="no_explicit_export_path",
            source_path=None,
        )

    path = Path(export_path).expanduser()
    if _is_forbidden_system_health_path(path):
        return HealthExportResult(
            status="denied",
            reason="system_health_directory_forbidden",
            source_path=str(path),
        )

    if not path.exists() or not path.is_file():
        return HealthExportResult(
            status="unavailable",
            reason="export_file_not_found",
            source_path=str(path),
        )

    if limit is not None and limit <= 0:
        return HealthExportResult(status="ok", workouts=(), source_path=str(path))

    workouts: list[WorkoutSummaryRecord] = []
    try:
        with path.open("rb") as fh:
            root: ET.Element | None = None
            depth = 0
            for event, elem in ET.iterparse(fh, events=("start", "end")):
                if event == "start":
                    if root is None:
                        root = elem
                    depth += 1
                    continue
                depth -= 1
                if elem.tag == "Workout":
                    start_dt = _parse_health_date(elem.get("startDate") or "")
                    if start_dt is not None and not _is_before_since(start_dt, since):
                        record = _extract_workout_record(elem)
                        if record is not None:
                            workouts.append(record)
                    elem.clear()
                    if root is not None and depth == 1:
                        root.clear()
                    if limit is not None and len(workouts) >= limit:
                        break
                elif depth == 1:
                    elem.clear()
                    if root is not None:
                        root.clear()
    except PermissionError:
        logger.warning("Permission denied reading Apple Health export at %s", path)
        return HealthExportResult(
            status="denied",
            reason="permission_denied",
            source_path=str(path),
        )
    except ET.ParseError as exc:
        logger.warning("Malformed Apple Health XML at %s: %s", path, exc)
        return HealthExportResult(
            status="unavailable",
            reason="invalid_xml",
            source_path=str(path),
        )
    except OSError as exc:
        logger.warning("Could not read Apple Health export at %s: %s", path, exc)
        return HealthExportResult(
            status="unavailable",
            reason="io_error",
            source_path=str(path),
        )

    return HealthExportResult(
        status="ok",
        workouts=tuple(workouts),
        reason=None,
        source_path=str(path),
    )


__all__ = [
    "HEALTH_TAINT_LABELS",
    "HealthExportResult",
    "HealthExportStatus",
    "WorkoutSummaryRecord",
    "parse_apple_health_workouts",
]
