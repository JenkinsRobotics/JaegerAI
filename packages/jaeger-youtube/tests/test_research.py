"""Tests for hybrid YouTube multimodal research, playlist ingestion & Style-DNA library."""

from __future__ import annotations

import json
from pathlib import Path

from jaeger_youtube.research import (
    YouTubeReferenceLibrary,
    extract_playlist_id,
    extract_video_id,
    fetch_playlist_items,
    synthesize_style_brief,
)


def test_extract_video_and_playlist_ids() -> None:
    assert extract_video_id("https://www.youtube.com/watch?v=DQJ3F4ZOkzk&list=PLabc1234567890") == "DQJ3F4ZOkzk"
    assert extract_video_id("https://youtu.be/DQJ3F4ZOkzk") == "DQJ3F4ZOkzk"
    assert extract_video_id("https://www.youtube.com/shorts/DQJ3F4ZOkzk") == "DQJ3F4ZOkzk"
    assert extract_video_id("DQJ3F4ZOkzk") == "DQJ3F4ZOkzk"
    assert extract_video_id("not a video") == ""

    assert extract_playlist_id("https://www.youtube.com/playlist?list=PLDbzp3szLULMT80cBch4-kCW_zyEKF6nE") == "PLDbzp3szLULMT80cBch4-kCW_zyEKF6nE"
    assert extract_playlist_id("PLDbzp3szLULMT80cBch4-kCW_zyEKF6nE") == "PLDbzp3szLULMT80cBch4-kCW_zyEKF6nE"


def test_reference_library_and_style_dna_brief(tmp_path: Path) -> None:
    lib = YouTubeReferenceLibrary(tmp_path)
    lib.upsert({
        "video_id": "DQJ3F4ZOkzk",
        "title": "High-Contrast Robotics Workshop Reveal",
        "channel": "RefCreator",
        "playlist_id": "PLRef1234567890",
        "playlist_title": "Robotics Inspiration",
        "duration_s": 60.0,
        "view_count": 250000,
        "transcript": "Watch this robotic arm wake up in a dark workshop. " * 15,
        "av_observations": "00:00-00:04 tight macro lens pan across CNC aluminum; 00:04-00:08 servo whirr synced to reveal cut.",
        "pacing": {"cuts_per_minute": 14.0, "avg_shot_seconds": 4.2, "pacing_style": "fast_youtube"},
        "tags": ["robotics", "cinematic"],
    })
    refs = lib.list_references(playlist="Robotics Inspiration")
    assert len(refs) == 1
    assert refs[0]["video_id"] == "DQJ3F4ZOkzk"
    brief = synthesize_style_brief(refs, topic="Jenkins Robotics Trailer")
    assert brief["ok"] is True
    assert brief["metrics"]["avg_cuts_per_minute"] == 14.0
    assert brief["metrics"]["avg_shot_seconds"] == 4.2
    assert brief["metrics"]["avg_spoken_wpm"] == 150.0
    assert len(brief["audiovisual_evidence"]) == 1


def test_fetch_playlist_items_falls_back_to_local_saved_research(tmp_path: Path, monkeypatch) -> None:
    job_dir = tmp_path / "research" / "youtube" / "yt_PLTestLocal12345"
    job_dir.mkdir(parents=True)
    (job_dir / "job.json").write_text(
        json.dumps({
            "playlist_id": "PLTestLocal12345",
            "playlist_title": "Saved Reference Mix",
            "channel": "Creator",
            "videos": [{"id": "DQJ3F4ZOkzk", "title": "Saved Clip", "channel": "Creator", "duration": 90}],
        }),
        encoding="utf-8",
    )
    # Force yt-dlp failure so local saved research cache fallback is exercised deterministically
    monkeypatch.setattr("jaeger_youtube.research._run_cmd", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("offline")))
    res = fetch_playlist_items(tmp_path, "Saved Reference Mix", limit=5)
    assert res["ok"] is True
    assert res["backend"] == "local_research_cache"
    assert res["videos"][0]["video_id"] == "DQJ3F4ZOkzk"


def test_truncated_cli_prompt_requires_matching_prefix_and_actual_output():
    import pytest
    from jaeger_youtube.av_analysis import _clip_report

    prompt = "Inspect the following frames carefully. " * 16
    raw = f"Loading...\n> {prompt[:480]} ... (truncated)\nBlue at 00:02\n[ Prompt: 2 t/s ]"
    assert _clip_report(raw, prompt) == "Blue at 00:02"
    assert _clip_report("> short\nThe host waves.\n[ Prompt: 3 ]","short") == "The host waves."
    for bad in ("Loading...", "> unrelated ... (truncated)\nBlue", f"> {prompt}\n[ Prompt: 2 ]"):
        with pytest.raises(RuntimeError):
            _clip_report(bad, prompt)
