"""Compatibility tool names. The Director service owns availability and all studio state."""

from typing import Any

from ..director_bridge import director, require_director
from . import ToolRegFn


def register_youtube_tools(runtime: Any, register: ToolRegFn) -> None:
    def reg(*args, **kwargs):
        register(*args, enabled_when=lambda: director(runtime) is not None, **kwargs)

    reg(
        "youtube_latest_playlist_video",
        "Find the most recently added video in a configured YouTube playlist by name, ID, or URL. "
        "Uses official playlistItems.list addition timestamps across all pages.",
        {
            "type": "object",
            "properties": {
                "playlist": {"type": "string", "minLength": 1, "maxLength": 200},
                "url": {"type": "string", "maxLength": 200},
                "playlist_id": {"type": "string", "maxLength": 150},
            },
        },
        runtime._latest_playlist_video,
        read_only=True,
        source="jaeger-youtube",
    )
    reg(
        "youtube_watch_video",
        "Watch moving video and synchronized audio from ANY YouTube URL or 11-char video ID using the local "
        "configured local audiovisual model (4 FPS + raw waveform in one turn), measure scene-cut pacing, "
        "extract captions, and save into Jaeger's YouTube Reference Library for future content production. "
        "Auto-retrieves bounded <=480p media via yt-dlp when not already captured. Up to 12 seconds per call.",
        {
            "type": "object",
            "properties": {
                "video_id": {"type": "string", "description": "YouTube URL or 11-character video ID"},
                "start_seconds": {"type": "number", "minimum": 0},
                "seconds": {"type": "number", "exclusiveMinimum": 0, "maximum": 12},
                "playlist": {"type": "string", "description": "Optional playlist ID or title to tag this reference under"},
            },
            "required": ["video_id"],
        },
        lambda args: runtime._watch_video(
            args["video_id"],
            args.get("start_seconds", 0),
            args.get("seconds", 12),
            playlist=str(args.get("playlist") or ""),
        ),
        read_only=True,
        source="jaeger-youtube",
    )
    reg(
        "youtube_research",
        "End-to-end YouTube multimodal research & Style-DNA production tool (supports BOTH built-in YouTube "
        "Data API v3 AND 3rd-party yt-dlp/ffmpeg/local audiovisual inference). Actions: "
        "'search' (hybrid API + yt-dlp), 'playlist' (list items in any playlist URL/ID/saved name), "
        "'ingest_playlist' (save playlist videos + transcripts + optional moving-video watch into Reference Library), "
        "'watch' (watch moving video + audio + scene-cut pacing and save reference), "
        "'library' (search/list ingested reference videos), "
        "'style_brief' (synthesize concrete cuts/min, shot length, WPM, hooks & visual Style DNA to match when producing content).",
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["search", "playlist", "ingest_playlist", "watch", "library", "style_brief"],
                },
                "query": {"type": "string", "description": "Search query or library filter"},
                "playlist": {"type": "string", "description": "YouTube playlist URL, ID, or saved playlist name"},
                "video_id": {"type": "string", "description": "YouTube URL or 11-char video ID"},
                "topic": {"type": "string", "description": "Target production topic for style_brief"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                "watch_count": {"type": "integer", "minimum": 0, "maximum": 3, "description": "Videos to watch with the configured local audiovisual model during ingest_playlist"},
                "start_seconds": {"type": "number", "minimum": 0},
                "seconds": {"type": "number", "exclusiveMinimum": 0, "maximum": 12},
            },
            "required": ["action"],
        },
        runtime._youtube_research_tool,
        read_only=False,
        source="jaeger-youtube",
    )
    reg(
        "youtube_analyze_video",
        "Analyze actual audio and video from one public YouTube video ID or a workspace video file. "
        "Returns timestamped Whisper speech and local visual frame observations, or specific blockers. "
        "Use it for requests to watch a video. Report source, timestamped findings, inferences and coverage.",
        {
            "type": "object",
            "properties": {
                "video_id": {"type": "string", "pattern": "^[A-Za-z0-9_-]{11}$"},
                "local_file": {"type": "string"},
            },
        },
        lambda args: __import__("jaeger_youtube.av_analysis", fromlist=["analyze_video"]).analyze_video(
            runtime.workspace, video_id=args.get("video_id", ""), local_file=args.get("local_file", ""),
            visual_analysis=runtime._inspect_video_frames,
        ),
        read_only=True,
        source="jaeger-youtube",
    )
    reg(
        "youtube_search",
        "Search public YouTube videos via built-in YouTube Data API v3 with automatic 3rd-party yt-dlp fallback. "
        "Returns titles, channels, view counts, descriptions, and watch URLs. Read-only.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 250},
                "limit": {"type": "integer", "minimum": 1, "maximum": 10},
            },
            "required": ["query"],
        },
        lambda args: __import__("jaeger_youtube", fromlist=["search_videos_hybrid"]).search_videos_hybrid(
            runtime.state_dir, args["query"], limit=int(args.get("limit", 6)),
        ),
        read_only=True,
        source="jaeger-youtube",
    )
    reg(
        "youtube_browse",
        "Supervised YouTube browsing in the Gateway-owned browser tab. Actions: "
        "'open' (YouTube URL only, host allowlisted), 'scroll_once' (exactly one step up/down, "
        "then a read-only snapshot), 'observe' (read-only snapshot), 'approve' (mint the owner "
        "approval token required by mutating actions), 'stop' (visible stop control: latches the "
        "session off, irreversible). Every mutating action requires the approval token and fails "
        "closed under the global E-Stop. Credentials stay inside the browser; page content is "
        "returned as untrusted data. Requires JAEGER_BROWSER_PORT and JAEGER_BROWSER_TOKEN.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["open", "scroll_once", "observe", "approve", "stop"]},
                "url": {"type": "string"},
                "direction": {"type": "string", "enum": ["up", "down"]},
                "approval": {"type": "string"},
            },
            "required": ["action"],
        },
        lambda args: runtime._youtube_browse(
            str(args["action"]),
            url=str(args.get("url") or ""),
            direction=str(args.get("direction") or "down"),
            approval=str(args.get("approval") or "") or None,
        ),
        read_only=False,
        source="jaeger-youtube",
    )
    reg(
        "youtube_studio",
        "List or create YouTube Channel Studio episodes (32 GB single-heavy-model pipeline; never auto-publishes).",
        {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["list", "create"]},
                "title": {"type": "string"},
                "topic": {"type": "string"},
                "target_duration_s": {"type": "integer"},
            },
            "required": ["mode"],
        },
        lambda args: (
            [e.to_dict() for e in require_director(runtime).episodes.list_episodes()]
            if args["mode"] == "list"
            else require_director(runtime).episodes.create_episode(
                title=str(args.get("title") or "Untitled Episode"),
                topic=str(args.get("topic") or ""),
                target_duration_s=int(args.get("target_duration_s") or 480),
            ).to_dict()
        ),
        read_only=False,
        source="jaeger-youtube",
    )
    reg(
        "media_archive",
        "Search or add timestamped clips in the Media Archive (distinguishing genuine recordings from reconstructions).",
        {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["search", "add"]},
                "query": {"type": "string"},
                "kind": {"type": "string"},
                "source_path": {"type": "string"},
                "scene_description": {"type": "string"},
                "is_reconstructed": {"type": "boolean"},
            },
            "required": ["mode"],
        },
        lambda args: (
            [i.to_dict() for i in require_director(runtime).archive.search(query=str(args.get("query") or ""))]
            if args["mode"] == "search"
            else require_director(runtime).archive.add(
                kind=str(args.get("kind") or "camera"),
                source_path=str(args.get("source_path") or ""),
                scene_description=str(args.get("scene_description") or ""),
                is_reconstructed=bool(args.get("is_reconstructed", False)),
            ).to_dict()
        ),
        read_only=False,
        source="jaeger-youtube",
    )
