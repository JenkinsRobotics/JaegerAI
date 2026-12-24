"""Route tests for fail-closed YouTube Playlist KB ingest & cleanup endpoints."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time
from pathlib import Path
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.routes_feed_youtube import register_feed_youtube_routes
from jaeger_gateway.routes_helpers import ACTOR_KEY, SCOPES_KEY
from jaeger_gateway.routes_youtube_kb import register_youtube_kb_routes


def _complete_card_markdown(title: str) -> str:
    return (
        f"# {title}\n\n"
        "## Subject Knowledge\n"
        "- Dense domain summary covering concrete workflows, architecture, and reusable engineering takeaways.\n\n"
        "## Filmmaking & Cinematography\n"
        "- Opening 15-second visual hook paired with tight 3-second B-roll cuts and clear chapter pacing.\n\n"
        "## YouTuber Metrics & Packaging\n"
        "- 5.2% like-to-view engagement ratio with strong views-per-day velocity and curiosity-gap title.\n"
    )


def _seed_kb_state(tmp_path: Path, *, include_unverified: bool = True) -> dict[str, Any]:
    state_dir = tmp_path / "state"
    kb_dir = tmp_path / "kb"
    state_dir.mkdir(parents=True, exist_ok=True)
    kb_dir.mkdir(parents=True, exist_ok=True)

    valid_card = kb_dir / "vid_ok_1-great-video.md"
    valid_card.write_text(_complete_card_markdown("Great Video"), encoding="utf-8")

    incomplete_card = kb_dir / "vid_bad_2-stub.md"
    incomplete_card.write_text("# Incomplete stub\nToo short.\n", encoding="utf-8")

    refs_db = state_dir / "youtube_references.sqlite3"
    with sqlite3.connect(str(refs_db)) as conn:
        conn.execute(
            """CREATE TABLE playlist_kb_cards (
                video_id TEXT PRIMARY KEY,
                playlist_id TEXT NOT NULL,
                playlist_item_id TEXT NOT NULL,
                title TEXT NOT NULL,
                channel TEXT NOT NULL,
                card_path TEXT NOT NULL,
                removed_from_playlist INTEGER DEFAULT 0,
                removed_at REAL,
                ingested_at REAL NOT NULL
            )"""
        )
        conn.execute(
            """INSERT INTO playlist_kb_cards
               (video_id, playlist_id, playlist_item_id, title, channel, card_path, removed_from_playlist, ingested_at)
               VALUES (?, ?, ?, ?, ?, ?, 0, ?)""",
            ("vid_ok_1", "PL_TEST", "PI_OK_1", "Great Video", "Lab", str(valid_card), time.time()),
        )
        if include_unverified:
            conn.execute(
                """INSERT INTO playlist_kb_cards
                   (video_id, playlist_id, playlist_item_id, title, channel, card_path, removed_from_playlist, ingested_at)
                   VALUES (?, ?, ?, ?, ?, ?, 0, ?)""",
                ("vid_bad_2", "PL_TEST", "PI_BAD_2", "Stub Video", "Lab", str(incomplete_card), time.time()),
            )
        conn.commit()

    queue_items = [
        {
            "video_id": "vid_ok_1",
            "playlist_id": "PL_TEST",
            "playlist_item_id": "PI_OK_1",
            "title": "Great Video",
            "card_path": str(valid_card),
        }
    ]
    if include_unverified:
        queue_items.append({
            "video_id": "vid_bad_2",
            "playlist_id": "PL_TEST",
            "playlist_item_id": "PI_BAD_2",
            "title": "Stub Video",
            "card_path": str(incomplete_card),
        })
    (kb_dir / "removal_queue.json").write_text(json.dumps(queue_items, indent=2), encoding="utf-8")

    return {
        "state_dir": state_dir,
        "kb_dir": kb_dir,
        "refs_db": refs_db,
        "token_path": state_dir / "youtube-write.json",
    }


def test_ingest_route_status_and_disallows_deletion_flag(tmp_path: Path) -> None:
    paths = _seed_kb_state(tmp_path)
    ingest_calls: list[dict[str, Any]] = []

    def _fake_ingest(**kwargs: Any) -> dict[str, Any]:
        ingest_calls.append(kwargs)
        return {
            "ok": True,
            "playlist_id": kwargs["playlist_id"],
            "ingested_count": 2,
            "removed_count": 0,
            "staged_for_removal_count": 0,
            "items": [{"video_id": "v1", "card_verified": True}],
        }

    app = web.Application()
    register_youtube_kb_routes(
        app,
        state_dir=paths["state_dir"],
        knowledge_dir=paths["kb_dir"],
        token_path=paths["token_path"],
        ingest_fn=_fake_ingest,
    )

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            resp = await client.post("/v1/youtube/playlist-kb/ingest", json={"playlist_id": "PL_CUSTOM", "limit": 2})
            assert resp.status == 200
            data = await resp.json()
            assert data["ok"] is True
            assert data["mode"] == "ingest"
            assert data["ingested_count"] == 2
            assert data["removed_count"] == 0
            assert len(ingest_calls) == 1
            assert ingest_calls[0]["remove_verified"] is False
            assert ingest_calls[0]["playlist_id"] == "PL_CUSTOM"

            # Passing remove_verified=True to /ingest must be rejected fail-closed.
            bad = await client.post("/v1/youtube/playlist-kb/ingest", json={"remove_verified": True})
            assert bad.status == 400
            bad_data = await bad.json()
            assert bad_data["ok"] is False
            assert bad_data["code"] == "deletion_disallowed_on_ingest"
            assert len(ingest_calls) == 1

    asyncio.run(_run())


def test_cleanup_dry_run_default_and_fail_closed_approval_and_unverified_block(tmp_path: Path) -> None:
    paths = _seed_kb_state(tmp_path, include_unverified=True)
    deleted_ids: list[str] = []

    def _fake_delete(item_id: str, token: str) -> tuple[bool, str]:
        deleted_ids.append(f"{item_id}:{token}")
        return True, "HTTP 204"

    app = web.Application()
    register_youtube_kb_routes(
        app,
        state_dir=paths["state_dir"],
        knowledge_dir=paths["kb_dir"],
        token_path=paths["token_path"],
        token_loader_fn=lambda _tok, _cli: "fake-oauth-write-token",
        delete_item_fn=_fake_delete,
    )

    async def _run() -> None:
        async with TestClient(TestServer(app)) as client:
            # 1. Default body -> dry_run=True, zero deletions, separates eligible vs blocked_unverified.
            r_dry = await client.post("/v1/youtube/playlist-kb/cleanup", json={})
            assert r_dry.status == 200
            dry = await r_dry.json()
            assert dry["ok"] is True
            assert dry["dry_run"] is True
            assert dry["removed_count"] == 0
            assert dry["eligible_count"] == 1
            assert dry["blocked_unverified_count"] == 1
            assert dry["eligible"][0]["video_id"] == "vid_ok_1"
            assert dry["blocked_unverified"][0]["video_id"] == "vid_bad_2"
            assert deleted_ids == []

            # 2. dry_run=False WITHOUT owner_approved=True -> 403 fail-closed.
            r_no_auth = await client.post("/v1/youtube/playlist-kb/cleanup", json={"dry_run": False})
            assert r_no_auth.status == 403
            no_auth = await r_no_auth.json()
            assert no_auth["ok"] is False
            assert no_auth["code"] == "owner_approval_required"
            assert no_auth["removed_count"] == 0
            assert deleted_ids == []

            # 3. Targeting an unverified card even WITH owner_approved=True -> 409 fail-closed block.
            r_unver = await client.post(
                "/v1/youtube/playlist-kb/cleanup",
                json={"dry_run": False, "owner_approved": True, "video_ids": ["vid_bad_2"]},
            )
            assert r_unver.status == 409
            unver = await r_unver.json()
            assert unver["ok"] is False
            assert unver["code"] == "unverified_card_blocked"
            assert unver["removed_count"] == 0
            assert unver["blocked_unverified"][0]["video_id"] == "vid_bad_2"
            assert deleted_ids == []

            # 4. Explicit approved cleanup across mixed queue deletes ONLY verified item, never unverified.
            r_ok = await client.post(
                "/v1/youtube/playlist-kb/cleanup",
                json={"dry_run": False, "owner_approved": True, "approval_note": "Owner confirmed cleanup"},
            )
            assert r_ok.status == 200
            ok_data = await r_ok.json()
            assert ok_data["ok"] is True
            assert ok_data["dry_run"] is False
            assert ok_data["owner_approved"] is True
            assert ok_data["removed_count"] == 1
            assert [r["video_id"] for r in ok_data["removed"]] == ["vid_ok_1"]
            assert ok_data["blocked_unverified_count"] == 1
            assert [b["video_id"] for b in ok_data["blocked_unverified"]] == ["vid_bad_2"]
            assert deleted_ids == ["PI_OK_1:fake-oauth-write-token"]

    asyncio.run(_run())

    # Verify DB and removal queue updated only for vid_ok_1.
    with sqlite3.connect(str(paths["refs_db"])) as conn:
        rows = dict(conn.execute("SELECT video_id, removed_from_playlist FROM playlist_kb_cards").fetchall())
    assert rows["vid_ok_1"] == 1
    assert rows["vid_bad_2"] == 0
    remaining_q = json.loads((paths["kb_dir"] / "removal_queue.json").read_text(encoding="utf-8"))
    assert [it["video_id"] for it in remaining_q] == ["vid_bad_2"]


def test_cleanup_requires_oauth_token_and_owner_actor_and_wires_via_feed_routes(tmp_path: Path) -> None:
    paths = _seed_kb_state(tmp_path, include_unverified=False)

    # Missing write OAuth token fails closed with 403.
    app_no_tok = web.Application()
    register_youtube_kb_routes(
        app_no_tok,
        state_dir=paths["state_dir"],
        knowledge_dir=paths["kb_dir"],
        token_path=paths["token_path"],
        token_loader_fn=lambda _tok, _cli: None,
    )

    # Non-owner actor rejected with 403.
    @web.middleware
    async def _guest_middleware(request: web.Request, handler: Any) -> web.StreamResponse:
        request[ACTOR_KEY] = "guest:lan"
        request[SCOPES_KEY] = frozenset({"read"})
        return await handler(request)

    app_guest = web.Application(middlewares=[_guest_middleware])
    register_youtube_kb_routes(app_guest, state_dir=paths["state_dir"], knowledge_dir=paths["kb_dir"])

    # Verify minimal hook inside register_feed_youtube_routes mounts all 3 playlist-kb endpoints.
    app_wired = web.Application()
    register_feed_youtube_routes(app_wired)
    route_paths = {
        (r.method, r.resource.canonical)
        for r in app_wired.router.routes()
        if r.resource is not None
    }
    assert ("GET", "/v1/youtube/playlist-kb/status") in route_paths
    assert ("POST", "/v1/youtube/playlist-kb/ingest") in route_paths
    assert ("POST", "/v1/youtube/playlist-kb/cleanup") in route_paths

    async def _run() -> None:
        async with TestClient(TestServer(app_no_tok)) as c1:
            r = await c1.post(
                "/v1/youtube/playlist-kb/cleanup",
                json={"dry_run": False, "owner_approved": True},
            )
            assert r.status == 403
            body = await r.json()
            assert body["code"] == "youtube_write_oauth_required"

        async with TestClient(TestServer(app_guest)) as c2:
            r_g1 = await c2.post("/v1/youtube/playlist-kb/ingest", json={})
            r_g2 = await c2.post("/v1/youtube/playlist-kb/cleanup", json={})
            assert r_g1.status == 403
            assert r_g2.status == 403

    asyncio.run(_run())
