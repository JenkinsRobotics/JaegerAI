"""Unit tests for JaegerAI's YouTube Playlist Knowledge Base & Filmmaking/Metrics pipeline."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from jaeger_youtube.playlist_kb import (
    VideoMetadata,
    extract_chapters,
    index_card_sqlite,
    parse_iso_duration,
    parse_vtt_transcript,
    synthesize_knowledge_card,
    verify_card_complete,
)


def test_parse_iso_duration_and_chapters_and_vtt() -> None:
    assert parse_iso_duration("PT19M20S") == 1160
    assert parse_iso_duration("PT1H02M05S") == 3725
    assert parse_iso_duration("bad") == 0

    desc = "Intro notes\n0:00 Hook & Setup\n2:15 Cinematography Breakdown\n1:05:10 Outro\n"
    ch = extract_chapters(desc)
    assert len(ch) == 3
    assert ch[0]["seconds"] == 0 and ch[1]["label"] == "Cinematography Breakdown"
    assert ch[2]["seconds"] == 3910

    vtt = (
        "WEBVTT\n\n"
        "00:00:01.000 --> 00:00:04.000\n"
        "<c>Stop rewriting prompts</c>\n\n"
        "00:00:04.000 --> 00:00:07.000\n"
        "Stop rewriting prompts\n\n"
        "00:01:10.000 --> 00:01:15.000\n"
        "Here is the deep architectural takeaway.\n"
    )
    full, hook = parse_vtt_transcript(vtt)
    assert "Stop rewriting prompts" in full
    assert "deep architectural takeaway" in full
    assert "Stop rewriting prompts" in hook
    assert "deep architectural takeaway" not in hook


def test_synthesize_verify_and_index_card_sqlite(tmp_path: Path) -> None:
    meta = VideoMetadata(
        playlist_id="PLTEST1234567890",
        playlist_item_id="UExURVNUITEM1",
        video_id="abc12345678",
        title="How Top Tech YouTubers Cut 30-Second Hooks",
        channel="Creator Lab",
        channel_id="UC123",
        published_at="2026-12-01T12:00:00Z",
        added_at="2026-12-20T12:00:00Z",
        duration_seconds=740,
        view_count=125000,
        like_count=6250,
        comment_count=410,
        like_rate_pct=5.0,
        comment_rate_pct=0.328,
        views_per_day=5952.4,
        tags=["filmmaking", "youtube", "editing"],
        chapters=[{"seconds": 0, "timestamp": "00:00", "label": "Hook"}],
        description="See https://example.com/rig",
        thumbnail_url="https://i.ytimg.com/vi/abc12345678/hqdefault.jpg",
        extracted_urls=["https://example.com/rig"],
    )

    def stub_llm(_prompt: str) -> str:
        return (
            "## Subject Knowledge\n- Tight visual proof in first 15s increases retention.\n\n"
            "## Filmmaking & Cinematography\n- Uses 24mm A-cam + macro B-roll on 3-second cut cadence.\n\n"
            "## YouTuber Metrics & Packaging\n- 5.0% like-to-view rate signals strong audience alignment.\n"
        )

    card_text, mode = synthesize_knowledge_card(
        meta,
        {"transcript": "Opening hook text", "hook_transcript": "Opening hook text", "coverage": ["speech_transcript_vtt"], "assets": []},
        llm_fn=stub_llm,
    )
    assert mode == "llm"
    card_path = tmp_path / "abc12345678-hooks.md"
    card_path.write_text(card_text, encoding="utf-8")
    assert verify_card_complete(card_path) is True

    refs_db = tmp_path / "youtube_references.sqlite3"
    index_card_sqlite(
        refs_db,
        meta,
        card_path=card_path,
        synthesis_mode=mode,
        coverage=["speech_transcript_vtt"],
        assets=[],
        card_text=card_text,
    )
    with sqlite3.connect(refs_db) as conn:
        row = conn.execute(
            "SELECT video_id, playlist_item_id, like_rate_pct, removed_from_playlist FROM playlist_kb_cards"
        ).fetchone()
    assert row == ("abc12345678", "UExURVNUITEM1", 5.0, 0)


def test_drain_staged_removal_queue_fail_closed(tmp_path: Path, monkeypatch) -> None:
    import jaeger_youtube.playlist_kb as pkb

    valid_card = tmp_path / "valid.md"
    valid_card.write_text(
        "## Subject Knowledge\n- A\n\n## Filmmaking & Cinematography\n- B\n\n## YouTuber Metrics & Packaging\n- C\n"
        + ("details " * 50),
        encoding="utf-8",
    )
    incomplete_card = tmp_path / "incomplete.md"
    incomplete_card.write_text("## Subject Knowledge\n- Missing other sections\n", encoding="utf-8")

    refs_db = tmp_path / "youtube_references.sqlite3"
    meta = VideoMetadata(
        playlist_id="PLTEST1234567890",
        playlist_item_id="ITEM_VALID",
        video_id="vid_valid_1",
        title="Valid",
        channel="Ch",
        channel_id="UC",
        published_at="2026-12-01T12:00:00Z",
        added_at="2026-12-20T12:00:00Z",
        duration_seconds=300,
        view_count=1000,
        like_count=50,
        comment_count=5,
        like_rate_pct=5.0,
        comment_rate_pct=0.5,
        views_per_day=100.0,
        tags=[],
        chapters=[],
        description="",
        thumbnail_url="",
        extracted_urls=[],
    )
    index_card_sqlite(
        refs_db,
        meta,
        card_path=valid_card,
        synthesis_mode="llm",
        coverage=[],
        assets=[],
        card_text=valid_card.read_text(encoding="utf-8"),
    )

    deleted_ids: list[str] = []
    monkeypatch.setattr(pkb, "delete_playlist_item_verified", lambda item_id, _tok: (deleted_ids.append(item_id) or True, "deleted"))

    queue = {
        "vid_valid_1": {"video_id": "vid_valid_1", "playlist_item_id": "ITEM_VALID", "card_path": str(valid_card)},
        "vid_bad_2": {"video_id": "vid_bad_2", "playlist_item_id": "ITEM_BAD", "card_path": str(incomplete_card)},
    }
    removed = pkb._drain_staged_removal_queue(
        queue,
        refs_db=refs_db,
        write_token="ya29.fake-token",
        max_deletes=5,
        removed_count=0,
    )
    assert removed == 1
    assert deleted_ids == ["ITEM_VALID"]
    assert "vid_valid_1" not in queue
    assert "vid_bad_2" in queue
    with sqlite3.connect(refs_db) as conn:
        flag = conn.execute("SELECT removed_from_playlist FROM playlist_kb_cards WHERE video_id='vid_valid_1'").fetchone()[0]
    assert flag == 1
