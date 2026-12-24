"""Opt-in live USGS Earthquake GeoJSON seismic provider with offline fallback.

Safety & honesty guarantees:
- Strictly opt-in: ``enabled=False`` and ``network_consent=False`` by default.
  NEVER performs any network I/O unless BOTH ``enabled=True`` AND ``network_consent=True``.
- Enforces a configurable rate-limit window (``min_poll_interval_s``) so repeated reloads
  serve cached live data without hammering upstream USGS feeds.
- Honest provenance, staleness (``fresh`` / ``stale`` / ``unknown``), and verification
  (``verified`` for USGS ``reviewed`` solutions, ``unverified`` for ``automatic`` solutions).
- Graceful fallback to :class:`FixtureSeismicProvider` on offline / HTTP / timeout / parse
  errors — never breaks offline CI or headless operation.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

from .providers import UPSTREAM_ATTRIBUTION, FixtureSeismicProvider, WorldviewDataProvider
from .schema import WorldviewEvent, WorldviewLayer, WorldviewSource, WorldviewValidationError

logger = logging.getLogger(__name__)

DEFAULT_USGS_FEED_URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_day.geojson"
USGS_LICENSE = "Public Domain (U.S. Geological Survey)"
USGS_ATTRIBUTION = f"USGS Earthquake Hazards Program GeoJSON Feed. {UPSTREAM_ATTRIBUTION}"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_from_dt(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_from_epoch_ms(ms: Any) -> tuple[str | None, datetime | None]:
    if ms is None or isinstance(ms, bool):
        return None, None
    try:
        val = float(ms)
    except (TypeError, ValueError):
        return None, None
    if not math.isfinite(val):
        return None, None
    dt = datetime.fromtimestamp(val / 1000.0, tz=timezone.utc)
    return _iso_from_dt(dt), dt


def _default_https_fetcher(url: str, timeout_s: float) -> Mapping[str, Any]:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"USGS live feed URL must use https://, got {url!r}")
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/geo+json, application/json",
            "User-Agent": "JaegerAI-Worldview/1.0",
        },
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # noqa: S310 - scheme validated above
        raw = resp.read().decode("utf-8")
    data = json.loads(raw)
    if not isinstance(data, Mapping):
        raise ValueError("USGS GeoJSON response root must be a JSON object")
    return data


def parse_usgs_geojson(
    payload: Mapping[str, Any] | bytes | str,
    *,
    ingested_at: datetime | None = None,
    feed_url: str = DEFAULT_USGS_FEED_URL,
    stale_after_s: float = 86_400.0,
    max_events: int = 100,
) -> tuple[tuple[WorldviewEvent, ...], int]:
    """Parse a USGS Earthquake GeoJSON FeatureCollection into validated ``WorldviewEvent``s.

    Returns ``(events, skipped_count)``. Raises ``WorldviewValidationError`` if the root
    structure is not a valid GeoJSON FeatureCollection.
    """
    if isinstance(payload, (bytes, bytearray)):
        try:
            payload = json.loads(payload.decode("utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise WorldviewValidationError(f"Invalid USGS GeoJSON bytes: {exc}") from exc
    elif isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except Exception as exc:  # noqa: BLE001
            raise WorldviewValidationError(f"Invalid USGS GeoJSON string: {exc}") from exc

    if not isinstance(payload, Mapping) or payload.get("type") != "FeatureCollection":
        raise WorldviewValidationError("USGS payload must be a GeoJSON FeatureCollection object.")

    features = payload.get("features")
    if not isinstance(features, list):
        raise WorldviewValidationError("USGS FeatureCollection requires a `features` list.")

    now_dt = (ingested_at or _utc_now()).astimezone(timezone.utc)
    ingested_iso = _iso_from_dt(now_dt)
    stale_threshold_s = max(1.0, float(stale_after_s))
    cap = max(1, int(max_events))

    events: list[WorldviewEvent] = []
    skipped = 0

    for feat in features:
        if len(events) >= cap:
            break
        if not isinstance(feat, Mapping):
            skipped += 1
            continue
        props = feat.get("properties")
        geom = feat.get("geometry")
        if not isinstance(props, Mapping) or not isinstance(geom, Mapping):
            skipped += 1
            continue
        coords = geom.get("coordinates")
        if not isinstance(coords, (list, tuple)) or len(coords) < 2:
            skipped += 1
            continue

        try:
            lon = float(coords[0])
            lat = float(coords[1])
            if not (math.isfinite(lat) and math.isfinite(lon)):
                skipped += 1
                continue
            depth_km: float | None = None
            altitude_m: float | None = None
            if len(coords) >= 3 and coords[2] is not None and not isinstance(coords[2], bool):
                d_val = float(coords[2])
                if math.isfinite(d_val):
                    depth_km = round(d_val, 2)
                    altitude_m = round(-d_val * 1000.0, 1)
        except (TypeError, ValueError):
            skipped += 1
            continue

        raw_id = str(feat.get("id") or props.get("code") or "").strip()
        if not raw_id:
            skipped += 1
            continue
        event_id = raw_id if raw_id.startswith("usgs-") else f"usgs-{raw_id}"

        mag = props.get("mag")
        mag_val: float | None = None
        if mag is not None and not isinstance(mag, bool):
            try:
                m_f = float(mag)
                if math.isfinite(m_f):
                    mag_val = round(m_f, 2)
            except (TypeError, ValueError):
                mag_val = None

        place = str(props.get("place") or "Unknown location").strip()
        raw_title = str(props.get("title") or "").strip()
        if raw_title:
            title = raw_title
        elif mag_val is not None:
            title = f"M{mag_val:.1f} {place}"
        else:
            title = f"Seismic Event — {place}"

        observed_iso, observed_dt = _iso_from_epoch_ms(props.get("time"))
        published_iso, _ = _iso_from_epoch_ms(props.get("updated"))

        if observed_dt is None:
            freshness_status = "unknown"
            age_s: float | None = None
        else:
            age_s = max(0.0, (now_dt - observed_dt).total_seconds())
            freshness_status = "stale" if age_s > stale_threshold_s else "fresh"

        usgs_status = str(props.get("status") or "").strip().lower()
        if usgs_status == "reviewed":
            verification_status = "verified"
            location_precision = "exact"
        else:
            verification_status = "unverified"
            location_precision = "approximate"

        event_url = str(props.get("url") or "").strip() or feed_url
        source = WorldviewSource(
            source_id="usgs-earthquake-geojson",
            name="USGS Earthquake Hazards Program",
            url=event_url,
            kind="live_api",
            available=True,
            license=USGS_LICENSE,
            attribution=USGS_ATTRIBUTION,
        )

        depth_str = f", depth {depth_km:.1f} km" if depth_km is not None else ""
        mag_str = f"Magnitude {mag_val:.1f} " if mag_val is not None else ""
        summary = (
            f"{mag_str}seismic event ({usgs_status or 'unclassified'} USGS solution) "
            f"near {place}{depth_str}."
        )

        meta: dict[str, Any] = {
            "usgs_id": raw_id,
            "usgs_status": usgs_status or "unknown",
            "place": place,
            "dataset": "live-usgs-geojson",
        }
        if mag_val is not None:
            meta["magnitude"] = mag_val
        if depth_km is not None:
            meta["depth_km"] = depth_km
        if props.get("magType"):
            meta["mag_type"] = str(props["magType"])
        if props.get("tsunami") is not None:
            meta["tsunami_flag"] = bool(props["tsunami"])
        if props.get("alert"):
            meta["pager_alert"] = str(props["alert"])
        if age_s is not None:
            meta["age_s"] = round(age_s, 1)

        try:
            events.append(
                WorldviewEvent(
                    event_id=event_id,
                    layer_id="seismic",
                    title=title,
                    summary=summary,
                    latitude=lat,
                    longitude=lon,
                    altitude_m=altitude_m,
                    location_precision=location_precision,
                    source=source,
                    observed_at=observed_iso,
                    published_at=published_iso,
                    ingested_at=ingested_iso,
                    freshness_status=freshness_status,
                    verification_status=verification_status,
                    attribution=USGS_ATTRIBUTION,
                    is_fixture=False,
                    metadata=meta,
                )
            )
        except WorldviewValidationError:
            skipped += 1

    return tuple(events), skipped


class LiveUSGSSeismicProvider(WorldviewDataProvider):
    """Strictly opt-in live USGS GeoJSON seismic provider with rate limiting and offline fallback."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        network_consent: bool = False,
        feed_url: str = DEFAULT_USGS_FEED_URL,
        min_poll_interval_s: float = 60.0,
        stale_after_s: float = 86_400.0,
        timeout_s: float = 8.0,
        max_events: int = 100,
        fallback_provider: WorldviewDataProvider | None = None,
        fetcher: Callable[[str, float], Mapping[str, Any] | bytes | str] | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._lock = threading.RLock()
        self._enabled = bool(enabled)
        self._network_consent = bool(network_consent)
        self._feed_url = str(feed_url or DEFAULT_USGS_FEED_URL).strip()
        self._min_poll_interval_s = max(1.0, float(min_poll_interval_s))
        self._stale_after_s = max(1.0, float(stale_after_s))
        self._timeout_s = max(0.5, float(timeout_s))
        self._max_events = max(1, int(max_events))
        self._fallback: WorldviewDataProvider = fallback_provider or FixtureSeismicProvider()
        self._fetcher = fetcher or _default_https_fetcher
        self._clock = clock
        self._wall_clock = wall_clock

        self._cached_events: tuple[WorldviewEvent, ...] | None = None
        self._last_fetch_mono: float | None = None
        self._last_fetch_iso: str | None = None
        self._using_fallback: bool = not (self._enabled and self._network_consent)
        self._last_mode: str = "disabled_fixture_fallback" if self._using_fallback else "live_pending"
        self._last_error: str = ""
        self._fetch_count: int = 0
        self._rate_limited_hits: int = 0
        self._fallback_count: int = 0
        self._skipped_invalid: int = 0

    @property
    def provider_id(self) -> str:
        return "usgs-seismic-live-v1"

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def network_consent(self) -> bool:
        return self._network_consent

    @property
    def can_fetch_live(self) -> bool:
        return self._enabled and self._network_consent

    @property
    def is_live(self) -> bool:
        with self._lock:
            return self.can_fetch_live and not self._using_fallback and self._cached_events is not None

    def layers(self) -> tuple[WorldviewLayer, ...]:
        with self._lock:
            if not self.can_fetch_live or self._using_fallback:
                return self._fallback.layers()
            return (
                WorldviewLayer(
                    layer_id="seismic",
                    label="Seismic Activity (Live USGS)",
                    description="Live opt-in USGS Earthquake Hazards Program GeoJSON feed.",
                    visible_by_default=True,
                    is_fixture=False,
                    attribution=USGS_ATTRIBUTION,
                ),
            )

    def load_events(self) -> tuple[WorldviewEvent, ...]:
        with self._lock:
            if not self.can_fetch_live:
                self._using_fallback = True
                self._last_mode = (
                    "disabled_fixture_fallback" if not self._enabled else "no_network_consent_fixture_fallback"
                )
                self._fallback_count += 1
                return self._fallback.load_events()

            now_mono = float(self._clock())
            if (
                self._cached_events is not None
                and self._last_fetch_mono is not None
                and (now_mono - self._last_fetch_mono) < self._min_poll_interval_s
            ):
                self._rate_limited_hits += 1
                self._last_mode = "cached_live"
                self._using_fallback = False
                return self._cached_events

            try:
                raw = self._fetcher(self._feed_url, self._timeout_s)
                now_wall = self._wall_clock()
                events, skipped = parse_usgs_geojson(
                    raw,
                    ingested_at=now_wall,
                    feed_url=self._feed_url,
                    stale_after_s=self._stale_after_s,
                    max_events=self._max_events,
                )
                self._fetch_count += 1
                self._skipped_invalid = skipped
                self._cached_events = events
                self._last_fetch_mono = now_mono
                self._last_fetch_iso = _iso_from_dt(now_wall)
                self._using_fallback = False
                self._last_mode = "live"
                self._last_error = ""
                return events
            except Exception as exc:  # noqa: BLE001
                self._last_error = f"usgs_live_fetch_failed:{exc}"
                self._fallback_count += 1
                self._using_fallback = True
                self._last_mode = "offline_fixture_fallback"
                logger.warning(
                    "[jaeger-worldview] Live USGS fetch failed, using offline fixture fallback: %s",
                    exc,
                    exc_info=True,
                )
                return self._fallback.load_events()

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "provider_id": self.provider_id,
                "enabled": self._enabled,
                "network_consent": self._network_consent,
                "is_live": self.is_live,
                "using_fallback": self._using_fallback,
                "last_mode": self._last_mode,
                "feed_url": self._feed_url,
                "min_poll_interval_s": self._min_poll_interval_s,
                "stale_after_s": self._stale_after_s,
                "fetch_count": self._fetch_count,
                "rate_limited_hits": self._rate_limited_hits,
                "fallback_count": self._fallback_count,
                "skipped_invalid": self._skipped_invalid,
                "last_fetch_at": self._last_fetch_iso,
                "last_error": self._last_error,
            }


__all__ = [
    "DEFAULT_USGS_FEED_URL",
    "LiveUSGSSeismicProvider",
    "USGS_ATTRIBUTION",
    "USGS_LICENSE",
    "parse_usgs_geojson",
]
