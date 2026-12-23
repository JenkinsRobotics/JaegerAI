"""Unit tests for standalone `jaeger-worldview` domain schema, offline fixtures, and per-session state."""

from __future__ import annotations

import pytest

from jaeger_worldview import (
    EmptyFixtureProvider,
    FixtureSeismicProvider,
    WorldviewDisabledError,
    WorldviewNotFoundError,
    WorldviewSafetyBlockedError,
    WorldviewService,
    WorldviewValidationError,
    validate_raw_event_payload,
)


def test_fixture_provider_covers_all_required_integrity_cases() -> None:
    provider = FixtureSeismicProvider()
    assert provider.is_live is False
    events = {ev.event_id: ev for ev in provider.load_events()}
    assert len(events) == 6
    assert all(ev.is_fixture is True for ev in events.values())

    # Normal, stale, unknown-timestamp, approximate-location, missing-source cases
    assert events["wv-eq-tokyo-01"].freshness_status == "fixture"
    assert events["wv-eq-chile-03"].freshness_status == "stale"
    assert events["wv-eq-iceland-04"].observed_at is None
    assert events["wv-eq-iceland-04"].freshness_status == "unknown"
    assert events["wv-eq-cascadia-05"].location_precision == "approximate"
    assert events["wv-eq-tonga-06"].source.available is False
    assert events["wv-eq-tonga-06"].source.url is None


def test_raw_event_validation_rejects_bad_coordinates_and_timestamps() -> None:
    base = FixtureSeismicProvider().load_events()[0].to_dict()
    assert validate_raw_event_payload(base).event_id == "wv-eq-tokyo-01"

    bad_lat = {**base, "latitude": 120.0}
    with pytest.raises(WorldviewValidationError):
        validate_raw_event_payload(bad_lat)

    bad_lon = {**base, "longitude": -210.0}
    with pytest.raises(WorldviewValidationError):
        validate_raw_event_payload(bad_lon)

    bad_ts = {**base, "observed_at": "not-a-timestamp"}
    with pytest.raises(WorldviewValidationError):
        validate_raw_event_payload(bad_ts)


def test_per_session_isolation_persistence_and_honest_command_lifecycle() -> None:
    estop = {"active": False}
    svc = WorldviewService(estop_checker=lambda: estop["active"])

    # Select in sess_a; verify sess_b does NOT inherit it
    ev, state_a = svc.select_event("sess_a", "wv-eq-tokyo-01")
    assert ev is not None and ev["event_id"] == "wv-eq-tokyo-01"
    assert state_a["selected_event_id"] == "wv-eq-tokyo-01"
    assert svc.get_state("sess_b")["selected_event_id"] is None

    # Unknown event_id fails safely
    with pytest.raises(WorldviewNotFoundError):
        svc.select_event("sess_a", "wv-nonexistent-999")
    with pytest.raises(WorldviewNotFoundError):
        svc.dispatch_command("sess_a", kind="worldview.focusEvent", payload={"event_id": "wv-nonexistent-999"})

    # Command with NO attached client: accepted=True, delivered=False, applied=False, client_available=False
    receipt_unavail, _ = svc.dispatch_command("sess_a", kind="worldview.focusEvent", payload={"event_id": "wv-eq-chile-03"})
    assert receipt_unavail.accepted is True
    assert receipt_unavail.delivered is False
    assert receipt_unavail.applied is False
    assert receipt_unavail.client_available is False
    assert receipt_unavail.state == "accepted_client_unavailable"

    # Attach client -> delivered=True, applied=False -> ack -> applied=True
    svc.attach_client("sess_a", "nexus_tab_1")
    receipt_live, payload = svc.dispatch_command("sess_a", kind="worldview.focusEvent", payload={"event_id": "wv-eq-alaska-02"})
    assert receipt_live.accepted is True
    assert receipt_live.delivered is True
    assert receipt_live.applied is False
    assert receipt_live.state == "delivered_pending_ack"
    assert payload["event_id"] == "wv-eq-alaska-02"

    acked = svc.ack_command("sess_a", receipt_live.command_id, applied=True, camera={"latitude": 53.18, "longitude": -166.45})
    assert acked.applied is True
    assert acked.state == "applied"

    # Detaching client (closing UI pane) preserves Gateway state cleanly!
    svc.detach_client("sess_a", "nexus_tab_1")
    persisted = svc.get_state("sess_a")
    assert persisted["selected_event_id"] == "wv-eq-alaska-02"
    assert persisted["client_available"] is False

    # Layer visibility toggle works and rejects unknown layer
    layer_rec, _ = svc.dispatch_command("sess_a", kind="worldview.setLayerVisibility", payload={"layer_id": "seismic", "visible": False})
    assert layer_rec.visible is False
    assert svc.get_state("sess_a")["visible_layers"]["seismic"] is False
    assert svc.list_events("sess_a", visible_only=True) == []
    with pytest.raises(WorldviewNotFoundError):
        svc.dispatch_command("sess_a", kind="worldview.setLayerVisibility", payload={"layer_id": "nope", "visible": True})

    # E-Stop blocks commands fail-closed
    estop["active"] = True
    with pytest.raises(WorldviewSafetyBlockedError):
        svc.dispatch_command("sess_a", kind="worldview.focusEvent", payload={"event_id": "wv-eq-tokyo-01"})
    estop["active"] = False

    # Disabling extension isolates cleanly
    svc.set_enabled(False)
    assert svc.health()["enabled"] is False
    with pytest.raises(WorldviewDisabledError):
        svc.get_state("sess_a")

    # Empty provider returns 0 events without crashing
    empty_svc = WorldviewService(provider=EmptyFixtureProvider())
    assert empty_svc.get_state("sess_e")["events"] == []
