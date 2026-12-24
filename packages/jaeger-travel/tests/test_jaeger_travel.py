"""Comprehensive tests for jaeger-travel (SQLite WAL itinerary, timezone timeline, conflicts, packing)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from jaeger_travel import (
    AUTO_BOOKING_ENABLED,
    AutoBookingForbiddenError,
    TravelPlanner,
    TravelStore,
)


def test_wal_mode_and_fail_closed_booking(tmp_path: Path) -> None:
    assert AUTO_BOOKING_ENABLED is False
    db_file = tmp_path / "travel.db"
    with TravelStore(db_file) as store:
        assert store.journal_mode == "wal"
        trip = store.create_trip("London Summit", "London", "2026-07-10", "2026-07-14", home_timezone="America/New_York")
        with pytest.raises(AutoBookingForbiddenError):
            store.execute_auto_booking(trip.trip_id, "Flight JFK-LHR")

        # Reversed segment in UTC is rejected
        with pytest.raises(ValueError):
            store.add_segment(
                trip.trip_id,
                "flight",
                "Invalid Flight",
                "2026-07-10T18:00:00",
                "America/New_York",
                "2026-07-10T17:00:00",
                "America/New_York",
            )

    with TravelStore(db_file) as reopened:
        assert len(reopened.list_trips()) == 1


def test_cross_timezone_timeline_and_confirmations(tmp_path: Path) -> None:
    with TravelStore(tmp_path / "timeline.db") as store:
        trip = store.create_trip(
            "London Conference",
            "London, UK",
            "2026-07-10",
            "2026-07-14",
            home_timezone="America/New_York",
        )
        # Overnight transatlantic flight: JFK 20:00 EDT (00:00Z next day) -> LHR 08:00 BST (07:00Z) = 420 min
        f1 = store.add_segment(
            trip.trip_id,
            "flight",
            "Flight BA174",
            "2026-07-10T20:00:00",
            "America/New_York",
            "2026-07-11T08:00:00",
            "Europe/London",
            provider="British Airways",
            confirmation_code="BA7K9Q",
            origin="JFK",
            destination="LHR",
        )
        # Ground transport from LHR at 09:30 BST -> 10:15 BST (90 min after landing)
        g1 = store.add_segment(
            trip.trip_id,
            "ground_transport",
            "Heathrow Express",
            "2026-07-11T09:30:00",
            "Europe/London",
            "2026-07-11T10:15:00",
            "Europe/London",
            provider="Heathrow Express",
            confirmation_code="HEX123",
            origin="LHR",
            destination="Paddington",
        )
        # Lodging stay spanning July 11..14 BST
        h1 = store.add_segment(
            trip.trip_id,
            "lodging",
            "Central Station Hotel",
            "2026-07-11T15:00:00",
            "Europe/London",
            "2026-07-14T11:00:00",
            "Europe/London",
            provider="HotelCo",
            confirmation_code="HTL9988",
            location="Paddington, London",
        )

        planner = TravelPlanner(store)
        timeline = planner.build_timeline(trip.trip_id, display_timezone="UTC")
        assert [e.segment_id for e in timeline] == [f1.segment_id, g1.segment_id, h1.segment_id]
        assert timeline[0].duration_minutes == 420
        assert timeline[0].start_utc == "2026-07-11T00:00:00+00:00"
        assert timeline[0].end_utc == "2026-07-11T07:00:00+00:00"
        assert timeline[1].gap_from_previous_minutes == 90

        # No conflicts in this clean itinerary
        assert planner.detect_conflicts(trip.trip_id) == []

        brief = planner.trip_brief(trip.trip_id)
        assert brief["advisory_only"] is True
        assert brief["auto_booking_enabled"] is False
        assert {c["confirmation_code"] for c in brief["confirmations"]} == {"BA7K9Q", "HEX123", "HTL9988"}


def test_conflict_detection_overlaps_tight_connection_mismatch_and_dates(tmp_path: Path) -> None:
    with TravelStore(tmp_path / "conflicts.db") as store:
        trip = store.create_trip("Multi-City", "Chicago / Denver", "2026-08-01", "2026-08-03", home_timezone="America/Chicago")

        # Flight 1: ORD 08:00 CDT -> DEN 09:30 MDT (10:30 CDT)
        store.add_segment(
            trip.trip_id,
            "flight",
            "Flight 101",
            "2026-08-01T08:00:00",
            "America/Chicago",
            "2026-08-01T09:30:00",
            "America/Denver",
            origin="ORD",
            destination="DEN",
        )
        # Flight 2: tight 20-minute connection AND wrong departure airport (COS != DEN)
        store.add_segment(
            trip.trip_id,
            "flight",
            "Flight 202",
            "2026-08-01T09:50:00",
            "America/Denver",
            "2026-08-01T11:30:00",
            "America/Denver",
            origin="COS",
            destination="SLC",
        )
        # Overlapping activity during Flight 2
        store.add_segment(
            trip.trip_id,
            "activity",
            "Client Lunch",
            "2026-08-01T11:00:00",
            "America/Denver",
            "2026-08-01T12:30:00",
            "America/Denver",
        )
        # Two overlapping lodging bookings (second also extends outside trip end_date)
        store.add_segment(
            trip.trip_id,
            "lodging",
            "Downtown Inn",
            "2026-08-01T15:00:00",
            "America/Denver",
            "2026-08-03T11:00:00",
            "America/Denver",
        )
        store.add_segment(
            trip.trip_id,
            "lodging",
            "Mountain Lodge",
            "2026-08-02T15:00:00",
            "America/Denver",
            "2026-08-05T11:00:00",
            "America/Denver",
        )

        planner = TravelPlanner(store)
        conflicts = planner.detect_conflicts(trip.trip_id, min_connection_minutes=45)
        types = [c.conflict_type for c in conflicts]
        assert types.count("overlap") == 2  # flight/activity + lodging/lodging
        assert "tight_connection" in types
        assert "location_mismatch" in types
        assert "outside_trip_dates" in types


def test_customizable_packing_checklist_and_idempotency(tmp_path: Path) -> None:
    with TravelStore(tmp_path / "packing.db") as store:
        trip = store.create_trip("Tokyo Business Trip", "Tokyo", "2026-11-01", "2026-11-05", home_timezone="America/Los_Angeles")
        store.add_segment(
            trip.trip_id,
            "flight",
            "Flight NH105",
            "2026-11-01T12:00:00",
            "America/Los_Angeles",
            "2026-11-02T16:30:00",
            "Asia/Tokyo",
            origin="LAX",
            destination="HND",
        )

        planner = TravelPlanner(store)
        items = planner.generate_packing_checklist(
            trip.trip_id,
            climate="rainy",
            international=True,
            business=True,
            extra_items=[{"name": "Pocket Wi-Fi voucher", "category": "electronics", "quantity": 1, "required": True}],
        )
        names = {item.name for item in items}
        assert "Passport" in names
        assert "Waterproof rain jacket" in names
        assert "Laptop & power adapter" in names
        assert "Pocket Wi-Fi voucher" in names
        assert "Boarding passes & confirmation codes" in names

        # Calling again is idempotent (no duplicate packing items)
        items_again = planner.generate_packing_checklist(
            trip.trip_id,
            climate="rainy",
            international=True,
            business=True,
            extra_items=[{"name": "Pocket Wi-Fi voucher", "category": "electronics"}],
        )
        assert len(items_again) == len(items)

        # Check off an item and verify packing progress
        passport = next(item for item in items if item.name == "Passport")
        store.set_packing_item_packed(passport.item_id, True)
        progress = planner.packing_progress(trip.trip_id)
        assert progress["packed_items"] == 1
        assert "Passport" not in progress["missing_required"]
        assert progress["completion_pct"] > 0.0


def test_package_layering_isolation() -> None:
    forbidden = {"jaeger_ai", "jaeger_agent", "jaeger_os", "jaeger_gateway"}
    src_root = Path(__file__).resolve().parents[1] / "src"
    for py_file in sorted(src_root.rglob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                imported.add(node.module.split(".")[0])
        assert not (imported & forbidden), f"{py_file} has forbidden imports: {imported & forbidden}"
