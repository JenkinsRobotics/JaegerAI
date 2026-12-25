"""Tests for local-only Apple Health XML workout export parser (synthetic XML only)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from jaeger_authority import TaintLabel, TaintPolicy, TaintSet, TaintViolationError
from jaeger_macos.health_export import (
    HEALTH_TAINT_LABELS,
    parse_apple_health_workouts,
)

_SYNTHETIC_EXPORT_XML = """\
<?xml version="1.0" encoding="UTF-8"?>
<HealthData locale="en_US">
  <ExportDate value="2026-04-01 10:00:00 -0700"/>
  <Me HKCharacteristicTypeIdentifierDateOfBirth="1990-01-01"/>
  <Record type="HKQuantityTypeIdentifierHeartRate" value="72" startDate="2026-03-30 08:00:00 -0700"/>
  <Workout workoutActivityType="HKWorkoutActivityTypeRunning"
           duration="32.5"
           durationUnit="min"
           totalDistance="5.25"
           totalDistanceUnit="km"
           totalEnergyBurned="410.5"
           totalEnergyBurnedUnit="kcal"
           sourceName="Synthetic Watch"
           startDate="2026-03-28 07:15:00 -0700"
           endDate="2026-03-28 07:47:30 -0700"/>
  <Workout workoutActivityType="HKWorkoutActivityTypeTraditionalStrengthTraining"
           duration="2700"
           durationUnit="s"
           sourceName="Synthetic Fitness"
           startDate="2026-03-31 18:00:00 -0700"
           endDate="2026-03-31 18:45:00 -0700">
    <WorkoutStatistics type="HKQuantityTypeIdentifierActiveEnergyBurned"
                       sum="1255.2"
                       unit="kJ"/>
  </Workout>
  <Workout workoutActivityType="HKWorkoutActivityTypeCycling"
           duration="1.5"
           durationUnit="hr"
           sourceName="Synthetic Bike"
           startDate="2026-04-01 06:30:00 -0700"
           endDate="2026-04-01 08:00:00 -0700">
    <WorkoutStatistics type="HKQuantityTypeIdentifierDistanceCycling"
                       sum="10.0"
                       unit="mi"/>
  </Workout>
</HealthData>
"""


def test_parse_synthetic_workouts_extracts_approved_fields_without_inventing_zeros(tmp_path: Path) -> None:
    xml_path = tmp_path / "export.xml"
    xml_path.write_text(_SYNTHETIC_EXPORT_XML, encoding="utf-8")

    result = parse_apple_health_workouts(xml_path)
    assert result.status == "ok"
    assert result.cloud_upload_allowed is False
    assert result.taint_labels == ["health", "user_private"]
    assert len(result.workouts) == 3

    run, lift, bike = result.workouts
    assert run.workout_activity_type == "Running"
    assert run.duration_min == 32.5
    assert run.total_distance_km == 5.25
    assert run.total_energy_kcal == 410.5
    assert run.source_name == "Synthetic Watch"

    # Strength training had no distance: MUST remain None, never invented 0.0
    assert lift.workout_activity_type == "TraditionalStrengthTraining"
    assert lift.duration_min == 45.0
    assert lift.total_distance_km is None
    assert lift.total_energy_kcal == pytest.approx(300.0, rel=1e-3)

    # Cycling had no energy: MUST remain None; miles converted to km
    assert bike.workout_activity_type == "Cycling"
    assert bike.duration_min == 90.0
    assert bike.total_energy_kcal is None
    assert bike.total_distance_km == pytest.approx(16.0934, rel=1e-4)

    payload = result.to_dict()
    assert payload["status"] == "ok"
    assert payload["workout_count"] == 3
    assert payload["taint_labels"] == list(HEALTH_TAINT_LABELS)
    assert payload["cloud_upload_allowed"] is False
    for entry in payload["workouts"]:
        assert entry["taint_labels"] == ["health", "user_private"]
        assert entry["cloud_upload_allowed"] is False


def test_parse_since_filter_and_limit(tmp_path: Path) -> None:
    xml_path = tmp_path / "export.xml"
    xml_path.write_text(_SYNTHETIC_EXPORT_XML, encoding="utf-8")

    since = datetime(2026, 3, 30, 0, 0, tzinfo=timezone.utc)
    res = parse_apple_health_workouts(xml_path, since=since)
    assert res.status == "ok"
    assert [w.workout_activity_type for w in res.workouts] == [
        "TraditionalStrengthTraining",
        "Cycling",
    ]

    limited = parse_apple_health_workouts(xml_path, since=since, limit=1)
    assert len(limited.workouts) == 1


def test_unavailable_and_denied_states_never_invent_zeros(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # No path
    none_res = parse_apple_health_workouts(None)
    assert none_res.status == "unavailable"
    assert none_res.to_dict()["workout_count"] is None
    assert none_res.to_dict()["taint_labels"] == ["health", "user_private"]
    assert none_res.to_dict()["cloud_upload_allowed"] is False

    # Missing file
    missing = parse_apple_health_workouts(tmp_path / "does_not_exist.xml")
    assert missing.status == "unavailable"
    assert missing.reason == "export_file_not_found"
    assert missing.to_dict()["workout_count"] is None

    # Malformed XML
    bad_xml = tmp_path / "broken.xml"
    bad_xml.write_text("<HealthData><Workout", encoding="utf-8")
    malformed = parse_apple_health_workouts(bad_xml)
    assert malformed.status == "unavailable"
    assert malformed.reason == "invalid_xml"

    # Explicit deny on ~/Library/Health
    forbidden_path = Path.home() / "Library" / "Health" / "healthdb_secure.sqlite"
    denied = parse_apple_health_workouts(forbidden_path)
    assert denied.status == "denied"
    assert denied.reason == "system_health_directory_forbidden"
    assert denied.to_dict()["workout_count"] is None

    # PermissionError -> denied
    locked_xml = tmp_path / "locked.xml"
    locked_xml.write_text(_SYNTHETIC_EXPORT_XML, encoding="utf-8")
    real_open = Path.open

    def _deny_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        if self == locked_xml:
            raise PermissionError("Operation not permitted")
        return real_open(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", _deny_open)
    perm_denied = parse_apple_health_workouts(locked_xml)
    assert perm_denied.status == "denied"
    assert perm_denied.reason == "permission_denied"


def test_health_taint_labels_blocked_by_authority_taint_policy(tmp_path: Path) -> None:
    xml_path = tmp_path / "export.xml"
    xml_path.write_text(_SYNTHETIC_EXPORT_XML, encoding="utf-8")
    payload = parse_apple_health_workouts(xml_path).to_dict()

    taint_set = TaintSet.from_labels(*(TaintLabel(lbl) for lbl in payload["taint_labels"]))
    policy = TaintPolicy()
    for sink in ("cloud_prompt", "external_channel", "analytics", "public_artifact"):
        with pytest.raises(TaintViolationError):
            policy.enforce(sink, taint_set)
