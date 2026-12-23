"""Offline-first Worldview data provider interface and deterministic seismic fixture provider."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Mapping

from .schema import WorldviewEvent, WorldviewLayer, WorldviewSource, WorldviewValidationError

UPSTREAM_ATTRIBUTION = "WorldView globe concept derived from kevtoe/worldview (MIT License, Copyright (c) 2026 Kevin (Khoa) To)."
FIXTURE_INGESTED_AT = "2026-12-23T00:00:00Z"


class WorldviewDataProvider(ABC):
    """Pluggable provider seam allowing future authorized live feeds without changing Gateway or UI contracts."""

    @property
    @abstractmethod
    def provider_id(self) -> str:
        """Stable provider identifier."""

    @property
    @abstractmethod
    def is_live(self) -> bool:
        """True only for explicitly authorized live external feeds; False for offline fixtures."""

    @abstractmethod
    def layers(self) -> tuple[WorldviewLayer, ...]:
        """Return layers exposed by this provider."""

    @abstractmethod
    def load_events(self) -> tuple[WorldviewEvent, ...]:
        """Return validated geographic events."""


def validate_raw_event_payload(raw: Mapping[str, Any]) -> WorldviewEvent:
    """Validate and construct a `WorldviewEvent` from untrusted raw mapping input."""
    if not isinstance(raw, Mapping):
        raise WorldviewValidationError("Raw event payload must be an object.")
    src_raw = raw.get("source")
    if not isinstance(src_raw, Mapping):
        raise WorldviewValidationError("Event payload requires a structured `source` object.")
    source = WorldviewSource(
        source_id=str(src_raw.get("source_id") or ""),
        name=str(src_raw.get("name") or ""),
        url=str(src_raw["url"]) if src_raw.get("url") is not None else None,
        kind=str(src_raw.get("kind") or "fixture"),
        available=bool(src_raw.get("available", True)),
        license=str(src_raw.get("license") or "MIT / Fixture"),
        attribution=str(src_raw.get("attribution") or ""),
    )
    meta = raw.get("metadata")
    if meta is not None and not isinstance(meta, Mapping):
        raise WorldviewValidationError("metadata must be an object.")
    return WorldviewEvent(
        event_id=str(raw.get("event_id") or ""),
        layer_id=str(raw.get("layer_id") or ""),
        title=str(raw.get("title") or ""),
        summary=str(raw.get("summary") or ""),
        latitude=raw.get("latitude"),  # type: ignore[arg-type]
        longitude=raw.get("longitude"),  # type: ignore[arg-type]
        altitude_m=raw.get("altitude_m"),  # type: ignore[arg-type]
        location_precision=str(raw.get("location_precision") or ""),
        source=source,
        observed_at=raw.get("observed_at"),
        published_at=raw.get("published_at"),
        ingested_at=str(raw.get("ingested_at") or ""),
        freshness_status=str(raw.get("freshness_status") or ""),
        verification_status=str(raw.get("verification_status") or ""),
        attribution=str(raw.get("attribution") or ""),
        is_fixture=bool(raw.get("is_fixture", True)),
        metadata=dict(meta or {}),
    )


class FixtureSeismicProvider(WorldviewDataProvider):
    """Deterministic offline seismic fixture set covering normal, stale, unknown-time, approximate, and missing-source cases."""

    @property
    def provider_id(self) -> str:
        return "fixture-seismic-v1"

    @property
    def is_live(self) -> bool:
        return False

    def layers(self) -> tuple[WorldviewLayer, ...]:
        return (
            WorldviewLayer(
                layer_id="seismic",
                label="Seismic Activity (Fixture)",
                description="Deterministic offline seismic fixture dataset — NOT live telemetry.",
                visible_by_default=True,
                is_fixture=True,
                attribution=f"Offline JaegerAI fixture dataset. {UPSTREAM_ATTRIBUTION}",
            ),
        )

    def load_events(self) -> tuple[WorldviewEvent, ...]:
        usgs_fixture_source = WorldviewSource(
            source_id="fixture-usgs-seismic",
            name="JaegerAI Offline Seismic Fixture (USGS GeoJSON Schema)",
            url="https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php",
            kind="fixture",
            available=True,
            license="Public Domain schema / Synthetic Offline Fixture",
            attribution="Fixture data modeled after USGS GeoJSON structure — not live USGS data.",
        )
        unavailable_source = WorldviewSource(
            source_id="fixture-source-unavailable",
            name="Source Unavailable (Offline Fixture Case)",
            url=None,
            kind="fixture",
            available=False,
            license="Unavailable",
            attribution="Source record intentionally unavailable to verify honest disclosure.",
        )
        return (
            WorldviewEvent(
                event_id="wv-eq-tokyo-01",
                layer_id="seismic",
                title="M6.1 Offshore Chiba / Tokyo Bay (Fixture)",
                summary="Deterministic offline fixture seismic event off eastern Honshu, depth 38 km. Not live telemetry.",
                latitude=35.42,
                longitude=140.18,
                altitude_m=-38_000.0,
                location_precision="exact",
                source=usgs_fixture_source,
                observed_at="2026-12-22T22:14:00Z",
                published_at="2026-12-22T22:19:00Z",
                ingested_at=FIXTURE_INGESTED_AT,
                freshness_status="fixture",
                verification_status="fixture",
                attribution=UPSTREAM_ATTRIBUTION,
                is_fixture=True,
                metadata={"magnitude": 6.1, "depth_km": 38.0, "region": "Honshu, Japan", "dataset": "offline-fixture"},
            ),
            WorldviewEvent(
                event_id="wv-eq-alaska-02",
                layer_id="seismic",
                title="M5.4 Aleutian Trench South of Unalaska (Fixture)",
                summary="Deterministic offline fixture seismic event along the Aleutian subduction arc, depth 24 km. Not live telemetry.",
                latitude=53.18,
                longitude=-166.45,
                altitude_m=-24_000.0,
                location_precision="exact",
                source=usgs_fixture_source,
                observed_at="2026-12-22T19:40:00Z",
                published_at="2026-12-22T19:46:00Z",
                ingested_at=FIXTURE_INGESTED_AT,
                freshness_status="fixture",
                verification_status="fixture",
                attribution=UPSTREAM_ATTRIBUTION,
                is_fixture=True,
                metadata={"magnitude": 5.4, "depth_km": 24.0, "region": "Aleutian Islands, Alaska", "dataset": "offline-fixture"},
            ),
            WorldviewEvent(
                event_id="wv-eq-chile-03",
                layer_id="seismic",
                title="M5.8 Atacama Coast — Intentionally Stale Record (Fixture)",
                summary="Intentionally stale offline fixture record from 2024 retained to verify honest staleness disclosure.",
                latitude=-27.36,
                longitude=-70.95,
                altitude_m=-45_000.0,
                location_precision="exact",
                source=usgs_fixture_source,
                observed_at="2024-03-14T08:12:00Z",
                published_at="2024-03-14T08:25:00Z",
                ingested_at=FIXTURE_INGESTED_AT,
                freshness_status="stale",
                verification_status="fixture",
                attribution=UPSTREAM_ATTRIBUTION,
                is_fixture=True,
                metadata={"magnitude": 5.8, "depth_km": 45.0, "region": "Atacama, Chile", "stale_note": "Historical fixture (>2 years old)"},
            ),
            WorldviewEvent(
                event_id="wv-eq-iceland-04",
                layer_id="seismic",
                title="M4.6 Reykjanes Ridge — Unknown Observation Time (Fixture)",
                summary="Offline fixture record with intentionally unknown observation and publication timestamps; never fabricated.",
                latitude=63.84,
                longitude=-22.43,
                altitude_m=-8_000.0,
                location_precision="exact",
                source=usgs_fixture_source,
                observed_at=None,
                published_at=None,
                ingested_at=FIXTURE_INGESTED_AT,
                freshness_status="unknown",
                verification_status="fixture",
                attribution=UPSTREAM_ATTRIBUTION,
                is_fixture=True,
                metadata={"magnitude": 4.6, "depth_km": 8.0, "region": "Reykjanes Peninsula, Iceland", "timestamp_note": "Observation time unknown"},
            ),
            WorldviewEvent(
                event_id="wv-eq-cascadia-05",
                layer_id="seismic",
                title="M4.9 Cascadia Margin — Approximate Location (Fixture)",
                summary="Offline fixture event with approximate (~45 km uncertainty) regional coordinates.",
                latitude=44.62,
                longitude=-125.10,
                altitude_m=-15_000.0,
                location_precision="approximate",
                source=usgs_fixture_source,
                observed_at="2026-12-22T16:05:00Z",
                published_at="2026-12-22T16:18:00Z",
                ingested_at=FIXTURE_INGESTED_AT,
                freshness_status="fixture",
                verification_status="fixture",
                attribution=UPSTREAM_ATTRIBUTION,
                is_fixture=True,
                metadata={"magnitude": 4.9, "depth_km": 15.0, "uncertainty_km": 45, "region": "Offshore Oregon"},
            ),
            WorldviewEvent(
                event_id="wv-eq-tonga-06",
                layer_id="seismic",
                title="M5.2 Tonga Kermadec Arc — Missing Source Info (Fixture)",
                summary="Offline fixture event whose upstream source link is intentionally unavailable and unverified.",
                latitude=-20.45,
                longitude=-174.12,
                altitude_m=-120_000.0,
                location_precision="regional",
                source=unavailable_source,
                observed_at="2026-12-22T11:30:00Z",
                published_at=None,
                ingested_at=FIXTURE_INGESTED_AT,
                freshness_status="unknown",
                verification_status="unverified",
                attribution=UPSTREAM_ATTRIBUTION,
                is_fixture=True,
                metadata={"magnitude": 5.2, "depth_km": 120.0, "region": "Tonga Trench", "source_warning": "Upstream source unavailable"},
            ),
        )


class EmptyFixtureProvider(WorldviewDataProvider):
    """Offline empty provider for deterministic empty-state verification."""

    @property
    def provider_id(self) -> str:
        return "fixture-empty-v1"

    @property
    def is_live(self) -> bool:
        return False

    def layers(self) -> tuple[WorldviewLayer, ...]:
        return (
            WorldviewLayer(
                layer_id="seismic",
                label="Seismic Activity (Empty Fixture)",
                description="Empty offline fixture dataset for empty-state verification.",
                visible_by_default=True,
                is_fixture=True,
                attribution=UPSTREAM_ATTRIBUTION,
            ),
        )

    def load_events(self) -> tuple[WorldviewEvent, ...]:
        return ()
