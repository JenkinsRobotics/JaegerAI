"""Tests for opt-in LiveUSGSSeismicProvider: GeoJSON parsing, opt-in gate, rate limit & offline fallback."""

from __future__ import annotations

import urllib.error
from datetime import datetime, timezone
from typing import Any

from jaeger_worldview import (
    DEFAULT_USGS_FEED_URL,
    FixtureSeismicProvider,
    LiveUSGSSeismicProvider,
    WorldviewService,
    parse_usgs_geojson,
)


def _sample_usgs_geojson(now_dt: datetime) -> dict[str, Any]:
    now_ms = int(now_dt.timestamp() * 1000)
    old_ms = int((now_dt.timestamp() - 4 * 86_400) * 1000)  # 4 days old -> stale
    return {
        "type": "FeatureCollection",
        "metadata": {
            "generated": now_ms,
            "url": DEFAULT_USGS_FEED_URL,
            "title": "USGS All Earthquakes, Past Day",
            "status": 200,
            "count": 5,
        },
        "features": [
            {
                "type": "Feature",
                "id": "us7000rev1",
                "properties": {
                    "mag": 5.6,
                    "place": "42 km E of Sendai, Japan",
                    "time": now_ms - 600_000,
                    "updated": now_ms - 300_000,
                    "url": "https://earthquake.usgs.gov/earthquakes/eventpage/us7000rev1",
                    "status": "reviewed",
                    "tsunami": 0,
                    "magType": "mww",
                    "title": "M 5.6 - 42 km E of Sendai, Japan",
                    "alert": "green",
                },
                "geometry": {"type": "Point", "coordinates": [141.45, 38.26, 31.4]},
            },
            {
                "type": "Feature",
                "id": "ak026auto2",
                "properties": {
                    "mag": 3.8,
                    "place": "18 km SW of Anchorage, Alaska",
                    "time": now_ms - 120_000,
                    "updated": now_ms - 60_000,
                    "url": "https://earthquake.usgs.gov/earthquakes/eventpage/ak026auto2",
                    "status": "automatic",
                    "tsunami": 0,
                    "magType": "ml",
                },
                "geometry": {"type": "Point", "coordinates": [-150.12, 61.08, 12.0]},
            },
            {
                "type": "Feature",
                "id": "ci000stale3",
                "properties": {
                    "mag": 4.2,
                    "place": "10 km N of Ridgecrest, CA",
                    "time": old_ms,
                    "updated": old_ms + 60_000,
                    "status": "reviewed",
                },
                "geometry": {"type": "Point", "coordinates": [-117.67, 35.71, 8.5]},
            },
            {
                "type": "Feature",
                "id": "us000notime4",
                "properties": {
                    "mag": 4.0,
                    "place": "Mid-Atlantic Ridge",
                    "time": None,
                    "updated": None,
                    "status": "automatic",
                },
                "geometry": {"type": "Point", "coordinates": [-30.0, 12.5, 10.0]},
            },
            {
                # Malformed coordinates (out of range lat=999) -> safely skipped
                "type": "Feature",
                "id": "bad000",
                "properties": {"mag": 2.0, "place": "Nowhere"},
                "geometry": {"type": "Point", "coordinates": [0.0, 999.0, 5.0]},
            },
        ],
    }


def test_opt_in_gate_defaults_off_and_requires_explicit_network_consent() -> None:
    fetch_calls = 0

    def spy_fetcher(_url: str, _timeout: float) -> dict[str, Any]:
        nonlocal fetch_calls
        fetch_calls += 1
        raise AssertionError("Network fetcher MUST NOT be called without opt-in and network_consent!")

    # 1. Default constructor: enabled=False, network_consent=False
    p_default = LiveUSGSSeismicProvider(fetcher=spy_fetcher)
    assert p_default.enabled is False
    assert p_default.network_consent is False
    assert p_default.is_live is False
    events = p_default.load_events()
    assert fetch_calls == 0
    assert len(events) == len(FixtureSeismicProvider().load_events())
    assert all(ev.is_fixture is True for ev in events)
    assert p_default.status()["last_mode"] == "disabled_fixture_fallback"

    # 2. enabled=True WITHOUT network_consent=True STILL refuses network I/O
    p_no_consent = LiveUSGSSeismicProvider(enabled=True, network_consent=False, fetcher=spy_fetcher)
    events2 = p_no_consent.load_events()
    assert fetch_calls == 0
    assert p_no_consent.is_live is False
    assert all(ev.is_fixture is True for ev in events2)
    assert p_no_consent.status()["last_mode"] == "no_network_consent_fixture_fallback"

    # 3. network_consent=True WITHOUT enabled=True STILL refuses network I/O
    p_disabled = LiveUSGSSeismicProvider(enabled=False, network_consent=True, fetcher=spy_fetcher)
    p_disabled.load_events()
    assert fetch_calls == 0
    assert p_disabled.is_live is False


