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


def test_process_playlist_batch_paginates_past_known_page_and_skips_unverified_index(tmp_path: Path, monkeypatch) -> None:
    import jaeger_youtube.playlist_kb as pkb

    def make_meta(vid: str) -> VideoMetadata:
        return VideoMetadata(
            playlist_id="PLPAGE",
            playlist_item_id=f"PI_{vid}",
            video_id=vid,
            title=f"Video {vid}",
            channel="Ch",
            channel_id="UC",
            published_at="2026-12-01T12:00:00Z",
            added_at="2026-12-20T12:00:00Z",
            duration_seconds=120,
            view_count=100,
            like_count=5,
            comment_count=1,
            like_rate_pct=5.0,
            comment_rate_pct=1.0,
            views_per_day=10.0,
            tags=[],
            chapters=[],
            description="",
            thumbnail_url="",
            extracted_urls=[],
        )

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    kb_dir = tmp_path / "kb"
    refs_db = state_dir / "youtube_references.sqlite3"
    seed_card = tmp_path / "seed.md"
    seed_card.write_text("seed", encoding="utf-8")
    for idx in range(15):
        index_card_sqlite(
            refs_db,
            make_meta(f"known_{idx}"),
            card_path=seed_card,
            synthesis_mode="llm",
            coverage=[],
            assets=[],
            card_text="seed",
        )

    pages_seen: list[str] = []

    def fake_fetch(_sd, _pl, *, max_items=15, page_token=""):
        pages_seen.append(page_token)
        if not page_token:
            return {
                "playlist_id": "PLPAGE",
                "total_results": 17,
                "next_page_token": "PAGE_2",
                "videos": [make_meta(f"known_{i}") for i in range(15)],
            }
        return {
            "playlist_id": "PLPAGE",
            "total_results": 17,
            "next_page_token": "",
            "videos": [make_meta("new_16"), make_meta("bad_17")],
        }

    monkeypatch.setattr(pkb, "fetch_playlist_batch", fake_fetch)
    monkeypatch.setattr(
        pkb,
        "fetch_transcript_and_assets",
        lambda meta, assets_dir, extract_keyframes=False: {
            "transcript": "hello",
            "hook_transcript": "hello",
            "transcript_status": "ok",
            "coverage": ["speech_transcript_vtt"],
            "assets": [],
        },
    )

    def fake_synth(meta, _extracted, **_kw):
        if meta.video_id == "bad_17":
            return "# Incomplete stub", "stub"
        return (
            "## Subject Knowledge\n- A\n\n## Filmmaking & Cinematography\n- B\n\n## YouTuber Metrics & Packaging\n- C\n"
            + ("detail " * 60),
            "llm",
        )

    monkeypatch.setattr(pkb, "synthesize_knowledge_card", fake_synth)
    res = pkb.process_playlist_batch(
        state_dir=state_dir,
        knowledge_dir=kb_dir,
        playlist_id="PLPAGE",
        limit=2,
        llm_fn=lambda _: "",
    )
    assert pages_seen == ["", "PAGE_2"]
    assert res["playlist_total_results"] == 17
    assert [it["video_id"] for it in res["items"]] == ["new_16", "bad_17"]
    indexed = pkb.load_ingested_video_ids(refs_db)
    assert "new_16" in indexed
    assert "bad_17" not in indexed


def test_vtt_rolling_overlap_and_exact_30s_hook_boundary() -> None:
    vtt = (
        "WEBVTT\n\n"
        "00:00:01.000 --> 00:00:04.000\n"
        "alpha beta\n\n"
        "00:00:04.000 --> 00:00:07.000\n"
        "alpha beta\n\n"
        "00:00:07.000 --> 00:00:10.000\n"
        "beta gamma\n\n"
        "00:00:29.500 --> 00:00:31.000\n"
        "alpha beta\n\n"
        "00:00:32.000 --> 00:00:35.000\n"
        "after thirty seconds\n"
    )
    full, hook = parse_vtt_transcript(vtt)
    # Rolling overlap ("beta") trimmed, nonadjacent intentional repeat ("alpha beta") preserved
    assert full == "alpha beta gamma alpha beta after thirty seconds"
    # Exact 30s hook excludes 32s cue
    assert hook == "alpha beta gamma alpha beta"
    assert "after thirty seconds" not in hook


