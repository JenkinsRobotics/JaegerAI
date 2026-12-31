"""Media, Audio Output, Browser & YouTube domain tool pack."""

from __future__ import annotations

from typing import Any

from . import ToolRegFn


def register_media_browser_tools(runtime: Any, reg: ToolRegFn) -> None:
    reg(
        "audio_output",
        "List macOS Core Audio output devices or switch the macOS system default audio output device (for Safari, YouTube, "
        "and media playback — e.g. 'LG UltraFine Display Audio' or 'Mac Studio Speakers'). Jaeger's own spoken voice "
        "stays routed to Mac internal speakers automatically. Use this instead of guessing shell commands.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "set_output"], "default": "list"},
                "device": {"type": "string", "description": "Device name substring (e.g. 'LG UltraFine', 'monitor', 'Mac Studio Speakers') or numeric device ID"},
            },
        },
        lambda args: runtime._audio_output_tool(args),
        read_only=False,
        source="jaeger-droid",
    )
    reg(
        "watch_along_recall",
        "Search Jaeger's timestamped watch-along memory (media playback dialogue + observed scenes across the full session) "
        "to recall early clues, names, objects, or dialogue from earlier in a show, movie, or video.",
        {
            "type": "object",
            "properties": {
                "question": {"type": "string"},
                "top_k": {"type": "integer", "default": 8},
            },
            "required": ["question"],
        },
        lambda args: runtime._watch_along_recall(
            str(args.get("question") or ""),
            top_k=int(args.get("top_k") or 8),
        ),
        read_only=True,
        source="jaeger-droid",
    )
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
            [e.to_dict() for e in runtime.youtube.list_episodes()]
            if args["mode"] == "list"
            else runtime.youtube.create_episode(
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
            [i.to_dict() for i in runtime.media_archive.search(query=str(args.get("query") or ""))]
            if args["mode"] == "search"
            else runtime.media_archive.add(
                kind=str(args.get("kind") or "camera"),
                source_path=str(args.get("source_path") or ""),
                scene_description=str(args.get("scene_description") or ""),
                is_reconstructed=bool(args.get("is_reconstructed", False)),
            ).to_dict()
        ),
        read_only=False,
        source="jaeger-youtube",
    )
    reg(
        "supervised_browser",
        "Browse an owner-granted URL ('open','observe','scroll','screenshot'; 'click','type' need interactive grant).",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["open", "observe", "scroll", "screenshot", "click", "type"]},
                "direction": {"type": "string", "enum": ["up", "down"]},
                "selector": {"type": "string"},
                "element": {"type": "integer"},
                "text": {"type": "string"},
            },
            "required": ["action"],
        },
        lambda args: runtime._supervised_browser_tool(
            str(args["action"]),
            str(args.get("direction") or "down"),
            selector=str(args.get("selector") or ""),
            element=int(args["element"]) if args.get("element") is not None else None,
            text=str(args.get("text") or ""),
        ),
        read_only=False,
        source="jaeger-gateway",
    )
    reg(
        "browser_gotchas",
        "Read or record reusable per-domain browser site gotchas (cookie banners, rate limits, CAPTCHA gates).",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "record", "judge"]},
                "domain": {"type": "string"},
                "lessons": {"type": "array", "items": {"type": "string"}},
                "task": {"type": "string"},
                "trace_text": {"type": "string"},
            },
            "required": ["action", "domain"],
        },
        lambda args: runtime._browser_gotchas_tool(args),
        read_only=False,
        source="jaeger-tools",
    )
    reg(
        "open_in_browser",
        "Open a web URL, YouTube video/soundtrack, docs page, or localhost preview either in Jaeger AI's right-sidebar browser (target='sidebar', default, awaiting owner confirmation) or directly in macOS system Safari (target='safari'). ALWAYS use this tool instead of `shell` (`open`/`osascript`), because `shell` runs inside macOS Seatbelt which blocks GUI app launches.",
        {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "HTTP or HTTPS URL to open (e.g. https://www.youtube.com/watch?v=...).",
                },
                "target": {
                    "type": "string",
                    "enum": ["sidebar", "safari", "system"],
                    "description": "'sidebar' (default) requests a supervised browser view beside chat and requires owner consent; 'safari' opens directly in macOS Safari; 'system' opens in the Mac's default browser.",
                },
                "title": {
                    "type": "string",
                    "description": "Optional short label for the page or video.",
                },
                "autoplay": {
                    "type": "boolean",
                    "description": "Autoplay embedded video/audio when opened in sidebar (default true).",
                },
            },
            "required": ["url"],
        },
        lambda args: runtime._open_in_browser_tool(args),
        read_only=True,
        source="jaeger-nexus",
    )
    reg(
        "send_chat_media",
        "Deliver a local video (.mp4, .mov, .webm, .m4v), image (.png, .jpg, .jpeg, .webp, .gif), or audio file (.mp3, .wav, .m4a, .ogg) inline into the active chat so the owner can view, play, and download it directly on Mac and iPhone. Use this after rendering/generating a video or picture (e.g. from Aether-Video / ComfyUI fetched to this Mac) or when sharing a local media file.",
        {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Local file path to the video, image, or audio file on this Mac (supports ~/... or absolute/workspace paths).",
                },
                "caption": {
                    "type": "string",
                    "description": "Optional short caption shown beneath the video or image in chat.",
                },
                "title": {
                    "type": "string",
                    "description": "Optional display title (defaults to filename).",
                },
            },
            "required": ["path"],
        },
        lambda args: runtime._send_chat_media_tool(args),
        read_only=False,
        source="jaeger-nexus",
    )
