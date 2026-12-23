"""Typed domain models and strict validators for the JaegerAI Worldview extension."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping

LOCATION_PRECISION_VALUES: tuple[str, ...] = ("exact", "approximate", "regional", "unknown")
FRESHNESS_STATUS_VALUES: tuple[str, ...] = ("fresh", "stale", "unknown", "fixture")
VERIFICATION_STATUS_VALUES: tuple[str, ...] = ("verified", "unverified", "fixture", "disputed")
SUPPORTED_COMMANDS: tuple[str, ...] = ("worldview.focusEvent", "worldview.setLayerVisibility")


class WorldviewError(Exception):
    """Base error for Worldview domain and service operations."""


class WorldviewValidationError(WorldviewError, ValueError):
    """Raised when an event, coordinate, timestamp, or command fails validation."""


class WorldviewNotFoundError(WorldviewError, KeyError):
    """Raised when a referenced Worldview event or layer does not exist."""


class WorldviewDisabledError(WorldviewError, RuntimeError):
    """Raised when the Worldview extension is disabled or unavailable."""


class WorldviewSafetyBlockedError(WorldviewError, PermissionError):
    """Raised when an operation is blocked by E-Stop or Gateway safety policy."""


def validate_iso_timestamp(value: str | None, *, field_name: str) -> str | None:
    """Validate an optional ISO-8601 timestamp without fabricating unknown values."""
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise WorldviewValidationError(f"{field_name} must be a non-empty ISO-8601 string or null.")
    clean = value.strip()
    candidate = clean[:-1] + "+00:00" if clean.endswith("Z") else clean
    try:
        datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise WorldviewValidationError(f"{field_name} is not a valid ISO-8601 timestamp: {clean!r}") from exc
    return clean


def validate_coordinates(latitude: float, longitude: float, altitude_m: float | None = None) -> tuple[float, float, float | None]:
    if isinstance(latitude, bool) or not isinstance(latitude, (int, float)):
        raise WorldviewValidationError("latitude must be a numeric degree value.")
    if isinstance(longitude, bool) or not isinstance(longitude, (int, float)):
        raise WorldviewValidationError("longitude must be a numeric degree value.")
    lat = float(latitude)
    lon = float(longitude)
    if not (-90.0 <= lat <= 90.0):
        raise WorldviewValidationError(f"latitude out of range [-90, 90]: {lat}")
    if not (-180.0 <= lon <= 180.0):
        raise WorldviewValidationError(f"longitude out of range [-180, 180]: {lon}")
    alt: float | None = None
    if altitude_m is not None:
        if isinstance(altitude_m, bool) or not isinstance(altitude_m, (int, float)):
            raise WorldviewValidationError("altitude_m must be numeric or null.")
        alt = float(altitude_m)
    return lat, lon, alt


@dataclass(frozen=True)
class WorldviewSource:
    """Origin and provenance record for a geographic event."""

    source_id: str
    name: str
    url: str | None = None
    kind: str = "fixture"
    available: bool = True
    license: str = "MIT / Fixture"
    attribution: str = ""

    def __post_init__(self) -> None:
        if not self.source_id.strip():
            raise WorldviewValidationError("source.source_id must be non-empty.")
        if not self.name.strip():
            raise WorldviewValidationError("source.name must be non-empty.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "name": self.name,
            "url": self.url,
            "kind": self.kind,
            "available": self.available,
            "license": self.license,
            "attribution": self.attribution,
        }


@dataclass(frozen=True)
class WorldviewEvent:
    """Typed, sourced geographic event owned by the Gateway."""

    event_id: str
    layer_id: str
    title: str
    summary: str
    latitude: float
    longitude: float
    altitude_m: float | None
    location_precision: str
    source: WorldviewSource
    observed_at: str | None
    published_at: str | None
    ingested_at: str
    freshness_status: str
    verification_status: str
    attribution: str
    is_fixture: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.event_id.strip():
            raise WorldviewValidationError("event_id must be non-empty.")
        if not self.layer_id.strip():
            raise WorldviewValidationError("layer_id must be non-empty.")
        if not self.title.strip():
            raise WorldviewValidationError("title must be non-empty.")
        lat, lon, alt = validate_coordinates(self.latitude, self.longitude, self.altitude_m)
        object.__setattr__(self, "latitude", lat)
        object.__setattr__(self, "longitude", lon)
        object.__setattr__(self, "altitude_m", alt)
        if self.location_precision not in LOCATION_PRECISION_VALUES:
            raise WorldviewValidationError(f"Invalid location_precision: {self.location_precision!r}")
        if self.freshness_status not in FRESHNESS_STATUS_VALUES:
            raise WorldviewValidationError(f"Invalid freshness_status: {self.freshness_status!r}")
        if self.verification_status not in VERIFICATION_STATUS_VALUES:
            raise WorldviewValidationError(f"Invalid verification_status: {self.verification_status!r}")
        validate_iso_timestamp(self.observed_at, field_name="observed_at")
        validate_iso_timestamp(self.published_at, field_name="published_at")
        if not self.ingested_at:
            raise WorldviewValidationError("ingested_at is required.")
        validate_iso_timestamp(self.ingested_at, field_name="ingested_at")

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "layer_id": self.layer_id,
            "title": self.title,
            "summary": self.summary,
            "latitude": self.latitude,
            "longitude": self.longitude,
            "altitude_m": self.altitude_m,
            "location_precision": self.location_precision,
            "source": self.source.to_dict(),
            "observed_at": self.observed_at,
            "published_at": self.published_at,
            "ingested_at": self.ingested_at,
            "freshness_status": self.freshness_status,
            "verification_status": self.verification_status,
            "attribution": self.attribution,
            "is_fixture": self.is_fixture,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class WorldviewLayer:
    """Typed geographic layer descriptor."""

    layer_id: str
    label: str
    description: str
    visible_by_default: bool = True
    is_fixture: bool = True
    attribution: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "layer_id": self.layer_id,
            "label": self.label,
            "description": self.description,
            "visible_by_default": self.visible_by_default,
            "is_fixture": self.is_fixture,
            "attribution": self.attribution,
        }


@dataclass(frozen=True)
class WorldviewCameraRef:
    """Optional globe camera pose reference persisted per session."""

    latitude: float
    longitude: float
    altitude_m: float = 2_800_000.0
    heading_deg: float = 0.0
    pitch_deg: float = -45.0

    def __post_init__(self) -> None:
        validate_coordinates(self.latitude, self.longitude, self.altitude_m)

    def to_dict(self) -> dict[str, Any]:
        return {
            "latitude": round(self.latitude, 5),
            "longitude": round(self.longitude, 5),
            "altitude_m": round(self.altitude_m, 1),
            "heading_deg": round(self.heading_deg, 2),
            "pitch_deg": round(self.pitch_deg, 2),
        }


@dataclass(frozen=True)
class WorldviewCommandReceipt:
    """Honest lifecycle receipt separating accepted, delivered, and applied command states."""

    command_id: str
    kind: str
    session_id: str
    accepted: bool
    delivered: bool
    applied: bool
    client_available: bool
    state: str  # "accepted_client_unavailable" | "delivered_pending_ack" | "applied" | "rejected"
    detail: str
    target_event_id: str | None = None
    layer_id: str | None = None
    visible: bool | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "command_id": self.command_id,
            "kind": self.kind,
            "session_id": self.session_id,
            "accepted": self.accepted,
            "delivered": self.delivered,
            "applied": self.applied,
            "client_available": self.client_available,
            "state": self.state,
            "detail": self.detail,
            "target_event_id": self.target_event_id,
            "layer_id": self.layer_id,
            "visible": self.visible,
        }