def test_playlist_three_page_cursor_resume_invalid_token_and_quota_deferral(tmp_path: Path, monkeypatch) -> None:
    import jaeger_youtube.playlist_kb as pkb

    def make_meta(vid: str) -> VideoMetadata:
        return VideoMetadata(
            playlist_id="PL3P",
            playlist_item_id=f"PI_{vid}",
            video_id=vid,
            title=f"Video {vid}",
            channel="Ch",
            channel_id="UC",
            published_at="2026-12-01T12:00:00Z",
            added_at="2026-12-20T12:00:00Z",
            duration_seconds=120,
            view_count=100,
            like_count=5,
            comment_count=1,
            like_rate_pct=5.0,
            comment_rate_pct=1.0,
            views_per_day=10.0,
            tags=[],
            chapters=[],
            description="",
            thumbnail_url="",
            extracted_urls=[],
        )

    state_dir = tmp_path / "state"
    state_dir.mkdir()
    kb_dir = tmp_path / "kb"
    calls: list[str] = []
    fail_quota = {"flag": False}
    invalidate_tok = {"flag": False}

    def fake_fetch(_sd, _pl, *, max_items=15, page_token=""):
        calls.append(page_token)
        if fail_quota["flag"]:
            raise RuntimeError("HTTP 403 quotaExceeded")
        if invalidate_tok["flag"] and page_token == "TOK_B":
            invalidate_tok["flag"] = False
            raise RuntimeError("HTTP 400 invalid pageToken")
        if not page_token:
            return {"playlist_id": "PL3P", "total_results": 3, "next_page_token": "TOK_B", "videos": [make_meta("v1")]}
        if page_token == "TOK_B":
            return {"playlist_id": "PL3P", "total_results": 3, "next_page_token": "TOK_C", "videos": [make_meta("v2")]}
        return {"playlist_id": "PL3P", "total_results": 3, "next_page_token": "", "videos": [make_meta("v3")]}

    monkeypatch.setattr(pkb, "fetch_playlist_batch", fake_fetch)
    monkeypatch.setattr(
        pkb,
        "fetch_transcript_and_assets",
        lambda meta, assets_dir, extract_keyframes=False: {
            "transcript": "t", "hook_transcript": "t", "transcript_status": "ok", "coverage": [], "assets": []
        },
    )
    valid_card = "## Subject Knowledge\n- A\n\n## Filmmaking & Cinematography\n- B\n\n## YouTuber Metrics & Packaging\n- C\n" + ("x" * 300)
    monkeypatch.setattr(pkb, "synthesize_knowledge_card", lambda *_a, **_kw: (valid_card, "llm"))

    t0 = 1_700_000_000.0
    # Batch 1 ingests v1 and saves cursor TOK_B
    r1 = pkb.process_playlist_batch(state_dir=state_dir, knowledge_dir=kb_dir, playlist_id="PL3P", limit=1, llm_fn=lambda _: "", now=t0)
    assert [i["video_id"] for i in r1["items"]] == ["v1"] and r1["has_more"] is True

    # Batch 2 encounters invalid TOK_B, resets to page 1, skips v1, ingests v2
    invalidate_tok["flag"] = True
    r2 = pkb.process_playlist_batch(state_dir=state_dir, knowledge_dir=kb_dir, playlist_id="PL3P", limit=1, llm_fn=lambda _: "", now=t0 + 10)
    assert [i["video_id"] for i in r2["items"]] == ["v2"]

    # Batch 3 hits quotaExceeded -> deferred until UTC midnight
    fail_quota["flag"] = True
    r3 = pkb.process_playlist_batch(state_dir=state_dir, knowledge_dir=kb_dir, playlist_id="PL3P", limit=1, llm_fn=lambda _: "", now=t0 + 20)
    assert r3["ok"] is False and r3["deferred"] is True and r3["reason"] == "quota_exceeded"

    # While deferred, zero API calls are made
    before_calls = len(calls)
    r4 = pkb.process_playlist_batch(state_dir=state_dir, knowledge_dir=kb_dir, playlist_id="PL3P", limit=1, llm_fn=lambda _: "", now=t0 + 30)
    assert r4["deferred"] is True and len(calls) == before_calls

    # After UTC midnight reset, resumes and ingests v3 cleanly
    fail_quota["flag"] = False
    r5 = pkb.process_playlist_batch(state_dir=state_dir, knowledge_dir=kb_dir, playlist_id="PL3P", limit=1, llm_fn=lambda _: "", now=r3["reset_at"] + 1)
    assert [i["video_id"] for i in r5["items"]] == ["v3"] and r5["exhausted"] is True

    # Deleted card on disk is detected and retried on next run (YT-02)
    Path(r5["items"][0]["card_path"]).unlink()
    assert "v3" not in pkb.load_ingested_video_ids(state_dir / "youtube_references.sqlite3", require_existing_files=True)
