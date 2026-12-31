"""Acceptance tests for shared VoiceSession across all doors."""

from __future__ import annotations

import pytest
from jaeger_realtime.voice_session import VoiceSessionStateMachine


def test_every_door_opens_or_joins_same_session() -> None:
    sm = VoiceSessionStateMachine(default_agent_id="jaeger")
    s1, joined1 = sm.open_or_join(door="composer", session_id="conv-1", generation=2, duplex="half_duplex")
    assert joined1 is False
    assert s1.agent_id == "jaeger"
    assert s1.session_id == "conv-1"
    assert s1.generation == 2
    assert s1.state == "listening"
    assert s1.active_doors == ("composer",)

    for door in ("wake", "mac_hotkey", "mac_menubar", "ios_action_button", "ios_siri", "ios_lock_widget"):
        s_next, joined = sm.open_or_join(door=door, session_id="conv-other", generation=99, duplex="half_duplex")
        assert joined is True
        assert s_next.voice_session_id == s1.voice_session_id
        assert s_next.session_id == "conv-1"
        assert s_next.generation == 2
        assert door in s_next.active_doors


def test_barge_in_stops_speech_and_address_teammate_keeps_lead_owner() -> None:
    sm = VoiceSessionStateMachine()
    s1, _ = sm.open_or_join(door="wake", session_id="conv-lead", generation=1)
    sm.set_state("speaking")
    assert sm.active is not None and sm.active.state == "speaking"

    after_barge = sm.barge_in()
    assert after_barge is not None
    assert after_barge.state == "listening"
    assert sm.barge_in_count == 1

    addressed = sm.address_teammate(s1.voice_session_id, "ares")
    assert addressed.agent_id == "jaeger"
    assert addressed.teammate_id == "ares"
    assert addressed.voice_session_id == s1.voice_session_id

    ok, reason = sm.validate_write_fence(session_id="conv-lead", generation=1)
    assert ok is True and reason == "ok"
    ok_stale, reason_stale = sm.validate_write_fence(session_id="conv-lead", generation=0)
    assert ok_stale is False and reason_stale == "stale_generation"

    assert sm.close(s1.voice_session_id) is True
    assert sm.snapshot()["state"] == "off"
    with pytest.raises(KeyError):
        sm.address_teammate(s1.voice_session_id, "ares")
