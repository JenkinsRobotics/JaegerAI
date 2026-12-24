"""Timezone-aware itinerary timeline builder, conflict detector, and customizable packing checklist."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from .store import (
    AUTO_BOOKING_ENABLED,
    ItinerarySegment,
    PackingItem,
    TravelStore,
    parse_aware_datetime,
)

_CLIMATE_ITEMS: dict[str, tuple[tuple[str, str, int, bool], ...]] = {
    "cold": (
        ("Insulated coat", "clothing", 1, True),
        ("Thermal base layers", "clothing", 2, True),
        ("Warm gloves and beanie", "accessories", 1, True),
    ),
    "warm": (
        ("Sunscreen", "toiletries", 1, True),
        ("Sunglasses", "accessories", 1, False),
        ("Breathable light layers", "clothing", 3, True),
    ),
    "rainy": (
        ("Waterproof rain jacket", "clothing", 1, True),
        ("Compact umbrella", "accessories", 1, True),
        ("Water-resistant footwear", "clothing", 1, True),
    ),
    "temperate": (
        ("Light jacket or sweater", "clothing", 1, True),
    ),
}


@dataclass(slots=True)
class TimelineEntry:
    segment_id: str
    segment_type: str
    title: str
    provider: str
    confirmation_code: str
    origin: str
    destination: str
    location: str
    start_local: str
    start_tz: str
    end_local: str
    end_tz: str
    start_utc: str
    end_utc: str
    start_display: str
    end_display: str
    display_tz: str
    duration_minutes: int
    gap_from_previous_minutes: int | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ItineraryConflict:
    conflict_type: str  # "overlap" | "tight_connection" | "location_mismatch" | "outside_trip_dates"
    severity: str  # "high" | "medium" | "low"
    segment_ids: list[str]
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class TravelPlanner:
    """Timezone-aware itinerary timeline builder, conflict detector, and packing assistant."""

    def __init__(self, store: TravelStore) -> None:
        self._store = store

    def build_timeline(
        self,
        trip_id: str,
        *,
        display_timezone: str | None = None,
    ) -> list[TimelineEntry]:
        trip = self._store.get_trip(trip_id)
        disp_tz_name = (display_timezone or trip.home_timezone or "UTC").strip()
        disp_tz = ZoneInfo(disp_tz_name)
        segments = self._store.list_segments(trip_id)

        entries: list[TimelineEntry] = []
        prev_end_utc: datetime | None = None

        for seg in segments:
            start_local = parse_aware_datetime(seg.start_at, seg.start_tz)
            end_local = parse_aware_datetime(seg.end_at, seg.end_tz)
            start_utc = start_local.astimezone(UTC)
            end_utc = end_local.astimezone(UTC)
            duration_min = round((end_utc - start_utc).total_seconds() / 60)
            gap_min: int | None = None
            if prev_end_utc is not None:
                gap_min = round((start_utc - prev_end_utc).total_seconds() / 60)

            entries.append(
                TimelineEntry(
                    segment_id=seg.segment_id,
                    segment_type=seg.segment_type,
                    title=seg.title,
                    provider=seg.provider,
                    confirmation_code=seg.confirmation_code,
                    origin=seg.origin,
                    destination=seg.destination,
                    location=seg.location,
                    start_local=start_local.isoformat(),
                    start_tz=seg.start_tz,
                    end_local=end_local.isoformat(),
                    end_tz=seg.end_tz,
                    start_utc=start_utc.isoformat(),
                    end_utc=end_utc.isoformat(),
                    start_display=start_utc.astimezone(disp_tz).isoformat(),
                    end_display=end_utc.astimezone(disp_tz).isoformat(),
                    display_tz=disp_tz_name,
                    duration_minutes=duration_min,
                    gap_from_previous_minutes=gap_min,
                )
            )
            if seg.segment_type != "lodging":
                prev_end_utc = end_utc

        return entries

    def detect_conflicts(
        self,
        trip_id: str,
        *,
        min_connection_minutes: int = 45,
    ) -> list[ItineraryConflict]:
        trip = self._store.get_trip(trip_id)
        trip_start = date.fromisoformat(trip.start_date)
        trip_end = date.fromisoformat(trip.end_date)
        segments = self._store.list_segments(trip_id)

        enriched: list[tuple[ItinerarySegment, datetime, datetime, datetime, datetime]] = []
        for seg in segments:
            s_loc = parse_aware_datetime(seg.start_at, seg.start_tz)
            e_loc = parse_aware_datetime(seg.end_at, seg.end_tz)
            enriched.append((seg, s_loc, e_loc, s_loc.astimezone(UTC), e_loc.astimezone(UTC)))

        conflicts: list[ItineraryConflict] = []

        # 1. Segment dates outside trip boundaries (checked in segment local calendar dates)
        for seg, s_loc, e_loc, _, _ in enriched:
            if s_loc.date() < trip_start or e_loc.date() > trip_end:
                conflicts.append(
                    ItineraryConflict(
                        conflict_type="outside_trip_dates",
                        severity="low",
                        segment_ids=[seg.segment_id],
                        message=(
                            f"{seg.title!r} ({s_loc.date().isoformat()} to {e_loc.date().isoformat()}) "
                            f"falls outside trip dates {trip.start_date}..{trip.end_date}"
                        ),
                    )
                )

        # 2. Overlapping lodging vs lodging, and non-lodging vs non-lodging
        lodging = [row for row in enriched if row[0].segment_type == "lodging"]
        non_lodging = [row for row in enriched if row[0].segment_type != "lodging"]

        for group in (lodging, non_lodging):
            for i in range(len(group)):
                seg_a, _, _, a_start, a_end = group[i]
                for j in range(i + 1, len(group)):
                    seg_b, _, _, b_start, b_end = group[j]
                    if b_start < a_end and a_start < b_end:
                        overlap_min = round((min(a_end, b_end) - max(a_start, b_start)).total_seconds() / 60)
                        conflicts.append(
                            ItineraryConflict(
                                conflict_type="overlap",
                                severity="high",
                                segment_ids=[seg_a.segment_id, seg_b.segment_id],
                                message=(
                                    f"{seg_a.title!r} overlaps with {seg_b.title!r} by {overlap_min} minutes"
                                ),
                            )
                        )

        # 3. Tight connections and origin/destination continuity for transport segments
        transport = [row for row in non_lodging if row[0].segment_type in {"flight", "ground_transport"}]
        for idx in range(len(transport) - 1):
            prev_seg, _, _, _, prev_end = transport[idx]
            next_seg, _, _, next_start, _ = transport[idx + 1]
            gap_min = round((next_start - prev_end).total_seconds() / 60)
            if 0 <= gap_min < min_connection_minutes:
                conflicts.append(
                    ItineraryConflict(
                        conflict_type="tight_connection",
                        severity="medium",
                        segment_ids=[prev_seg.segment_id, next_seg.segment_id],
                        message=(
                            f"Only {gap_min} minutes between {prev_seg.title!r} and {next_seg.title!r} "
                            f"(minimum {min_connection_minutes}m)"
                        ),
                    )
                )
            if (
                prev_seg.segment_type == "flight"
                and next_seg.segment_type == "flight"
                and prev_seg.destination
                and next_seg.origin
                and prev_seg.destination.strip().lower() != next_seg.origin.strip().lower()
            ):
                conflicts.append(
                    ItineraryConflict(
                        conflict_type="location_mismatch",
                        severity="medium",
                        segment_ids=[prev_seg.segment_id, next_seg.segment_id],
                        message=(
                            f"Flight {prev_seg.title!r} arrives at {prev_seg.destination!r}, "
                            f"but next flight {next_seg.title!r} departs from {next_seg.origin!r}"
                        ),
                    )
                )

        return conflicts

    def generate_packing_checklist(
        self,
        trip_id: str,
        *,
        climate: str = "temperate",
        international: bool = False,
        business: bool = False,
        extra_items: list[dict[str, Any]] | None = None,
        persist: bool = True,
    ) -> list[PackingItem]:
        trip = self._store.get_trip(trip_id)
        days = max(1, (date.fromisoformat(trip.end_date) - date.fromisoformat(trip.start_date)).days + 1)
        seg_types = {seg.segment_type for seg in self._store.list_segments(trip_id)}

        candidates: list[tuple[str, str, int, bool, str]] = [
            ("Government photo ID", "documents", 1, True, ""),
            ("Payment cards & local currency", "documents", 1, True, ""),
            ("Phone & charging cable", "electronics", 1, True, ""),
            ("Portable power bank", "electronics", 1, False, ""),
            ("Toothbrush & basic toiletries", "toiletries", 1, True, ""),
            ("Personal medications", "health", 1, True, ""),
            ("Everyday outfits", "clothing", min(days, 10), True, f"Scaled for {days}-day trip"),
            ("Underwear & socks", "clothing", min(days + 1, 12), True, ""),
            ("Sleepwear", "clothing", 1, False, ""),
        ]

        if "flight" in seg_types:
            candidates.append(("Boarding passes & confirmation codes", "documents", 1, True, ""))
            candidates.append(("Headphones", "electronics", 1, False, ""))
        if "ground_transport" in seg_types:
            candidates.append(("Driver's license / transit pass", "documents", 1, True, ""))

        climate_key = climate.strip().lower()
        if climate_key not in _CLIMATE_ITEMS:
            raise ValueError(f"Unsupported climate: {climate!r}; choose from {sorted(_CLIMATE_ITEMS)}")
        for name, cat, qty, req in _CLIMATE_ITEMS[climate_key]:
            candidates.append((name, cat, qty, req, f"For {climate_key} weather"))

        if international:
            candidates.extend(
                [
                    ("Passport", "documents", 1, True, "Check 6-month validity"),
                    ("Visa / entry documentation", "documents", 1, True, ""),
                    ("Universal travel power adapter", "electronics", 1, True, ""),
                ]
            )
        if business:
            candidates.extend(
                [
                    ("Laptop & power adapter", "electronics", 1, True, ""),
                    ("Business attire", "clothing", max(1, min(days, 4)), True, ""),
                ]
            )
        for item in extra_items or []:
            candidates.append(
                (
                    str(item["name"]),
                    str(item.get("category", "custom")),
                    int(item.get("quantity", 1)),
                    bool(item.get("required", True)),
                    str(item.get("notes", "")),
                )
            )

        if not persist:
            return [
                PackingItem(
                    item_id="",
                    trip_id=trip_id,
                    name=name,
                    category=cat,
                    quantity=qty,
                    packed=False,
                    required=req,
                    notes=notes,
                )
                for name, cat, qty, req, notes in candidates
            ]

        existing_names = {item.name.strip().lower() for item in self._store.list_packing_items(trip_id)}
        for name, cat, qty, req, notes in candidates:
            key = name.strip().lower()
            if key not in existing_names:
                self._store.add_packing_item(
                    trip_id,
                    name,
                    cat,
                    quantity=qty,
                    required=req,
                    notes=notes,
                )
                existing_names.add(key)

        return self._store.list_packing_items(trip_id)

    def packing_progress(self, trip_id: str) -> dict[str, Any]:
        items = self._store.list_packing_items(trip_id)
        total = len(items)
        packed = sum(1 for item in items if item.packed)
        missing_required = [item.name for item in items if item.required and not item.packed]
        pct = round((packed / total) * 100.0, 1) if total > 0 else 0.0
        return {
            "trip_id": trip_id,
            "total_items": total,
            "packed_items": packed,
            "completion_pct": pct,
            "missing_required": missing_required,
        }

    def trip_brief(self, trip_id: str, *, display_timezone: str | None = None) -> dict[str, Any]:
        trip = self._store.get_trip(trip_id)
        timeline = self.build_timeline(trip_id, display_timezone=display_timezone)
        conflicts = self.detect_conflicts(trip_id)
        confirmations = [
            {
                "segment_id": entry.segment_id,
                "segment_type": entry.segment_type,
                "title": entry.title,
                "provider": entry.provider,
                "confirmation_code": entry.confirmation_code,
            }
            for entry in timeline
            if entry.confirmation_code
        ]
        return {
            "advisory_only": True,
            "auto_booking_enabled": AUTO_BOOKING_ENABLED,
            "trip": trip.to_dict(),
            "timeline": [entry.to_dict() for entry in timeline],
            "conflicts": [conflict.to_dict() for conflict in conflicts],
            "confirmations": confirmations,
            "packing_progress": self.packing_progress(trip_id),
        }
