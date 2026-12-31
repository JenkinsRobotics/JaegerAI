"""Acceptance tests: VoiceState reports working ONLY while a work.* run is active."""

from __future__ import annotations

from pathlib import Path

from jaeger_gateway.voice_session_hub import VoiceSessionHub


def test_working_state_only_while_work_run_is_active(tmp_path: Path) -> None:
    hub = VoiceSessionHub(state_dir=tmp_path)
    assert hub.effective_state() == "off"

    sess, _ = hub.open_session(door="mac_hotkey", session_id="conv-1", generation=1)
    assert hub.effective_state() == "listening"

    # Starting a work.* run transitions idle listening -> working
    hub.set_work_run_active("work.run-1", True)
    assert hub.effective_state() == "working"

    # Active speaking / thinking still takes priority over background work
    hub.set_state("speaking")
    assert hub.effective_state() == "speaking"
    hub.set_state("listening")
    assert hub.effective_state() == "working"

    # Ending the work.* run returns cleanly to listening
    hub.set_work_run_active("work.run-1", False)
    assert hub.effective_state() == "listening"

    hub.close_session(sess.voice_session_id)
    assert hub.effective_state() == "off"
