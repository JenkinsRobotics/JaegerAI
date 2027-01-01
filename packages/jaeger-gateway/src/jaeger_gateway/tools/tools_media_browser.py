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