def test_usgs_geojson_parsing_staleness_and_verification_metadata() -> None:
    now_dt = datetime(2026, 12, 24, 18, 0, 0, tzinfo=timezone.utc)
    payload = _sample_usgs_geojson(now_dt)

    events, skipped = parse_usgs_geojson(payload, ingested_at=now_dt, stale_after_s=86_400.0)
    assert skipped == 1
    assert len(events) == 4
    by_id = {ev.event_id: ev for ev in events}

    # Reviewed fresh event
    rev = by_id["usgs-us7000rev1"]
    assert rev.is_fixture is False
    assert rev.freshness_status == "fresh"
    assert rev.verification_status == "verified"
    assert rev.location_precision == "exact"
    assert rev.latitude == 38.26 and rev.longitude == 141.45
    assert rev.altitude_m == -31_400.0
    assert rev.source.kind == "live_api"
    assert rev.metadata["magnitude"] == 5.6
    assert rev.metadata["depth_km"] == 31.4

    # Automatic preliminary event -> unverified & approximate
    auto = by_id["usgs-ak026auto2"]
    assert auto.verification_status == "unverified"
    assert auto.location_precision == "approximate"
    assert auto.freshness_status == "fresh"

    # Stale event (> 24h old)
    stale = by_id["usgs-ci000stale3"]
    assert stale.freshness_status == "stale"
    assert stale.verification_status == "verified"

    # Missing observation timestamp -> honest unknown, never fabricated
    unknown = by_id["usgs-us000notime4"]
    assert unknown.observed_at is None
    assert unknown.freshness_status == "unknown"


def test_rate_limit_window_and_worldview_service_integration() -> None:
    now_dt = datetime(2026, 12, 24, 18, 0, 0, tzinfo=timezone.utc)
    mono = [100.0]
    fetch_calls = 0

    def mock_fetcher(url: str, timeout: float) -> dict[str, Any]:
        nonlocal fetch_calls
        fetch_calls += 1
        assert url == DEFAULT_USGS_FEED_URL
        assert timeout > 0
        return _sample_usgs_geojson(now_dt)

    provider = LiveUSGSSeismicProvider(
        enabled=True,
        network_consent=True,
        min_poll_interval_s=60.0,
        fetcher=mock_fetcher,
        clock=lambda: mono[0],
        wall_clock=lambda: now_dt,
    )

    # First load fetches live
    ev1 = provider.load_events()
    assert fetch_calls == 1
    assert provider.is_live is True
    assert len(ev1) == 4
    assert all(ev.is_fixture is False for ev in ev1)
    assert provider.status()["last_mode"] == "live"
    assert provider.layers()[0].is_fixture is False

    # Second load within rate-limit window serves cache without hitting network
    mono[0] = 125.0
    ev2 = provider.load_events()
    assert fetch_calls == 1
    assert ev2 == ev1
    assert provider.status()["rate_limited_hits"] == 1
    assert provider.status()["last_mode"] == "cached_live"

    # WorldviewService sees honest live status
    svc = WorldviewService(provider=provider)
    assert svc.health()["is_live"] is True
    assert svc.health()["is_fixture"] is False
    assert svc.health()["event_count"] == 4

    # Advancing clock past min_poll_interval_s triggers a fresh live fetch
    mono[0] = 165.0
    provider.load_events()
    assert fetch_calls == 2


def test_offline_and_malformed_errors_gracefully_fallback_to_fixture() -> None:
    def offline_fetcher(_url: str, _timeout: float) -> dict[str, Any]:
        raise urllib.error.URLError("network unreachable")

    provider = LiveUSGSSeismicProvider(
        enabled=True,
        network_consent=True,
        fetcher=offline_fetcher,
    )
    events = provider.load_events()
    assert len(events) == len(FixtureSeismicProvider().load_events())
    assert all(ev.is_fixture is True for ev in events)
    assert provider.is_live is False
    st = provider.status()
    assert st["using_fallback"] is True
    assert st["last_mode"] == "offline_fixture_fallback"
    assert st["fallback_count"] == 1
    assert "usgs_live_fetch_failed" in st["last_error"]
    assert provider.layers()[0].is_fixture is True

    # Malformed JSON payload also falls back cleanly instead of crashing
    bad_provider = LiveUSGSSeismicProvider(
        enabled=True,
        network_consent=True,
        fetcher=lambda _u, _t: b"{not-valid-json",
    )
    fb_events = bad_provider.load_events()
    assert len(fb_events) == len(FixtureSeismicProvider().load_events())
    assert bad_provider.is_live is False
    assert bad_provider.status()["using_fallback"] is True
