"""Modular aiohttp route registrations for Feed, YouTube Studio, and Workflows."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aiohttp import web

from .routes_helpers import owner_local_only
from .routes_youtube_kb import register_youtube_kb_routes


def _read_playlist_kb_status(state_dir: Path, kb_dir: Path, tok_path: Path) -> dict[str, Any]:
    """Read local YouTube Playlist KB card counts and staged removal queue."""
    refs_db = state_dir / "youtube_references.sqlite3"
    ingested, removed = 0, 0
    recent: list[dict[str, Any]] = []
    if refs_db.is_file():
        with sqlite3.connect(refs_db) as conn:
            tbls = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "playlist_kb_cards" in tbls:
                ingested = int(conn.execute("SELECT count(*) FROM playlist_kb_cards").fetchone()[0])
                removed = int(
                    conn.execute("SELECT count(*) FROM playlist_kb_cards WHERE removed_from_playlist = 1").fetchone()[0]
                )
                rows = conn.execute(
                    "SELECT video_id, title, channel, view_count, like_rate_pct, card_path, removed_from_playlist "
                    "FROM playlist_kb_cards ORDER BY ingested_at DESC LIMIT 10"
                ).fetchall()
                recent = [
                    {
                        "video_id": r[0],
                        "title": r[1],
                        "channel": r[2],
                        "views": r[3],
                        "like_rate_pct": r[4],
                        "card_path": r[5],
                        "removed": bool(r[6]),
                    }
                    for r in rows
                ]
    q_path = kb_dir / "removal_queue.json"
    staged = 0
    if q_path.is_file():
        try:
            raw = json.loads(q_path.read_text(encoding="utf-8"))
            staged = len(raw) if isinstance(raw, list) else 0
        except (OSError, ValueError):
            staged = 0
    return {
        "ok": True,
        "ingested_count": ingested,
        "removed_count": removed,
        "staged_for_removal_count": staged,
        "write_oauth_connected": tok_path.is_file(),
        "knowledge_dir": str(kb_dir),
        "recent_cards": recent,
    }


def register_feed_youtube_routes(
    app: web.Application,
    *,
    feed_store: Any = None,
    state_dir: Path | None = None,
    youtube_store: Any = None,
    models_provider: Callable[[], dict[str, Any]] | None = None,
    workflows_engine: Any = None,
    dry_run_simulator: Any = None,
) -> None:
    """Register `/v1/feed*`, `/v1/youtube*`, and `/v1/workflows*` routes."""

    state = state_dir or Path.home() / ".jaeger"
    # Preserve the existing primary profile. Secondary instances never inherit its credentials or cards.
    primary = state.resolve() == (Path.home() / ".jaeger").resolve()
    kb_root = Path.home() / "Jaeger Workspace" if primary else state / "workspace"
    kb_dir = kb_root / "Knowledge" / "youtube"
    token_root = Path.home() / ".config" if primary else state / "secrets"
    token_path = token_root / "jaeger-youtube-research" / "youtube-write.json"

    async def youtube_tools(_request: web.Request) -> web.Response:
        from jaeger_youtube import probe_youtube_toolchain

        models_info = await asyncio.to_thread(models_provider) if models_provider is not None else {}
        model_ids = [str(m.get("id") or "") for m in (models_info.get("models") or []) if isinstance(m, dict)]
        tools = await asyncio.to_thread(probe_youtube_toolchain, model_ids)
        return web.json_response({"ok": True, "tools": tools})

    async def youtube_list_episodes(_request: web.Request) -> web.Response:
        if youtube_store is None:
            return web.json_response({"ok": True, "episodes": []})
        return web.json_response({"ok": True, "episodes": [e.to_dict() for e in youtube_store.list_episodes()]})

    async def youtube_create_episode(request: web.Request) -> web.Response:
        if youtube_store is None:
            return web.json_response({"ok": False, "error": "youtube store unavailable"}, status=501)
        body = await request.json()
        ep = youtube_store.create_episode(
            title=str(body.get("title") or "Untitled Episode"),
            topic=str(body.get("topic") or ""),
            target_duration_s=int(body.get("target_duration_s", 480)),
            hook=str(body.get("hook") or ""),
            script_md=str(body.get("script_md") or ""),
        )
        return web.json_response({"ok": True, "episode": ep.to_dict()}, status=201)

    async def youtube_advance_episode(request: web.Request) -> web.Response:
        if youtube_store is None:
            return web.json_response({"ok": False, "error": "youtube store unavailable"}, status=501)
        eid = request.match_info["episode_id"]
        body = await request.json()
        if "owner_approved" in body:
            if type(body["owner_approved"]) is not bool:
                return web.json_response({"ok": False, "error": "owner_approved must be a boolean."}, status=400)
            if not owner_local_only(request):
                return web.json_response({"ok": False, "error": "Local owner approval required."}, status=403)
        ok, reason, ep = youtube_store.advance_stage(
            eid,
            target_stage=str(body.get("stage") or ""),
            owner_approved=body.get("owner_approved"),
            approval_note=str(body.get("approval_note") or ""),
        )
        return web.json_response(
            {"ok": ok, "reason": reason, "episode": ep.to_dict() if ep else None},
            status=200 if ok else (404 if reason == "episode_not_found" else 403),
        )

    async def youtube_plan_research(request: web.Request) -> web.Response:
        from jaeger_youtube import plan_phased_research

        body = await request.json()
        plan = plan_phased_research(
            str(body.get("source") or ""),
            video_ids=list(body.get("video_ids") or []),
            llm_model=str(body.get("llm_model") or "auto"),
            vlm_model=str(body.get("vlm_model") or "qwen3-vl:8b"),
        )
        return web.json_response({"ok": True, "plan": plan})

    async def youtube_export_otio(request: web.Request) -> web.Response:
        if youtube_store is None:
            return web.json_response({"ok": False, "error": "youtube store unavailable"}, status=501)
        ep = youtube_store.get_episode(request.match_info["episode_id"])
        if ep is None:
            return web.json_response({"ok": False, "error": "episode not found"}, status=404)
        fps = float(request.query.get("fps") or "24.0")
        from jaeger_youtube import export_episode_to_otio

        return web.json_response({"ok": True, "otio": export_episode_to_otio(ep, fps=fps)})

    async def feed_get(request: web.Request) -> web.Response:
        if feed_store is None:
            return web.json_response({"ok": True, "sources": [], "items": [], "unread_count": 0, "saved_count": 0})
        view = str(request.query.get("view") or "all").strip().lower()
        try:
            limit = int(request.query.get("limit") or 80)
        except ValueError:
            limit = 80
        return web.json_response(await asyncio.to_thread(feed_store.snapshot, view=view, limit=limit))

    async def feed_add_source(request: web.Request) -> web.Response:
        if feed_store is None:
            return web.json_response({"ok": False, "error": "feed store unavailable"}, status=501)
        body = await request.json()
        raw_url = str(body.get("url") or body.get("handle") or "").strip()
        try:
            res = await asyncio.to_thread(
                feed_store.add_source,
                raw_url,
                title=str(body.get("title") or ""),
                kind=str(body.get("kind") or ""),
                filter_shorts=bool(body.get("filter_shorts", True)),
                fetch_now=bool(body.get("fetch_now", True)),
            )
        except ValueError as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)
        return web.json_response(res, status=201)

    async def feed_delete_source(request: web.Request) -> web.Response:
        if feed_store is None:
            return web.json_response({"ok": False, "error": "feed store unavailable"}, status=501)
        sid = request.match_info["source_id"]
        removed = await asyncio.to_thread(feed_store.remove_source, sid)
        return web.json_response({"ok": removed, "source_id": sid}, status=200 if removed else 404)

    async def feed_refresh(request: web.Request) -> web.Response:
        if feed_store is None:
            return web.json_response({"ok": False, "error": "feed store unavailable"}, status=501)
        try:
            body = await request.json()
        except (ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError):
            body = {}
        sid = str(body.get("source_id") or "").strip()
        res = await asyncio.to_thread(feed_store.refresh_source, sid) if sid else await asyncio.to_thread(feed_store.refresh_all)
        return web.json_response(res)

    async def feed_update_item(request: web.Request) -> web.Response:
        if feed_store is None:
            return web.json_response({"ok": False, "error": "feed store unavailable"}, status=501)
        iid = request.match_info["item_id"]
        body = await request.json()
        item = await asyncio.to_thread(
            feed_store.update_item,
            iid,
            seen=body.get("seen") if "seen" in body else None,
            saved=body.get("saved") if "saved" in body else None,
            ai_digest=body.get("ai_digest") if "ai_digest" in body else None,
        )
        if item is None:
            return web.json_response({"ok": False, "error": "item not found"}, status=404)
        return web.json_response({"ok": True, "item": item.to_dict()})

    async def feed_caught_up(_request: web.Request) -> web.Response:
        if feed_store is None:
            return web.json_response({"ok": True, "marked": 0})
        return web.json_response({"ok": True, "marked": await asyncio.to_thread(feed_store.mark_all_caught_up)})

    async def feed_promote_item(request: web.Request) -> web.Response:
        if feed_store is None or youtube_store is None:
            return web.json_response({"ok": False, "error": "feed or creator store unavailable"}, status=501)
        iid = request.match_info["item_id"]
        item = await asyncio.to_thread(feed_store.update_item, iid, saved=True)
        if item is None:
            return web.json_response({"ok": False, "error": "item not found"}, status=404)
        ep = youtube_store.create_episode(
            title=item.title,
            topic=f"Inspired by {item.source_title}: {item.url}",
            hook=item.summary[:220] if item.summary else "",
            script_md=f"# Reference\n- Source: {item.source_title}\n- URL: {item.url}\n\n{item.summary}\n",
        )
        return web.json_response({"ok": True, "episode": ep.to_dict(), "item": item.to_dict()}, status=201)

    async def list_workflows(request: web.Request) -> web.Response:
        if workflows_engine is None:
            return web.json_response({"ok": True, "workflows": []})
        limit = int(request.query.get("limit", "25"))
        return web.json_response({"ok": True, "workflows": [r.to_dict() for r in workflows_engine.list_runs(limit=limit)]})

    async def create_workflow(request: web.Request) -> web.Response:
        if workflows_engine is None:
            return web.json_response({"ok": False, "error": "workflows unavailable"}, status=501)
        body = await request.json()
        run = workflows_engine.create_run(
            name=str(body.get("name") or "Workflow"),
            steps=list(body.get("steps") or []),
            context=dict(body.get("context") or {}),
        )
        return web.json_response({"ok": True, "workflow": run.to_dict()}, status=201)

    async def approve_workflow_step(request: web.Request) -> web.Response:
        if workflows_engine is None:
            return web.json_response({"ok": False, "error": "workflows unavailable"}, status=501)
        rid = request.match_info["run_id"]
        body = await request.json()
        run = workflows_engine.approve_step(rid, str(body.get("step_id") or ""), approved=bool(body.get("approved", True)), note=str(body.get("note") or ""))
        return web.json_response({"ok": True, "workflow": run.to_dict()})

    async def dry_run_workflow(request: web.Request) -> web.Response:
        if dry_run_simulator is None:
            return web.json_response({"ok": False, "error": "dry-run simulator unavailable"}, status=501)
        body = await request.json()
        report = dry_run_simulator.simulate_workflow(
            str(body.get("name") or "Workflow"), list(body.get("steps") or []), initial_context=dict(body.get("context") or {}),
        )
        return web.json_response({"ok": True, "dry_run": report.to_dict()})

    async def youtube_playlist_kb_status(_request: web.Request) -> web.Response:
        return web.json_response(
            await asyncio.to_thread(_read_playlist_kb_status, state, kb_dir, token_path),
            headers={"Cache-Control": "no-store"},
        )

    app.router.add_get("/v1/youtube/tools", youtube_tools)
    app.router.add_get("/v1/youtube/playlist-kb/status", youtube_playlist_kb_status)
    register_youtube_kb_routes(
        app, state_dir=state, knowledge_dir=kb_dir, token_path=token_path,
        shared_brain_db=kb_root / "shared_brain.sqlite3",
    )
    app.router.add_get("/v1/youtube/episodes", youtube_list_episodes)
    app.router.add_post("/v1/youtube/episodes", youtube_create_episode)
    app.router.add_post("/v1/youtube/episodes/{episode_id}/advance", youtube_advance_episode)
    app.router.add_get("/v1/youtube/episodes/{episode_id}/otio", youtube_export_otio)
    app.router.add_post("/v1/youtube/research/plan", youtube_plan_research)
    app.router.add_get("/v1/feed", feed_get)
    app.router.add_post("/v1/feed/sources", feed_add_source)
    app.router.add_delete("/v1/feed/sources/{source_id}", feed_delete_source)
    app.router.add_post("/v1/feed/refresh", feed_refresh)
    app.router.add_post("/v1/feed/caught-up", feed_caught_up)
    app.router.add_post("/v1/feed/items/{item_id}", feed_update_item)
    app.router.add_post("/v1/feed/items/{item_id}/promote", feed_promote_item)
    app.router.add_get("/v1/workflows", list_workflows)
    app.router.add_post("/v1/workflows", create_workflow)
    app.router.add_post("/v1/workflows/dry-run", dry_run_workflow)
    app.router.add_post("/v1/workflows/{run_id}/approve", approve_workflow_step)


__all__ = ["register_feed_youtube_routes"]
