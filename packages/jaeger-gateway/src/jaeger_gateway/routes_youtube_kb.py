"""Fail-closed aiohttp routes for YouTube Playlist Knowledge Base ingestion & cleanup.

Endpoints:
- `POST /v1/youtube/playlist-kb/ingest`  — ingest bounded playlist batch into Knowledge Cards
  (never deletes playlist items).
- `POST /v1/youtube/playlist-kb/cleanup` — inspect or remove verified playlist items with
  strict fail-closed defaults: `dry_run=True` by default, explicit `owner_approved=True`
  required for live deletion, and `verify_card_complete(card_path)` enforced for every item.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aiohttp import web

from .routes_helpers import ACTOR_KEY, has_owner_access, optional_json_body

logger = logging.getLogger(__name__)

_DEFAULT_PLAYLIST_ID = "PLDbzp3szLULMT80cBch4-kCW_zyEKF6nE"


def _is_authorized_owner(request: web.Request) -> bool:
    """Enforce owner authorization when Gateway auth ran, else loopback-only fail-closed."""
    if ACTOR_KEY in request:
        return has_owner_access(request)
    return request.remote in ("127.0.0.1", "::1")


def _load_removal_queue(queue_path: Path) -> dict[str, dict[str, Any]]:
    if not queue_path.is_file():
        return {}
    try:
        raw = json.loads(queue_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.debug("Could not parse YouTube removal queue %s: %s", queue_path, exc, exc_info=True)
        return {}
    if not isinstance(raw, list):
        return {}
    return {
        str(item["video_id"]): dict(item)
        for item in raw
        if isinstance(item, dict) and item.get("video_id")
    }


def _collect_cleanup_candidates(
    *,
    refs_db: Path,
    queue_path: Path,
    video_ids: set[str] | None,
) -> list[dict[str, Any]]:
    """Gather unremoved playlist KB candidates from removal_queue.json and SQLite."""
    by_vid: dict[str, dict[str, Any]] = _load_removal_queue(queue_path)
    if refs_db.is_file():
        with sqlite3.connect(str(refs_db)) as conn:
            tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "playlist_kb_cards" in tbls:
                rows = conn.execute(
                    "SELECT video_id, playlist_id, playlist_item_id, title, card_path "
                    "FROM playlist_kb_cards WHERE COALESCE(removed_from_playlist, 0) = 0 "
                    "ORDER BY ingested_at ASC"
                ).fetchall()
                for vid, pid, item_id, title, card_path in rows:
                    vid_s = str(vid)
                    if vid_s not in by_vid:
                        by_vid[vid_s] = {
                            "video_id": vid_s,
                            "playlist_id": str(pid or ""),
                            "playlist_item_id": str(item_id or ""),
                            "title": str(title or ""),
                            "card_path": str(card_path or ""),
                        }

    if video_ids is not None:
        return [
            by_vid.get(vid)
            or {"video_id": vid, "playlist_id": "", "playlist_item_id": "", "title": "", "card_path": ""}
            for vid in sorted(video_ids)
        ]

    return list(by_vid.values())


def _resolve_cleanup_ops(
    verify_card_fn: Callable[[Path], bool] | None,
    token_loader_fn: Callable[[Path, Path], str | None] | None,
    delete_item_fn: Callable[[str, str], tuple[bool, str]] | None,
    mark_removed_fn: Callable[[Path, str], None] | None,
) -> tuple[
    Callable[[Path], bool],
    Callable[[Path, Path], str | None],
    Callable[[str, str], tuple[bool, str]],
    Callable[[Path, str], None],
]:
    if verify_card_fn and token_loader_fn and delete_item_fn and mark_removed_fn:
        return verify_card_fn, token_loader_fn, delete_item_fn, mark_removed_fn
    from jaeger_youtube.playlist_kb_store import (
        delete_playlist_item_verified,
        load_youtube_write_token,
        mark_video_removed,
        verify_card_complete,
    )

    return (
        verify_card_fn or verify_card_complete,
        token_loader_fn or load_youtube_write_token,
        delete_item_fn or delete_playlist_item_verified,
        mark_removed_fn or mark_video_removed,
    )


def _evaluate_and_execute_cleanup(
    *,
    refs_db: Path,
    queue_path: Path,
    token_path: Path,
    client_path: Path,
    target_vids: set[str] | None,
    dry_run: bool,
    owner_approved: bool,
    approval_note: str,
    max_deletes: int,
    verifier: Callable[[Path], bool],
    loader: Callable[[Path, Path], str | None],
    deleter: Callable[[str, str], tuple[bool, str]],
    marker: Callable[[Path, str], None],
) -> tuple[int, dict[str, Any]]:
    """Classify verified vs unverified candidates and execute fail-closed deletion."""
    candidates = _collect_cleanup_candidates(refs_db=refs_db, queue_path=queue_path, video_ids=target_vids)
    eligible: list[dict[str, Any]] = []
    blocked_unverified: list[dict[str, Any]] = []

    for cand in candidates:
        vid = str(cand.get("video_id") or "").strip()
        item_id = str(cand.get("playlist_item_id") or "").strip()
        card_path_str = str(cand.get("card_path") or "").strip()
        card_ok = bool(card_path_str) and verifier(Path(card_path_str))
        if not item_id or not card_ok:
            blocked_unverified.append({
                "video_id": vid,
                "playlist_item_id": item_id,
                "card_path": card_path_str,
                "reason": "missing_playlist_item_id" if not item_id else "card_not_verified",
            })
        else:
            eligible.append({
                "video_id": vid,
                "playlist_item_id": item_id,
                "title": str(cand.get("title") or ""),
                "card_path": card_path_str,
                "card_verified": True,
            })

    if dry_run:
        return 200, {
            "ok": True,
            "dry_run": True,
            "owner_approved": owner_approved,
            "eligible_count": len(eligible),
            "blocked_unverified_count": len(blocked_unverified),
            "removed_count": 0,
            "eligible": eligible[:max_deletes],
            "blocked_unverified": blocked_unverified,
            "removed": [],
            "failed": [],
        }

    if not eligible and blocked_unverified:
        return 409, {
            "ok": False,
            "code": "unverified_card_blocked",
            "error": "Refusing playlist deletion: no candidates have a verified complete Knowledge Card.",
            "dry_run": False,
            "owner_approved": True,
            "eligible_count": 0,
            "blocked_unverified_count": len(blocked_unverified),
            "removed_count": 0,
            "blocked_unverified": blocked_unverified,
            "removed": [],
        }

    if not eligible:
        return 200, {
            "ok": True,
            "dry_run": False,
            "owner_approved": True,
            "approval_note": approval_note,
            "eligible_count": 0,
            "blocked_unverified_count": 0,
            "removed_count": 0,
            "blocked_unverified": [],
            "removed": [],
            "failed": [],
        }

    write_token = loader(token_path, client_path)
    if not write_token:
        return 403, {
            "ok": False,
            "code": "youtube_write_oauth_required",
            "error": "Authorized YouTube OAuth write token is required for playlist deletion.",
            "dry_run": False,
            "owner_approved": True,
            "eligible_count": len(eligible),
            "blocked_unverified_count": len(blocked_unverified),
            "removed_count": 0,
            "blocked_unverified": blocked_unverified,
        }

    queue_map = _load_removal_queue(queue_path)
    removed: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []

    for item in eligible[:max_deletes]:
        vid = item["video_id"]
        item_id = item["playlist_item_id"]
        if not verifier(Path(item["card_path"])):
            blocked_unverified.append({
                "video_id": vid,
                "playlist_item_id": item_id,
                "card_path": item["card_path"],
                "reason": "card_not_verified",
            })
            continue
        ok_del, detail = deleter(item_id, write_token)
        if ok_del:
            if refs_db.is_file():
                marker(refs_db, vid)
            queue_map.pop(vid, None)
            removed.append({
                "video_id": vid,
                "playlist_item_id": item_id,
                "card_path": item["card_path"],
                "detail": detail,
            })
        else:
            failed.append({"video_id": vid, "playlist_item_id": item_id, "detail": detail})

    if queue_path.is_file() or queue_map:
        queue_path.parent.mkdir(parents=True, exist_ok=True)
        queue_path.write_text(json.dumps(list(queue_map.values()), indent=2), encoding="utf-8")

    return 200, {
        "ok": True,
        "dry_run": False,
        "owner_approved": True,
        "approval_note": approval_note,
        "eligible_count": len(eligible),
        "blocked_unverified_count": len(blocked_unverified),
        "removed_count": len(removed),
        "removed": removed,
        "blocked_unverified": blocked_unverified,
        "failed": failed,
    }


def _parse_cleanup_request(body: dict[str, Any]) -> tuple[dict[str, Any] | None, web.Response | None]:
    raw_dry_run = body.get("dry_run", True)
    if not isinstance(raw_dry_run, bool):
        return None, web.json_response({"ok": False, "error": "dry_run must be a boolean"}, status=400)

    raw_approved = body.get("owner_approved", False)
    if not isinstance(raw_approved, bool):
        return None, web.json_response({"ok": False, "error": "owner_approved must be a boolean"}, status=400)

    try:
        max_deletes = max(1, min(25, int(body.get("max_deletes", 5))))
    except (TypeError, ValueError):
        return None, web.json_response({"ok": False, "error": "max_deletes must be an integer"}, status=400)

    raw_video_ids = body.get("video_ids")
    target_vids: set[str] | None = None
    if raw_video_ids is not None:
        if not isinstance(raw_video_ids, list):
            return None, web.json_response({"ok": False, "error": "video_ids must be a list of strings"}, status=400)
        target_vids = {str(v).strip() for v in raw_video_ids if str(v).strip()}

    if not raw_dry_run and not raw_approved:
        return None, web.json_response(
            {
                "ok": False,
                "code": "owner_approval_required",
                "error": "Explicit owner_approved=true is required when dry_run=false.",
                "dry_run": False,
                "owner_approved": False,
                "removed_count": 0,
            },
            status=403,
        )

    return {
        "dry_run": raw_dry_run,
        "owner_approved": raw_approved,
        "approval_note": str(body.get("approval_note") or "").strip(),
        "max_deletes": max_deletes,
        "target_vids": target_vids,
    }, None


def register_youtube_kb_routes(
    app: web.Application,
    *,
    state_dir: Path | None = None,
    knowledge_dir: Path | None = None,
    token_path: Path | None = None,
    shared_brain_db: Path | None = None,
    ingest_fn: Callable[..., dict[str, Any]] | None = None,
    verify_card_fn: Callable[[Path], bool] | None = None,
    token_loader_fn: Callable[[Path, Path], str | None] | None = None,
    delete_item_fn: Callable[[str, str], tuple[bool, str]] | None = None,
    mark_removed_fn: Callable[[Path, str], None] | None = None,
) -> None:
    """Register fail-closed `/v1/youtube/playlist-kb/ingest` and `/v1/youtube/playlist-kb/cleanup`."""

    resolved_state = state_dir or (Path.home() / ".jaeger")
    resolved_kb = knowledge_dir or (Path.home() / "Jaeger Workspace" / "Knowledge" / "youtube")
    resolved_token = token_path or (Path.home() / ".config" / "jaeger-youtube-research" / "youtube-write.json")
    resolved_shared_brain = (
        shared_brain_db if shared_brain_db is not None else (Path.home() / "Jaeger Workspace" / "shared_brain.sqlite3")
    )

    async def youtube_playlist_kb_ingest(request: web.Request) -> web.Response:
        if not _is_authorized_owner(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        body = await optional_json_body(request)
        if body.get("remove_verified"):
            return web.json_response(
                {
                    "ok": False,
                    "code": "deletion_disallowed_on_ingest",
                    "error": "Playlist deletion is not permitted on /ingest; use /v1/youtube/playlist-kb/cleanup.",
                },
                status=400,
            )
        playlist_id = str(body.get("playlist_id") or _DEFAULT_PLAYLIST_ID).strip()
        try:
            limit = max(1, min(20, int(body.get("limit", 3))))
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "error": "limit must be an integer"}, status=400)

        runner = ingest_fn
        if runner is None:
            from jaeger_youtube.playlist_kb import process_playlist_batch

            runner = process_playlist_batch

        try:
            result = await asyncio.to_thread(
                runner,
                state_dir=resolved_state,
                knowledge_dir=resolved_kb,
                playlist_id=playlist_id,
                limit=limit,
                extract_keyframes=bool(body.get("extract_keyframes", False)),
                remove_verified=False,
                model=str(body.get("model") or os.environ.get("JAEGER_YOUTUBE_KB_MODEL", "codex:gpt-6-sol")).strip(),
                endpoint_url=str(body.get("endpoint_url") or "http://127.0.0.1:33418/v1/chat/completions").strip(),
                shared_brain_db=resolved_shared_brain,
            )
        except FileNotFoundError as exc:
            return web.json_response({"ok": False, "code": "not_configured", "error": str(exc)}, status=503)
        except (ValueError, RuntimeError) as exc:
            return web.json_response({"ok": False, "code": "ingest_failed", "error": str(exc)}, status=400)

        return web.json_response({"ok": True, "mode": "ingest", **result}, headers={"Cache-Control": "no-store"})

    async def youtube_playlist_kb_cleanup(request: web.Request) -> web.Response:
        if not _is_authorized_owner(request):
            return web.json_response({"ok": False, "error": "Owner access required."}, status=403)
        body = await optional_json_body(request)
        parsed, err_resp = _parse_cleanup_request(body)
        if err_resp is not None or parsed is None:
            return err_resp or web.json_response({"ok": False, "error": "invalid request"}, status=400)

        verifier, loader, deleter, marker = _resolve_cleanup_ops(
            verify_card_fn, token_loader_fn, delete_item_fn, mark_removed_fn
        )
        status_code, payload = await asyncio.to_thread(
            _evaluate_and_execute_cleanup,
            refs_db=resolved_state / "youtube_references.sqlite3",
            queue_path=resolved_kb / "removal_queue.json",
            token_path=resolved_token,
            client_path=resolved_state / "secrets" / "youtube_oauth_client.json",
            target_vids=parsed["target_vids"],
            dry_run=parsed["dry_run"],
            owner_approved=parsed["owner_approved"],
            approval_note=parsed["approval_note"],
            max_deletes=parsed["max_deletes"],
            verifier=verifier,
            loader=loader,
            deleter=deleter,
            marker=marker,
        )
        return web.json_response(payload, status=status_code, headers={"Cache-Control": "no-store"})

    app.router.add_post("/v1/youtube/playlist-kb/ingest", youtube_playlist_kb_ingest)
    app.router.add_post("/v1/youtube/playlist-kb/cleanup", youtube_playlist_kb_cleanup)


__all__ = ["register_youtube_kb_routes"]
