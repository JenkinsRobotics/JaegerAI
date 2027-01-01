"""Research and audiovisual analysis loaded with YouTube Director."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from functools import cached_property
from pathlib import Path
from typing import Any

from .research import YouTubeReferenceLibrary

logger = logging.getLogger(__name__)


class DirectorMedia:
    """The plugin receives its model lease and storage root from the host."""

    root: Path
    model_slot: Callable[..., Any]

    @cached_property
    def references(self) -> YouTubeReferenceLibrary:
        return YouTubeReferenceLibrary(self.root)

    def watch_video(
        self, video_id: str, start: float, seconds: float, *, playlist: str = ""
    ) -> dict[str, Any]:
        from jaeger_youtube import (
            extract_video_id,
            fetch_video_captions,
            measure_scene_pacing,
            retrieve_video_to_intake,
        )
        from jaeger_youtube.av_analysis import watch_recorded_video

        vid = extract_video_id(video_id)
        if not vid:
            raise ValueError("Provide a valid YouTube URL or 11-character video ID.")
        source = retrieve_video_to_intake(self.root, vid)
        pacing = measure_scene_pacing(source, sample_seconds=120.0)
        captions = fetch_video_captions(vid, timeout=18)
        model = "local-audiovisual-video"
        with self.model_slot(model, estimated_gb=9):
            report = watch_recorded_video(
                source, self.root, start_seconds=start, seconds=seconds
            )
        saved = self.references.upsert(
            {
                "video_id": vid,
                "title": captions.get("title") or "",
                "channel": captions.get("channel") or "",
                "playlist_id": playlist,
                "playlist_title": playlist,
                "duration_s": pacing.get("duration_s")
                or captions.get("duration_s")
                or 0.0,
                "view_count": captions.get("view_count"),
                "transcript": captions.get("transcript") or "",
                "av_observations": str(report.get("observations") or ""),
                "pacing": pacing if pacing.get("ok") else {},
                "tags": captions.get("tags") or [],
            }
        )
        return report | {
            "video_id": vid,
            "title": saved.get("title"),
            "channel": saved.get("channel"),
            "source": f"https://www.youtube.com/watch?v={vid}",
            "pacing": pacing,
            "transcript_preview": (saved.get("transcript") or "")[:1200],
            "saved_to_reference_library": True,
        }

    def youtube_research_tool(self, args: Mapping[str, Any]) -> dict[str, Any]:
        from jaeger_youtube import (
            fetch_playlist_items,
            fetch_video_captions,
            search_videos_hybrid,
            synthesize_style_brief,
        )

        action = str(args.get("action") or "").strip().lower()
        if action == "search":
            return search_videos_hybrid(
                self.root,
                str(args.get("query") or ""),
                limit=int(args.get("limit") or 8),
            )
        if action == "playlist":
            return fetch_playlist_items(
                self.root,
                str(args.get("playlist") or args.get("query") or ""),
                limit=int(args.get("limit") or 20),
            )
        if action == "watch":
            return self.watch_video(
                str(args.get("video_id") or args.get("query") or ""),
                float(args.get("start_seconds") or 0.0),
                float(args.get("seconds") or 12.0),
                playlist=str(args.get("playlist") or ""),
            )
        if action == "ingest_playlist":
            pl_raw = str(args.get("playlist") or args.get("query") or "").strip()
            lim = max(1, min(int(args.get("limit") or 10), 25))
            watch_n = max(0, min(int(args.get("watch_count", 1)), 3))
            pl = fetch_playlist_items(self.root, pl_raw, limit=lim)
            ingested: list[dict[str, Any]] = []
            watched: list[str] = []
            for idx, v in enumerate(pl.get("videos") or []):
                vid = str(v.get("video_id") or "")
                if not vid:
                    continue
                cap = fetch_video_captions(vid, timeout=18)
                pacing: dict[str, Any] = {}
                av_obs = ""
                if idx < watch_n:
                    try:
                        w = self.watch_video(
                            vid,
                            float(args.get("start_seconds") or 0.0),
                            float(args.get("seconds") or 12.0),
                            playlist=str(pl.get("playlist_id") or pl_raw),
                        )
                        pacing = w.get("pacing") or {}
                        av_obs = str(w.get("observations") or "")
                        watched.append(vid)
                    except Exception:
                        logger.debug("Suppressed exception", exc_info=True)
                rec = self.references.upsert(
                    {
                        "video_id": vid,
                        "title": cap.get("title") or v.get("title") or "",
                        "channel": cap.get("channel") or v.get("channel") or "",
                        "playlist_id": str(pl.get("playlist_id") or ""),
                        "playlist_title": str(pl.get("playlist_title") or ""),
                        "duration_s": pacing.get("duration_s")
                        or cap.get("duration_s")
                        or v.get("duration_s")
                        or 0.0,
                        "view_count": cap.get("view_count")
                        if cap.get("view_count") is not None
                        else v.get("view_count"),
                        "transcript": cap.get("transcript") or "",
                        "av_observations": av_obs,
                        "pacing": pacing if pacing.get("ok") else {},
                        "tags": cap.get("tags") or [],
                    }
                )
                ingested.append(
                    {
                        "video_id": vid,
                        "title": rec["title"],
                        "has_transcript": bool(rec["transcript"]),
                        "watched_moving_video": bool(av_obs),
                        "cuts_per_min": (rec.get("pacing") or {}).get(
                            "cuts_per_minute"
                        ),
                    }
                )
            refs = self.references.list_references(
                playlist=str(pl.get("playlist_id") or ""), limit=lim
            )
            brief = synthesize_style_brief(
                refs, topic=str(args.get("topic") or pl.get("playlist_title") or "")
            )
            return {
                "ok": True,
                "backend": pl.get("backend"),
                "playlist_id": pl.get("playlist_id"),
                "playlist_title": pl.get("playlist_title"),
                "ingested_count": len(ingested),
                "watched_video_ids": watched,
                "videos": ingested,
                "style_brief": brief,
            }
        if action == "library":
            refs = self.references.list_references(
                playlist=str(args.get("playlist") or ""),
                query=str(args.get("query") or ""),
                limit=int(args.get("limit") or 20),
            )
            return {
                "ok": True,
                "count": len(refs),
                "references": [
                    {
                        "video_id": r["video_id"],
                        "title": r["title"],
                        "channel": r["channel"],
                        "playlist_title": r["playlist_title"],
                        "duration_s": r["duration_s"],
                        "has_transcript": bool(r["transcript"]),
                        "has_av_observations": bool(r["av_observations"]),
                        "pacing": r["pacing"],
                        "url": r["url"],
                    }
                    for r in refs
                ],
            }
        if action == "style_brief":
            refs = self.references.list_references(
                playlist=str(args.get("playlist") or ""),
                query=str(args.get("query") or ""),
                limit=int(args.get("limit") or 20),
            )
            return synthesize_style_brief(
                refs, topic=str(args.get("topic") or args.get("query") or "")
            )
        raise ValueError(f"Unknown youtube_research action: {action!r}")

    def inspect_video_frames(
        self, media: Path, scratch: Path, duration: float
    ) -> dict[str, Any]:
        from jaeger_youtube.av_analysis import describe_sampled_frames

        model_id = "qwen3-vl:8b"
        with self.model_slot(model_id, estimated_gb=8):
            return describe_sampled_frames(media, scratch, duration, model_id)

    def latest_playlist_video_tool(self, args: Mapping[str, Any]) -> dict[str, Any]:
        from jaeger_youtube.data_api import latest_playlist_video

        playlist = str(
            args.get("playlist")
            or args.get("playlist_url")
            or args.get("playlist_id")
            or args.get("url")
            or args.get("name")
            or ""
        ).strip()
        if not playlist:
            raise ValueError("playlist (name, ID, or YouTube playlist URL) is required")
        return latest_playlist_video(self.root, playlist)
