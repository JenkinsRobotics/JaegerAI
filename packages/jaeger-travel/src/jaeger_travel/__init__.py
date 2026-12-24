"""jaeger-travel: standalone SQLite WAL trip itinerary store and timezone-aware planner."""

from .planner import ItineraryConflict, TimelineEntry, TravelPlanner
from .store import (
    AUTO_BOOKING_ENABLED,
    AutoBookingForbiddenError,
    ItinerarySegment,
    PackingItem,
    TravelStore,
    Trip,
)

__all__ = [
    "AUTO_BOOKING_ENABLED",
    "AutoBookingForbiddenError",
    "ItineraryConflict",
    "ItinerarySegment",
    "PackingItem",
    "TimelineEntry",
    "TravelPlanner",
    "TravelStore",
    "Trip",
]
