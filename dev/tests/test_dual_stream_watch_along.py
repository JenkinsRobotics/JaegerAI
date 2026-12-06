"""Unit tests for Phase 2 dual-stream audio separation, 1-hour early-clue retrieval, and Stream Deck controls."""

from __future__ import annotations

import time

from jaeger_droid.audio_streams import AudioStreamSource, DualStreamAudioHub, token_overlap_ratio


def test_dual_stream_filters_tv_bleed_and_accepts_owner_speech() -> None:
    hub = DualStreamAudioHub(bleed_window_s=15.0, bleed_overlap_threshold=0.65)
    t = time.time()
    hub.ingest_media(
        "The courier Elena Vance left the brass key inside the red thermos at dock seven.",
        started_at=t - 2.0,
        ended_at=t - 0.5,
        stream_offset_s=72.0,
        app_bundle="com.apple.Safari",
    )
    assert hub.unsolicited_media_replies == 0

    # Verbatim TV/speaker bleed picked up by room mic -> MUST be suppressed
    bleed = hub.evaluate_room_mic(
        "Elena Vance left the brass key inside the red thermos at dock seven",
        now=t,
    )
    assert bleed.accepted is False
    assert bleed.reason == "speaker_bleed_filtered"
    assert bleed.overlap_ratio >= 0.65

    # Genuine human question about what they're watching -> MUST be accepted
    human = hub.evaluate_room_mic("Wait Jaeger, where did she hide that key?", now=t)
    assert human.accepted is True
    assert human.source == AudioStreamSource.ROOM_MIC
    assert human.reason == "owner_speech"
    assert hub.snapshot()["room_bleed_suppressed"] == 1
    assert hub.snapshot()["room_segments_accepted"] == 1


def test_one_hour_timeline_early_clue_retrieval() -> None:
    hub = DualStreamAudioHub(max_media_segments=500)
    base_ts = time.time() - 3600.0
    # Plant 300 twelve-second windows (3,600 s = 60 minutes)
    for i in range(300):
        offset = float(i * 12)
        if i == 6:  # 01:12
            text = "The brass key to the boathouse is hidden inside the red thermos on the top shelf."
        elif i == 23:  # 04:36
            text = "Courier Elena Vance signed the manifest at Dock Seven right before the storm."
        elif i == 49:  # 09:48
            text = "Switch to backup radio frequency 146.52 megahertz on channel four if lines drop."
        else:
            text = f"Window {i}: rain continues outside while characters walk down the corridor discussing dinner."
        hub.ingest_media(text, started_at=base_ts + offset, ended_at=base_ts + offset + 12.0, stream_offset_s=offset)

    ev1 = hub.retrieve_evidence("Where did they hide the brass key earlier?", recent_k=2, top_k=5)
    assert any("red thermos" in r["text"].lower() and r["offset_s"] == 72.0 for r in ev1)

    ev2 = hub.retrieve_evidence("Who signed the manifest at Dock Seven?", recent_k=2, top_k=5)
    assert any("elena vance" in r["text"].lower() and r["offset_s"] == 276.0 for r in ev2)

    ev3 = hub.retrieve_evidence("What was the backup radio frequency?", recent_k=2, top_k=5)
    assert any("146.52" in r["text"] and r["offset_s"] == 588.0 for r in ev3)
    assert token_overlap_ratio("hello world", "") == 0.0
