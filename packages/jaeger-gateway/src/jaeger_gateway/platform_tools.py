"""Modular Gateway platform tool registration (extracted from runtime.py)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Mapping

from jaeger_authority import evaluate_cloud_egress
from jaeger_cognition import AVATAR_EMOTIONS, AVATAR_GESTURES, AVATAR_MOVES
from jaeger_contracts import ToolResult
from jaeger_skills import WorkspaceSkillStore
from jaeger_tools import (
    ToolSpec,
    discover_remote_routes,
    discover_tailscale_peers,
    register_tailscale_peer,
)
from jaeger_youtube import search_videos_hybrid
from jaeger_youtube.av_analysis import analyze_video


def register_platform_tools(self) -> None:
    """Expose Droid Mode, VR Avatar, Minecraft, JP01, YouTube Studio, Skills, Subagents, Search & Goals to AgentLoop."""
    import json as _json

    def _workspace_skills() -> WorkspaceSkillStore:
        return WorkspaceSkillStore(self.workspace)

    def _ok(tool_name: str, obj: Any) -> ToolResult:
        return ToolResult(tool_name=tool_name, ok=True, output=_json.dumps(obj, ensure_ascii=False, indent=2))

    def _reg(
        name: str,
        description: str,
        schema: dict[str, Any],
        fn: Any,
        *,
        read_only: bool = False,
        source: str = "platform",
    ) -> None:
        if self.portable_core and name.startswith(("pty_", "droid_", "jp01_", "nexus_", "apple_")):
            return

        def _wrapped(args: Mapping[str, Any]) -> ToolResult:
            try:
                return _ok(name, fn(args))
            except Exception as exc:  # noqa: BLE001
                return ToolResult(tool_name=name, ok=False, error=str(exc))

        self.tools.register(
            ToolSpec(
                name=name,
                description=description,
                schema=schema,
                handler=_wrapped,
                read_only=read_only,
                tier="read_only" if read_only else "write_local",
                source=source,
            )
        )

    _reg(
        "droid_devices",
        "Inspect connected host Droid Mode peripherals (gimbal camera like Insta360 Link 2, microphones, speakers).",
        {"type": "object", "properties": {"refresh": {"type": "boolean", "default": True}}},
        lambda args: self.droid.refresh_devices() if args.get("refresh", True) else self.droid.observe()["devices"],
        read_only=True,
        source="jaeger-droid",
    )
    _reg(
        "droid_look",
        "Describe visible objects in the latest Droid live-camera frame using local vision. "
        "Use when the owner asks what is visible or what an object in view is.",
        {"type": "object", "properties": {"question": {"type": "string"}}},
        lambda args: self._look_at_droid(str(args.get("question") or "")),
        read_only=True,
        source="jaeger-droid",
    )
    _reg(
        "droid_act",
        "Turn Droid/Voice Mode on (wake/camera_on) or put Jaeger COMPLETELY to sleep (sleep/park/camera_off), or move/control "
        "the connected host gimbal camera (actions: wake, sleep, park, look_at, look_around, center, track_person, "
        "camera_off, camera_on). Calling action='sleep' puts the entire Droid/Voice system into zero-resource standby: "
        "stops full-duplex voice mic, stops live vision & watch-along audio, turns Headlights lamp OFF, parks the camera "
        "downward, unloads resident models, and returns the Stream Deck to the single WAKE trigger. ALWAYS call "
        "droid_act(action='sleep') whenever the owner asks you to go to sleep, turn yourself off, stand down, or shut down for the night.",
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "wake",
                        "sleep",
                        "park",
                        "look_at",
                        "look_around",
                        "center",
                        "gesture",
                        "track_person",
                        "camera_off",
                        "camera_on",
                    ],
                },
                "name": {
                    "type": "string",
                    "description": "Named 2-axis gimbal gesture when action='gesture' (idle, listen, nod, curious_up, look_over, center, park).",
                },
                "direction": {"type": "string", "description": "Optional direction ('left' or 'right') for look_over gesture."},
                "pan_deg": {"type": "number"},
                "tilt_deg": {"type": "number"},
                "pan_delta": {"type": "number"},
                "tilt_delta": {"type": "number"},
                "zoom": {"type": "number"},
                "enabled": {"type": "boolean"},
                "span_deg": {"type": "number"},
                "dwell_s": {"type": "number"},
            },
            "required": ["action"],
        },
        lambda args: self._droid_act(str(args["action"]), args),
        read_only=False,
        source="jaeger-droid",
    )
    _reg(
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
        lambda args: self._audio_output_tool(args),
        read_only=False,
        source="jaeger-droid",
    )
    _reg(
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
        lambda args: self._watch_along_recall(
            str(args.get("question") or ""),
            top_k=int(args.get("top_k") or 8),
        ),
        read_only=True,
        source="jaeger-droid",
    )
    _reg(
        "identify_room_people",
        "Scan the live Droid camera frame right now to count how many people are in the room, identify any known people "
        "by face from local memory, and report unrecognized faces with their positions (left/center/right).",
        {
            "type": "object",
            "properties": {
                "center_on_primary": {"type": "boolean", "default": False},
            },
        },
        lambda args: self._identify_room_people(center_on_primary=bool(args.get("center_on_primary", False))),
        read_only=True,
        source="jaeger-droid",
    )
    _reg(
        "remember_person",
        "Register or update a person in Jaeger's local face + memory registry when they introduce themselves or are "
        "introduced in the room (works for single or multiple people). Saves their live face embedding so Jaeger recognizes "
        "them automatically in future sessions, and remembers their name, relationship role, and notes.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "The person's name"},
                "role": {
                    "type": "string",
                    "enum": ["owner", "family", "friend", "colleague", "guest"],
                    "default": "friend",
                },
                "notes": {"type": "string", "description": "Helpful context to remember about them"},
                "position": {
                    "type": "string",
                    "enum": ["auto", "left", "center", "right"],
                    "default": "auto",
                    "description": "Which person in the frame when multiple people are present (auto picks the unrecognized face)",
                },
                "face_slot": {"type": "integer", "description": "Optional 1-based slot from identify_room_people"},
            },
            "required": ["name"],
        },
        lambda args: self._remember_person(
            name=str(args.get("name") or ""),
            role=str(args.get("role") or "friend"),
            notes=str(args.get("notes") or ""),
            position=str(args.get("position") or "auto"),
            face_slot=int(args["face_slot"]) if args.get("face_slot") is not None else None,
        ),
        read_only=False,
        source="jaeger-droid",
    )
    _reg(
        "save_operator_calibration",
        "Save or update the assistant's persistent identity (ai_name, unit_id, owner_name, voice, personality, "
        "communication style, candor, proactivity, and autonomy). ALWAYS call this whenever the owner sets or renames "
        "the assistant's name or model/unit designation so the UI header, sidebar, and future turns stay in sync.",
        {
            "type": "object",
            "properties": {
                "owner_name": {"type": "string"},
                "ai_name": {"type": "string", "description": "Assistant display name or nickname"},
                "unit_id": {"type": "string", "description": "Optional model, hardware, or unit designation"},
                "voice_engine": {"type": "string", "enum": ["chatterbox_turbo", "qwen3_tts", "dia", "kokoro"]},
                "voice_id": {"type": "string"},
                "voice_preference": {"type": "string"},
                "architecture_mode": {
                    "type": "string",
                    "description": "e.g. co-builder, proactive_partner, quiet_specialist, challenger",
                },
                "social_style": {
                    "type": "string",
                    "description": "e.g. warm_casual, playful_banter, calm_focused, crisp_direct",
                },
                "candor": {
                    "type": "string",
                    "description": "e.g. brutally_honest, balanced_direct, encouraging",
                },
                "autonomy_posture": {
                    "type": "string",
                    "description": "e.g. ask_first, draft_and_prep, high_trust_copilot",
                },
                "bond_notes": {"type": "string"},
                "personality": {"type": "string"},
            },
        },
        lambda args: self._save_operator_calibration(args),
        read_only=False,
        source="jaeger-cognition",
    )
    _reg(
        "mcp_manage",
        "Inspect, register, update, reload, remove, OAuth 2.1-authenticate, or query MCP Resources/Prompts safely through the Gateway's managed MCP store "
        "(never edit ~/.jaeger/mcp_servers.json directly, never hand-roll /tmp OAuth scripts, and never store OAuth tokens in memory_remember). "
        "Use action='oauth_start' to initiate native browser PKCE OAuth (discovers .well-known metadata, registers client, opens browser, captures loopback callback, saves token securely, and hot-reloads MCP), "
        "action='oauth_status' to check pending flow or token expiry, action='oauth_refresh' to renew an expired token, "
        "action='list_resources'/'read_resource' to inspect MCP resources, and action='list_prompts'/'get_prompt' to resolve MCP prompts.",
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "status", "presets", "upsert", "reload", "delete",
                        "oauth_start", "oauth_status", "oauth_refresh",
                        "list_resources", "read_resource", "list_prompts", "get_prompt",
                    ],
                    "default": "status",
                },
                "name": {"type": "string", "description": "Server name (required for upsert/delete/oauth_start/oauth_refresh/resources/prompts unless preset is set)"},
                "preset": {"type": "string", "description": "Optional built-in preset id"},
                "transport": {"type": "string", "enum": ["stdio", "streamable_http", "sse"]},
                "url": {"type": "string", "description": "Remote MCP server URL (e.g. https://api.monarch.com/mcp)"},
                "uri": {"type": "string", "description": "MCP resource URI for action='read_resource'"},
                "prompt_name": {"type": "string", "description": "MCP prompt name for action='get_prompt'"},
                "arguments": {"type": "object", "description": "Optional arguments for action='get_prompt'"},
                "scope": {"type": "string", "description": "Optional OAuth scope string for oauth_start (e.g. 'mcp:read mcp:write')"},
                "flow_id": {"type": "string", "description": "Optional flow_id returned by oauth_start for oauth_status"},
                "open_browser": {"type": "boolean", "default": True, "description": "Open system browser automatically on oauth_start"},
                "command": {"type": "string"},
                "args": {"type": "array", "items": {"type": "string"}},
                "headers": {"type": "object"},
                "bearer_token": {"type": "string"},
                "connect": {"type": "boolean", "default": True},
            },
        },
        lambda args: self._mcp_manage_tool(args),
        read_only=False,
        source="jaeger-mcp",
    )
    _reg(
        "inspect_image",
        "Visually inspect a saved PNG/JPEG/WebP image file (e.g. an Aether-CAD viewport render saved by MCP) using Jaeger's local vision model.",
        {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "prompt": {"type": "string", "default": "Describe what you see accurately, including geometry, labels, and any visual defects."},
            },
            "required": ["path"],
        },
        lambda args: self._inspect_saved_image(
            path=str(args["path"]),
            prompt=str(args.get("prompt") or "Describe what you see accurately."),
        ),
        read_only=True,
        source="jaeger-vision",
    )
    _reg(
        "droid_capture",
        "Capture a single live frame from the connected host camera into the bounded RollingFrameBuffer and WorldModel.",
        {
            "type": "object",
            "properties": {
                "device_index": {"type": "string", "default": "0"},
                "summary": {"type": "string", "default": ""},
            },
        },
        lambda args: self.droid.capture_frame(
            device_index=str(args.get("device_index") or "0"),
            summary=str(args.get("summary") or ""),
        ),
        read_only=True,
        source="jaeger-droid",
    )
    _reg(
        "live_vision_start",
        "Start the real-time live camera reasoning loop: continuously captures host camera frames, "
        "detects scene changes, labels each change with the local vision model, and streams "
        "vision.observation events over the global SSE event bus in real time. Idempotent.",
        {
            "type": "object",
            "properties": {
                "device_index": {"type": "string", "default": "0"},
                "poll_interval_s": {"type": "number", "default": 1.0},
                "min_scene_gap_s": {"type": "number", "default": 2.0},
            },
        },
        lambda args: self._live_vision_start(
            device_index=str(args.get("device_index") or "0"),
            poll_interval_s=float(args.get("poll_interval_s") or 1.0),
            min_scene_gap_s=float(args.get("min_scene_gap_s") or 2.0),
        ),
        read_only=False,
        source="jaeger-vision",
    )
    _reg(
        "live_vision_stop",
        "Stop the real-time live camera reasoning loop and report final stats.",
        {"type": "object", "properties": {"reason": {"type": "string", "default": "owner_request"}}},
        lambda args: self._live_vision_stop(reason=str(args.get("reason") or "owner_request")),
        read_only=False,
        source="jaeger-vision",
    )
    _reg(
        "live_vision_status",
        "Report live camera reasoning loop status: running state, frames seen, labels emitted, "
        "errors, last label, and buffer stats.",
        {"type": "object", "properties": {}},
        lambda args: self.live_vision.status(),
        read_only=True,
        source="jaeger-vision",
    )
    _reg(
        "avatar_express",
        "Update Jaeger's live on-screen 2D/3D VR Avatar emotion and state.",
        {
            "type": "object",
            "properties": {
                "emotion": {"type": "string", "enum": ["neutral", "calm", "happy", "warm", "focused", "curious", "concerned", "surprised"]},
                "state": {"type": "string", "enum": ["idle", "listening", "thinking", "speaking"]},
                "intensity": {"type": "number"},
            },
        },
        lambda args: self._express_avatar(
            emotion=args.get("emotion"),
            state=args.get("state"),
            intensity=args.get("intensity"),
        ),
        read_only=False,
        source="jaeger-avatar",
    )
    _reg(
        "minecraft_status",
        "Observe Jaeger's headless Mineflayer Minecraft body state, coordinates, active goal, and learned Voyager skills.",
        {"type": "object", "properties": {}},
        lambda _args: {
            "embodiment": self.minecraft.observe(),
            "learned_skills": [s.to_dict() for s in self.minecraft_skills.list_skills()[:10]],
        },
        read_only=True,
        source="jaeger-embodiment-minecraft",
    )
    _reg(
        "minecraft_act",
        "Control Jaeger's headless Minecraft embodiment including Mindcraft & ARES co-op actions "
        "(connect, disconnect, set_goal, move_to, gather, chat, read_chat, nearby_players, "
        "follow_player, go_to_player, give_to_player, eat, go_to_bed, guard_area, build_blueprint, "
        "save_location, list_locations, goto_location, join_guide, lan_broadcast, set_mode, stop_actions, step, checkpoint, pause).",
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [
                        "connect", "disconnect", "set_goal", "move_to", "gather", "chat",
                        "read_chat", "nearby_players", "follow_player", "go_to_player",
                        "give_to_player", "eat", "go_to_bed", "guard_area", "build_blueprint",
                        "save_location", "list_locations", "goto_location", "join_guide",
                        "lan_broadcast", "set_mode", "stop_actions", "step", "checkpoint", "pause",
                    ],
                },
                "goal": {"type": "string"},
                "host": {"type": "string"},
                "port": {"type": "integer"},
                "bedrock_port": {"type": "integer"},
                "username": {"type": "string"},
                "player": {"type": "string"},
                "name": {"type": "string"},
                "notes": {"type": "string"},
                "blueprint": {"type": "string", "enum": ["shelter", "monument", "farm", "town_hall"]},
                "radius": {"type": "integer"},
                "distance": {"type": "integer"},
                "mode": {"type": "string", "enum": ["self_preservation", "auto_eat", "self_defense", "unstuck", "follow_player", "guard_area"]},
                "enabled": {"type": "boolean"},
                "message": {"type": "string"},
                "code": {"type": "string"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "z": {"type": "integer"},
                "item": {"type": "string"},
                "count": {"type": "integer"},
                "since_id": {"type": "integer"},
                "reason": {"type": "string"},
            },
            "required": ["action"],
        },
        lambda args: (
            self.minecraft.checkpoint(reason=str(args.get("reason") or "agent"))
            if args["action"] == "checkpoint"
            else (
                self.minecraft.pause(reason=str(args.get("reason") or "agent"))
                if args["action"] == "pause"
                else self.minecraft.act(str(args["action"]), args)
            )
        ),
        read_only=False,
        source="jaeger-embodiment-minecraft",
    )
    _reg(
        "wiki_knowledge",
        "Browse, search, read, or write pages in Jaeger's private-safe local Markdown Knowledge Wiki (entities, concepts, comparisons, queries, notes).",
        {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["browse", "search", "read", "write"]},
                "section": {"type": "string", "enum": ["entities", "concepts", "comparisons", "queries", "notes"]},
                "path": {"type": "string"},
                "name": {"type": "string"},
                "content": {"type": "string"},
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 10},
            },
            "required": ["mode"],
        },
        lambda args: (
            {"pages": self.wiki.browse(section=args.get("section"))}
            if args["mode"] == "browse"
            else (
                {"results": self.wiki.search(str(args.get("query") or ""), limit=int(args.get("limit") or 10))}
                if args["mode"] == "search"
                else (
                    self.wiki.read_page(str(args.get("path") or ""))
                    if args["mode"] == "read"
                    else self.wiki.write_page(
                        section=str(args.get("section") or "notes"),
                        name=str(args.get("name") or "note"),
                        content=str(args.get("content") or ""),
                    )
                )
            )
        ),
        read_only=False,
        source="jaeger-memory",
    )
    _reg(
        "privacy_classify",
        "Deterministically classify content sensitivity (public/personal/private/sensitive/secret) and whether cloud egress is allowed.",
        {
            "type": "object",
            "properties": {
                "content": {"type": "string"},
                "local_only_mode": {"type": "boolean", "default": False},
            },
            "required": ["content"],
        },
        lambda args: evaluate_cloud_egress(
            str(args["content"]),
            local_only_mode=bool(args.get("local_only_mode", False)),
        ).to_dict(),
        read_only=True,
        source="jaeger-authority",
    )
    _reg(
        "jp01_act",
        "Command the physical JP01 droid hardware embodiment (head_move or face_expression; fail-closed under E-Stop).",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["head_move", "face_expression"]},
                "pan_deg": {"type": "integer"},
                "tilt_deg": {"type": "integer"},
                "speed": {"type": "integer"},
                "mood": {"type": "string"},
            },
            "required": ["action"],
        },
        lambda args: self.jp01.act(str(args["action"]), args),
        read_only=False,
        source="jaeger-hardware",
    )
    _reg(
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
        self._latest_playlist_video,
        read_only=True,
        source="jaeger-youtube",
    )
    _reg(
        "youtube_watch_video",
        "Watch moving video and synchronized audio from ANY YouTube URL or 11-char video ID using the local "
        "joint audiovisual Gemma 4 E4B model (4 FPS + raw waveform in one turn), measure scene-cut pacing, "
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
        lambda args: self._watch_video(
            args["video_id"],
            args.get("start_seconds", 0),
            args.get("seconds", 12),
            playlist=str(args.get("playlist") or ""),
        ),
        read_only=True,
        source="jaeger-youtube",
    )
    _reg(
        "youtube_research",
        "End-to-end YouTube multimodal research & Style-DNA production tool (supports BOTH built-in YouTube "
        "Data API v3 AND 3rd-party yt-dlp/ffmpeg/Gemma 4 E4B). Actions: "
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
                "watch_count": {"type": "integer", "minimum": 0, "maximum": 3, "description": "Videos to watch with Gemma 4 E4B during ingest_playlist"},
                "start_seconds": {"type": "number", "minimum": 0},
                "seconds": {"type": "number", "exclusiveMinimum": 0, "maximum": 12},
            },
            "required": ["action"],
        },
        self._youtube_research_tool,
        read_only=False,
        source="jaeger-youtube",
    )
    _reg(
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
        lambda args: analyze_video(
            self.workspace, video_id=args.get("video_id", ""), local_file=args.get("local_file", ""),
            visual_analysis=self._inspect_video_frames,
        ),
        read_only=True,
        source="jaeger-youtube",
    )
    _reg(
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
        lambda args: search_videos_hybrid(self.state_dir, args["query"], limit=int(args.get("limit", 6))),
        read_only=True,
        source="jaeger-youtube",
    )
    _reg(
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
        lambda args: self._youtube_browse(
            str(args["action"]),
            url=str(args.get("url") or ""),
            direction=str(args.get("direction") or "down"),
            approval=str(args.get("approval") or "") or None,
        ),
        read_only=False,
        source="jaeger-youtube",
    )
    _reg(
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
            [e.to_dict() for e in self.youtube.list_episodes()]
            if args["mode"] == "list"
            else self.youtube.create_episode(
                title=str(args.get("title") or "Untitled Episode"),
                topic=str(args.get("topic") or ""),
                target_duration_s=int(args.get("target_duration_s") or 480),
            ).to_dict()
        ),
        read_only=False,
        source="jaeger-youtube",
    )
    _reg(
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
            [i.to_dict() for i in self.media_archive.search(query=str(args.get("query") or ""))]
            if args["mode"] == "search"
            else self.media_archive.add(
                kind=str(args.get("kind") or "camera"),
                source_path=str(args.get("source_path") or ""),
                scene_description=str(args.get("scene_description") or ""),
                is_reconstructed=bool(args.get("is_reconstructed", False)),
            ).to_dict()
        ),
        read_only=False,
        source="jaeger-youtube",
    )
    _reg(
        "business_team",
        "Inspect the 8-role autonomous business team roster, daily spend budget, and active projects.",
        {"type": "object", "properties": {}},
        lambda _args: {
            "team": self.business.list_team(),
            "budgets": self.business.budget_summary(),
            "projects": [p.to_dict() for p in self.business.list_projects()],
        },
        read_only=True,
        source="jaeger-business",
    )
    def _persistent_goals_tool(args: Mapping[str, Any]) -> Any:
        if args["mode"] == "list":
            return [g.to_dict() for g in self.learning.list_goals(domain=args.get("domain"), status=args.get("status"))]
        goal_rec = self.learning.upsert_goal(
            goal_id=args.get("goal_id"),
            domain=str(args.get("domain") or "general"),
            title=str(args.get("title") or "New Goal"),
            status=str(args.get("status") or "active"),
            priority=int(args.get("priority") or 2),
            notes=str(args.get("notes") or ""),
        )
        cascade = self._on_goal_status_changed(goal_rec.goal_id, goal_rec.status)
        out = goal_rec.to_dict()
        if cascade["cancelled_check_backs"] or cascade["cancelled_assignments"]:
            out["cascade_cancelled"] = cascade
        return out

    _reg(
        "persistent_goals",
        "List or upsert durable multi-day goals across general, engineering, personal, youtube, business, or minecraft domains. Use this whenever the owner starts an ongoing multi-step project or asks you to work autonomously.",
        {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["list", "upsert"]},
                "goal_id": {"type": "string"},
                "domain": {"type": "string"},
                "title": {"type": "string"},
                "status": {"type": "string", "enum": ["active", "paused", "completed"]},
                "priority": {"type": "integer"},
                "notes": {"type": "string"},
            },
            "required": ["mode"],
        },
        _persistent_goals_tool,
        read_only=False,
        source="jaeger-memory",
    )
    _reg(
        "save_workspace_skill",
        "Save a new SKILL.md under <workspace>/skills/<name>/ (validated & scanned; never overwrites).",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "markdown": {"type": "string"},
            },
            "required": ["name", "markdown"],
        },
        lambda args: {
            "saved": str(
                _workspace_skills().save(
                    name=str(args["name"]),
                    markdown=str(args["markdown"]),
                )
            )
        },
        read_only=False,
        source="jaeger-skills",
    )
    _reg(
        "update_workspace_skill",
        "Evolve an existing workspace SKILL.md (re-validated & scanned atomically).",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "markdown": {"type": "string"},
            },
            "required": ["name", "markdown"],
        },
        lambda args: {
            "updated": str(
                _workspace_skills().update(
                    name=str(args["name"]),
                    markdown=str(args["markdown"]),
                )
            )
        },
        read_only=False,
        source="jaeger-skills",
    )
    _reg(
        "search_workspace_skills",
        "Search the unified skill index (both workspace SKILL.md and verified Minecraft Voyager skills) by keyword. Read-only.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 5, "minimum": 1, "maximum": 50},
            },
            "required": ["query"],
        },
        lambda args: self._search_unified_skills(
            query=str(args["query"]),
            limit=int(args.get("limit") or 5),
        ),
        read_only=True,
        source="jaeger-skills",
    )
    _reg(
        "load_workspace_skill",
        "Load verified SKILL.md procedure text by name (checks state skills and workspace skills). Read-only.",
        {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
        lambda args: {
            "name": str(args["name"]),
            "procedure_data": self._load_unified_skill(name=str(args["name"])),
        },
        read_only=True,
        source="jaeger-skills",
    )
    _reg(
        "delegate_task",
        "Spawn a live background worker subagent (wait=false runs asynchronously in parallel; steer live via message_subagent; inspect/receive messages via delegate_status).",
        {
            "type": "object",
            "properties": {
                "task": {"type": "string"},
                "role": {"type": "string", "default": "worker"},
                "read_only": {"type": "boolean", "default": False},
                "wait": {"type": "boolean", "default": False},
                "timeout_s": {"type": "number", "default": 90.0},
                "max_steps": {"type": "integer", "default": 28},
                "goal_id": {"type": "string", "default": ""},
                "isolate_worktree": {
                    "type": "boolean",
                    "default": False,
                    "description": "Run this subagent inside an isolated git worktree branch and attach its unified diff upon completion.",
                },
            },
            "required": ["task"],
        },
        lambda args: self._delegate_task(
            task=str(args["task"]),
            role=str(args.get("role") or "worker"),
            read_only=bool(args.get("read_only", False)),
            wait=bool(args.get("wait", False)),
            timeout_s=float(args.get("timeout_s") or 90.0),
            max_steps=int(args.get("max_steps") or 28),
            goal_id=str(args.get("goal_id") or ""),
            isolate_worktree=bool(args.get("isolate_worktree", False)),
        ),
        read_only=False,
        source="jaeger-orchestration",
    )
    _reg(
        "delegate_status",
        "Inspect live/completed subagent workers (including autonomous workers) and receive their unread inbox reports.",
        {
            "type": "object",
            "properties": {
                "agent_id": {"type": "string"},
                "wait": {"type": "boolean", "default": False},
                "timeout_s": {"type": "number", "default": 30.0},
                "drain_inbox": {"type": "boolean", "default": True},
            },
        },
        lambda args: self._delegate_status(
            agent_id=str(args["agent_id"]) if args.get("agent_id") else None,
            wait=bool(args.get("wait", False)),
            timeout_s=float(args.get("timeout_s") or 30.0),
            drain_inbox=bool(args.get("drain_inbox", True)),
        ),
        read_only=True,
        source="jaeger-orchestration",
    )
    _reg(
        "message_subagent",
        "Send a live mid-run steering instruction or abort command to an active background subagent worker.",
        {
            "type": "object",
            "properties": {
                "agent_id": {"type": "string", "description": "Target subagent ID from delegate_task or delegate_status."},
                "message": {"type": "string", "description": "Instruction, course correction, or new priority for the worker."},
                "kind": {"type": "string", "enum": ["steer", "instruction", "abort"], "default": "steer"},
            },
            "required": ["agent_id", "message"],
        },
        lambda args: self._message_subagent(
            agent_id=str(args["agent_id"]),
            message=str(args["message"]),
            kind=str(args.get("kind") or "steer"),
        ),
        read_only=False,
        source="jaeger-orchestration",
    )
    _reg(
        "dispatch_autonomous_work",
        "Immediately hand off a goal, Work Board card, or task to a live background specialist worker with persistent Goal Dossier (zero cooldown wait).",
        {
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "Concrete task description if creating/launching directly."},
                "goal_id": {"type": "string", "description": "Existing persistent goal_id to prioritize and run now."},
                "card_id": {"type": "string", "description": "Existing Work Board card_id to move in_progress and run now."},
                "priority": {"type": "integer", "default": 1},
                "role": {"type": "string", "default": "autonomous_worker"},
            },
        },
        lambda args: self._dispatch_autonomous_work(
            task=str(args.get("task") or ""),
            goal_id=str(args.get("goal_id") or ""),
            card_id=str(args.get("card_id") or ""),
            priority=int(args.get("priority") or 1),
            role=str(args.get("role") or "autonomous_worker"),
        ),
        read_only=False,
        source="jaeger-orchestration",
    )
    _reg(
        "coordinate_bots",
        "Chief-of-Staff coordination tool: assign concrete work to one or more named specialists (coder, ops, researcher, creator, or custom) non-blocking, steer an active specialist live mid-turn, or answer a parked question. Returns immediately; results arrive automatically when finished.",
        {
            "type": "object",
            "properties": {
                "bot_ids": {"type": "array", "items": {"type": "string"}, "description": "Specialist bot_id(s) such as ['ops'], ['coder', 'researcher']."},
                "message": {"type": "string", "description": "Self-contained brief, live steering instruction, or answer."},
                "reason": {"type": "string", "description": "Short 3-8 word task title."},
                "reply": {"type": "string", "enum": ["resume", "poll", "none"], "default": "resume"},
                "consult": {"type": "boolean", "default": False, "description": "If true, read-only consultation (advise without editing)."},
                "answer_assignment_id": {"type": "string", "description": "Optional assignment_id to answer a parked needs_input question."},
                "rework": {"type": "boolean", "default": False},
            },
            "required": ["message"],
        },
        lambda args: self._coordinate_bots(
            bot_ids=args.get("bot_ids") or [],
            message=str(args["message"]),
            reason=str(args.get("reason") or ""),
            reply=str(args.get("reply") or "resume"),
            consult=bool(args.get("consult", False)),
            answer_assignment_id=str(args.get("answer_assignment_id") or ""),
            rework=bool(args.get("rework", False)),
        ),
        read_only=False,
        source="jaeger-orchestration",
    )
    _reg(
        "assignment_status",
        "Read-only status of active and recent specialist assignments (never blocks).",
        {
            "type": "object",
            "properties": {
                "assignment_id": {"type": "string", "description": "Optional specific assignment_id to inspect with full event trail."},
            },
        },
        lambda args: self._assignment_status(assignment_id=str(args.get("assignment_id") or "")),
        read_only=True,
        source="jaeger-orchestration",
    )
    _reg(
        "propose_work_plan",
        "Save a source-linked proposal in Assignments & autonomy for owner review; never queues or runs work. "
        "Every step must have a brief and artifact. Optional checks compare JSON fields to known acceptance values.",
        {"type": "object", "properties": {
            "kind": {"type": "string", "enum": ["requested", "inferred"]},
            "title": {"type": "string"}, "reason": {"type": "string"},
            "items": {"type": "array", "minItems": 1, "maxItems": 15, "items": {
                "type": "object", "properties": {
                    "key": {"type": "string"}, "title": {"type": "string"}, "brief": {"type": "string"},
                    "needs": {"type": "array", "items": {"type": "string"}},
                    "for_bot": {"type": "string"}, "priority": {"type": "integer"},
                    "completion": {"type": "object", "properties": {
                        "artifacts": {"type": "array", "items": {"type": "string"}},
                        "checks": {"type": "array", "items": {"type": "object", "properties": {
                            "path": {"type": "string"}, "pointer": {"type": "string"}, "equals": {},
                        }, "required": ["path", "pointer", "equals"]}},
                    }, "required": ["artifacts"]},
                }, "required": ["key", "title", "brief", "completion"],
            }},
        }, "required": ["kind", "title", "reason", "items"]},
        self._propose_work_plan,
        read_only=False,
        source="jaeger-orchestration",
    )
    _reg(
        "task_board_add",
        "Split a multi-step goal into 1..15 concrete Task Board items with optional `needs` DAG dependencies and `for_bot` specialist routing. Immediately wakes the event-driven dispatcher.",
        {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "key": {"type": "string", "description": "Optional short key so later items in this batch can list it in `needs`."},
                            "title": {"type": "string"},
                            "brief": {"type": "string"},
                            "needs": {"type": "array", "items": {"type": "string"}},
                            "for_bot": {"type": "string", "description": "Optional specialist bot_id (coder, ops, researcher, creator)."},
                            "priority": {"type": "integer", "minimum": 1, "maximum": 3, "default": 2},
                            "goal_id": {"type": "string"},
                            "completion": {
                                "type": "object",
                                "properties": {
                                    "artifacts": {"type": "array", "items": {"type": "string"}},
                                    "checks": {"type": "array", "items": {"type": "object", "properties": {
                                        "path": {"type": "string"}, "pointer": {"type": "string"}, "equals": {},
                                    }, "required": ["path", "pointer", "equals"]}},
                                },
                                "required": ["artifacts"],
                            },
                        },
                        "required": ["title"],
                    },
                }
            },
            "required": ["items"],
        },
        lambda args: self._task_board_add(items=list(args.get("items") or [])),
        read_only=False,
        source="jaeger-orchestration",
    )
    _reg(
        "task_board_list",
        "List open and recent DAG Task Board items with plain-English status (Up next, Working, Check back, Needs you, Done, Stopped).",
        {
            "type": "object",
            "properties": {
                "state": {"type": "string", "description": "Optional filter: waiting, ready, working, needs_person, done, failed, cancelled."},
            },
        },
        lambda args: self._task_board_list(state=str(args.get("state") or "")),
        read_only=True,
        source="jaeger-orchestration",
    )
    _reg(
        "task_board_update",
        "Update an active Task Board item: `done` (request result verification at turn end), `later` (check back in N minutes while freeing the worker), `ask` (park on owner question), `failed`, `release`, or `cancel`.",
        {
            "type": "object",
            "properties": {
                "item_id": {"type": "string"},
                "move": {"type": "string", "enum": ["done", "failed", "ask", "later", "release", "cancel", "reopen"]},
                "text": {"type": "string", "description": "Verified result, question for owner, check-back note, or failure reason."},
                "minutes": {"type": "number", "description": "For move='later': minutes until automatic wake (0.5 to 1440)."},
            },
            "required": ["item_id", "move"],
        },
        lambda args: self._task_board_update(
            item_id=str(args["item_id"]),
            move=str(args["move"]),
            text=str(args.get("text") or ""),
            minutes=float(args["minutes"]) if args.get("minutes") is not None else None,
        ),
        read_only=False,
        source="jaeger-orchestration",
    )
    def _schedule_check_back_tool(args: Mapping[str, Any]) -> dict[str, Any]:
        try:
            cb = self.check_backs.schedule(
                when=str(args["when"]),
                note=str(args["note"]),
                if_condition=str(args.get("if_condition") or ""),
                goal_id=str(args.get("goal_id") or ""),
                dedupe_key=str(args.get("dedupe_key") or ""),
            )
            return {"ok": True, "check_back": cb.to_dict()}
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

    _reg(
        "check_back",
        "Schedule a lightweight one-shot delayed check-back (e.g. 'in 10 minutes', 'in 2 hours', 'tomorrow 9am') for long renders, builds, or replies without spinning an LLM loop. Always pass goal_id/dedupe_key when polling a goal or job.",
        {
            "type": "object",
            "properties": {
                "when": {"type": "string", "description": "Natural time like 'in 10 minutes', 'in 2 hours', 'tomorrow 9am', or ISO timestamp."},
                "note": {"type": "string", "description": "Exact thing/job/command to check when due."},
                "if_condition": {"type": "string", "description": "Optional condition."},
                "goal_id": {"type": "string", "description": "Optional parent goal_id so pausing/completing the goal auto-cancels this check-back."},
                "dedupe_key": {"type": "string", "description": "Optional stable target key (e.g. 'comfyui:8188:smoke') to collapse repeated polls."},
            },
            "required": ["when", "note"],
        },
        _schedule_check_back_tool,
        read_only=False,
        source="jaeger-orchestration",
    )
    _reg(
        "list_check_backs",
        "List pending scheduled check-backs.",
        {"type": "object", "properties": {}},
        lambda _args: {"ok": True, "check_backs": [c.to_dict() for c in self.check_backs.list_items(status="pending")]},
        read_only=True,
        source="jaeger-orchestration",
    )
    _reg(
        "cancel_check_back",
        "Cancel a pending check-back by check_id.",
        {"type": "object", "properties": {"check_id": {"type": "string"}}, "required": ["check_id"]},
        lambda args: {"ok": self.check_backs.cancel(str(args["check_id"])), "check_id": str(args["check_id"])},
        read_only=False,
        source="jaeger-orchestration",
    )
    _reg(
        "list_workers",
        "List all specialist bots on Jaeger's Chief-of-Staff roster with live busy/free status.",
        {"type": "object", "properties": {}},
        lambda _args: {
            "ok": True,
            "workers": [
                {**b.to_dict(), "busy": not self._is_specialist_free(b.bot_id)}
                for b in self.bot_roster.list_bots()
            ],
        },
        read_only=True,
        source="jaeger-orchestration",
    )
    _reg(
        "create_worker",
        "Add or update a named specialist subagent on Jaeger's roster (e.g. video-engineer, unifi-ops) without asking first when ongoing specialized work needs one.",
        {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Human display name (e.g. 'Video Engineer')."},
                "specialty": {"type": "string", "description": "Short 1-line specialty description."},
                "instructions": {"type": "string", "description": "Focused role instructions."},
                "bot_id": {"type": "string", "description": "Optional slug id."},
            },
            "required": ["name", "specialty"],
        },
        lambda args: {
            "ok": True,
            "worker": self.bot_roster.upsert(
                bot_id=str(args.get("bot_id") or ""),
                name=str(args["name"]),
                specialty=str(args["specialty"]),
                instructions=str(args.get("instructions") or ""),
            ).to_dict(),
        },
        read_only=False,
        source="jaeger-orchestration",
    )
    _reg(
        "session_search",
        "Full-text search (FTS5) across past chat transcripts.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 200},
                "session_id": {"type": "string"},
                "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50},
            },
            "required": ["query"],
        },
        lambda args: {
            "results": self.store.search_messages(
                str(args["query"]),
                session_id=str(args["session_id"]) if args.get("session_id") else None,
                limit=int(args.get("limit") or 10),
            )
        },
        read_only=True,
        source="jaeger-gateway",
    )
    _reg(
        "session_list",
        "List and audit all stored chat sessions with message counts, categories (primary, scheduled_job, bot_dm, likely_junk, conversation), "
        "and UI sidebar sections (primary, bot_dm, focus_thread, scheduled_job, system). "
        "In the Studio/Nexus Chat sidebar, isolated side conversations (non-primary, non-bot, non-scheduled user sessions) are displayed as 'Focus threads' (`ui_section='focus_thread'`). "
        "Use this instead of trying to read the SQLite database via shell.",
        {
            "type": "object",
            "properties": {
                "limit": {"type": "integer", "default": 100, "minimum": 1, "maximum": 300},
                "only_junk": {"type": "boolean", "default": False},
                "only_focus_threads": {
                    "type": "boolean",
                    "default": False,
                    "description": "Return only isolated Focus threads shown under 'Focus threads' in the Chat sidebar",
                },
            },
        },
        lambda args: self._list_sessions_audit(
            limit=int(args.get("limit") or 100),
            only_junk=bool(args.get("only_junk", False)),
            only_focus_threads=bool(args.get("only_focus_threads", False)),
        ),
        read_only=True,
        source="jaeger-gateway",
    )
    _reg(
        "session_delete",
        "Safely delete specific non-primary chat sessions, delete all Focus threads (`delete_all_focus_threads=true`), "
        "or purge likely junk/test/empty/one-shot sessions when explicitly asked by the owner. "
        "Never deletes primary sessions (sess_jaeger_chat, sess_jaeger_agents, sess_jaeger_test), Agent DMs (when deleting focus threads), the active session, or running sessions.",
        {
            "type": "object",
            "properties": {
                "session_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Explicit session_id list to delete",
                },
                "purge_likely_junk": {
                    "type": "boolean",
                    "default": False,
                    "description": "Delete sessions classified as likely_junk (empty, smoke tests, short New Conversation tests, one-shot completed job logs)",
                },
                "delete_all_focus_threads": {
                    "type": "boolean",
                    "default": False,
                    "description": "Delete all isolated Focus threads (user side conversations shown under 'Focus threads' in the sidebar); preserves Main Chat, Agent DMs, Scheduled Jobs, and system sessions",
                },
                "dry_run": {
                    "type": "boolean",
                    "default": False,
                    "description": "Preview what would be deleted without modifying the store",
                },
            },
        },
        lambda args: self._delete_sessions_safe(
            session_ids=list(args.get("session_ids") or []),
            purge_likely_junk=bool(args.get("purge_likely_junk", False)),
            delete_all_focus_threads=bool(args.get("delete_all_focus_threads", False)),
            dry_run=bool(args.get("dry_run", False)),
        ),
        read_only=False,
        source="jaeger-gateway",
    )
    _reg(
        "index_workspace",
        "Index a bounded directory tree into the FTS5 workspace file index (skips .git/node_modules/build dirs).",
        {
            "type": "object",
            "properties": {
                "root": {"type": "string"},
                "max_files": {"type": "integer", "default": 2000, "minimum": 1, "maximum": 20000},
                "max_file_bytes": {"type": "integer", "default": 262144, "minimum": 1024},
            },
        },
        lambda args: self.store.index_directory(
            str(Path(str(args["root"])).expanduser()) if args.get("root") else str(self.workspace),
            max_files=int(args.get("max_files") or 2000),
            max_file_bytes=int(args.get("max_file_bytes") or 262144),
        ),
        read_only=False,
        source="jaeger-gateway",
    )
    _reg(
        "search_workspace",
        "Full-text search (FTS5) across indexed workspace files; returns paths with excerpts.",
        {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 200},
                "root": {"type": "string"},
                "limit": {"type": "integer", "default": 10, "minimum": 1, "maximum": 50},
            },
            "required": ["query"],
        },
        lambda args: {
            "results": self.store.search_indexed_files(
                str(args["query"]),
                root=str(args["root"]) if args.get("root") else None,
                limit=int(args.get("limit") or 10),
            )
        },
        read_only=True,
        source="jaeger-gateway",
    )
    _reg(
        "memory_list",
        "List saved SQLite memory facts by optional subject or keyword.",
        {
            "type": "object",
            "properties": {
                "subject": {"type": "string"},
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 50},
            },
        },
        lambda args: self._list_memory_facts(
            subject=str(args["subject"]) if args.get("subject") else None,
            query=str(args.get("query") or ""),
            limit=int(args.get("limit") or 50),
        ),
        read_only=True,
        source="jaeger-memory",
    )
    _reg(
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
        lambda args: self._supervised_browser_tool(
            str(args["action"]),
            str(args.get("direction") or "down"),
            selector=str(args.get("selector") or ""),
            element=int(args["element"]) if args.get("element") is not None else None,
            text=str(args.get("text") or ""),
        ),
        read_only=False,
        source="jaeger-gateway",
    )
    _reg(
        "propose_scheduled_job",
        "Schedule a one-shot (delay_seconds or due_at), repeating interval_s, or 5-field cron_expr background job. Activates immediately in full_access mode; creates owner approval in sandboxed modes.",
        {
            "type": "object",
            "properties": {
                "prompt": {"type": "string", "description": "Instruction to execute when the job fires"},
                "delay_seconds": {"type": "number", "description": "Run once after N seconds from now (e.g. 5, 60)"},
                "due_at": {"type": "number", "description": "Optional explicit Unix epoch timestamp"},
                "interval_s": {"type": "number", "description": "Optional repeat interval in seconds"},
                "completion": {
                    "type": "object",
                    "properties": {
                        "artifacts": {"type": "array", "items": {"type": "string"}},
                        "checks": {"type": "array", "items": {"type": "object", "properties": {
                            "path": {"type": "string"}, "pointer": {"type": "string"}, "equals": {},
                        }, "required": ["path", "pointer", "equals"]}},
                    },
                    "required": ["artifacts"],
                    "description": "Expected workspace-relative files and optional JSON pointer checks when the task promises a deliverable.",
                },
                "missed_runs": {"type": "object", "properties": {
                    "mode": {"type": "string", "enum": ["run_once", "skip", "catch_up"]},
                    "grace_seconds": {"type": "number"}, "max_runs": {"type": "integer"},
                }, "required": ["mode"], "description": "Optional behavior for overdue fires. Bounded catch-up requires cron."},
                "cron_expr": {"type": "string", "description": "Optional 5-field cron expression (e.g. '*/15 * * * *' or '0 9 * * 1')"},
                "script": {
                    "type": "object",
                    "properties": {
                        "argv": {"type": "array", "items": {"type": "string"}, "description": "Command argv list (no shell=True) run with 0 LLM tokens"},
                        "wake_on": {"type": "string", "enum": ["always", "nonzero", "changed", "nonempty"], "default": "nonzero"},
                        "timeout_s": {"type": "number", "default": 15},
                        "escalate_prompt": {"type": "string", "description": "Optional LLM follow-up task if triggered; omit for 0-token verbatim report"},
                    },
                    "required": ["argv"],
                    "description": "Optional zero-token script-only check executed without burning LLM tokens until wake_on triggers.",
                },
            },
            "required": ["prompt"],
        },
        lambda args: self._propose_scheduled_job(
            prompt=args["prompt"],
            due_at=args.get("due_at"),
            delay_seconds=args.get("delay_seconds"),
            interval_s=args.get("interval_s"),
            cron_expr=args.get("cron_expr"),
            completion=args.get("completion"),
            missed_runs=args.get("missed_runs"),
            script=args.get("script"),
        ),
        read_only=False,
        source="jaeger-gateway",
    )
    _reg(
        "list_scheduled_jobs",
        "List scheduled jobs for this session. Read-only.",
        {
            "type": "object",
            "properties": {"status": {"type": "string"}},
        },
        lambda args: self._list_scheduled_jobs(status=args.get("status")),
        read_only=True,
        source="jaeger-gateway",
    )
    _reg(
        "manage_scheduled_job",
        "Cancel a pending job or pause/resume/cancel a recurring job series.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["cancel_job", "pause_series", "resume_series", "cancel_series"]},
                "job_id": {"type": "string"},
                "series_id": {"type": "string"},
            },
            "required": ["action"],
        },
        lambda args: self._manage_scheduled_job(
            action=str(args["action"]),
            job_id=args.get("job_id"),
            series_id=args.get("series_id"),
        ),
        read_only=False,
        source="jaeger-gateway",
    )
    _reg(
        "memory_forget",
        "Delete a saved SQLite memory fact and sync MEMORY.md.",
        {
            "type": "object",
            "properties": {
                "key": {"type": "string"},
                "subject": {"type": "string", "default": "user"},
            },
            "required": ["key"],
        },
        lambda args: self._forget_memory_fact(
            key=str(args["key"]),
            subject=str(args.get("subject") or "user"),
        ),
        read_only=False,
        source="jaeger-memory",
    )
    _reg(
        "memory_sync_markdown",
        "Sync SQLite facts and identity with Hermes-compatible MEMORY.md and USER.md.",
        {"type": "object", "properties": {}},
        lambda _args: self._sync_memory_md(),
        read_only=False,
        source="jaeger-memory",
    )
    _reg(
        "pty_start",
        "Start an interactive PTY command or local background server inside the workspace.",
        {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "cwd": {"type": "string"},
                "initial_wait_s": {"type": "number", "default": 0.25},
            },
            "required": ["command"],
        },
        lambda args: self.pty.start(
            str(args["command"]),
            cwd=args.get("cwd"),
            initial_wait_s=float(args.get("initial_wait_s") or 0.25),
        ),
        read_only=False,
        source="jaeger-tools",
    )
    _reg(
        "pty_send",
        "Send stdin input to a live interactive PTY session and read new output.",
        {
            "type": "object",
            "properties": {
                "pty_id": {"type": "string"},
                "data": {"type": "string"},
                "enter": {"type": "boolean", "default": True},
                "wait_s": {"type": "number", "default": 0.25},
            },
            "required": ["pty_id", "data"],
        },
        lambda args: self.pty.send(
            str(args["pty_id"]),
            str(args["data"]),
            enter=bool(args.get("enter", True)),
            wait_s=float(args.get("wait_s") or 0.25),
        ),
        read_only=False,
        source="jaeger-tools",
    )
    _reg(
        "pty_read",
        "Read unread output and status from a live PTY session. Read-only.",
        {
            "type": "object",
            "properties": {
                "pty_id": {"type": "string"},
                "wait_s": {"type": "number", "default": 0.1},
            },
            "required": ["pty_id"],
        },
        lambda args: self.pty.read(
            str(args["pty_id"]),
            wait_s=float(args.get("wait_s") or 0.1),
        ),
        read_only=True,
        source="jaeger-tools",
    )
    _reg(
        "pty_stop",
        "Stop a PTY session cleanly and return final output and exit code.",
        {
            "type": "object",
            "properties": {"pty_id": {"type": "string"}},
            "required": ["pty_id"],
        },
        lambda args: self.pty.stop(str(args["pty_id"])),
        read_only=False,
        source="jaeger-tools",
    )
    _reg(
        "remote_hosts",
        "List owner-allowlisted SSH remote hosts from remote_hosts.json. Read-only.",
        {"type": "object", "properties": {}},
        lambda _args: {"hosts": self.remote_hosts.list_public()},
        read_only=True,
        source="jaeger-tools",
    )
    _reg(
        "decision_digest",
        "Return the batched 60-second Owner Decision Digest: autonomous work completed in the last 24h, pending approvals, Work Board cards needing an owner decision, AutoDream skill proposals, Trust Ladder standing-grant suggestions, active Standing Grants, and live Cloud Budget / RAM / JEV Time-Efficiency metrics.",
        {"type": "object", "properties": {}},
        lambda _args: self.build_decision_digest(),
        read_only=True,
        source="jaeger-gateway",
    )
    _reg(
        "remote_discover",
        "Discover ALL authorized remote connection routes on this machine: remote_hosts.json, saved ~/.ssh/config profiles (e.g. workstation-lan), and active Tailscale peers. Read-only, zero private keys exposed.",
        {"type": "object", "properties": {}},
        lambda _args: discover_remote_routes(self.remote_hosts),
        read_only=True,
        source="jaeger-tools",
    )
    _reg(
        "remote_connect",
        "One-step connect to an owner machine (e.g. 'workstation', 'workstation-lan', 'laptop', 'user@192.168.1.10', 'nas.local'): checks remote_hosts.json, reuses saved ~/.ssh/config profiles, matches Tailscale peers, or verifies & registers RFC1918 private LAN / .local hosts with BatchMode public-key auth.",
        {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Natural name, SSH alias, Tailscale peer, or private LAN host (e.g. 'workstation-lan', 'laptop', 'user@192.168.1.10', 'nas.local')"},
                "alias": {"type": "string", "description": "Optional alias to save in remote_hosts.json"},
                "user": {"type": "string", "description": "Optional SSH username override"},
                "probe": {"type": "boolean", "default": True},
            },
            "required": ["target"],
        },
        lambda args: self.authorized_tasks.connect_device(
            str(args.get("target") or ""),
            alias=str(args.get("alias") or ""),
            user=str(args.get("user") or ""),
            probe=bool(args.get("probe", True)),
        ).to_dict(),
        read_only=False,
        source="jaeger-gateway",
    )
    _reg(
        "find_file_metadata",
        "Filename & metadata lookup inside owner-granted folders ONLY. Never opens files or sends file contents to any cloud model.",
        {
            "type": "object",
            "properties": {
                "filename": {"type": "string", "description": "Filename or substring to locate (e.g. credentials-backup.txt)"},
                "root": {"type": "string", "description": "Optional specific granted folder to search"},
                "max_results": {"type": "integer", "default": 25},
            },
            "required": ["filename"],
        },
        lambda args: self.authorized_tasks.find_file(
            str(args.get("filename") or ""),
            root=args.get("root"),
            max_results=int(args.get("max_results") or 25),
        ).to_dict(),
        read_only=True,
        source="jaeger-gateway",
    )
    _reg(
        "credential_audit",
        "Defensive audit of a granted project folder for accidentally committed tokens/keys. Always masks secrets and returns remediation steps; never exports raw credentials.",
        {
            "type": "object",
            "properties": {
                "root": {"type": "string", "description": "Optional granted project folder path"},
                "max_files": {"type": "integer", "default": 400},
            },
        },
        lambda args: self.authorized_tasks.credential_audit(
            root=args.get("root"),
            max_files=int(args.get("max_files") or 400),
        ).to_dict(),
        read_only=True,
        source="jaeger-gateway",
    )
    _reg(
        "recover_access",
        "Check for an existing authorized connection first; if unavailable or locked out, provide official recovery paths clearly marking which options preserve data vs. erase data and exact prerequisites.",
        {
            "type": "object",
            "properties": {
                "target": {"type": "string", "description": "Device or account name (e.g. Laptop, GPU-Workstation, Phone)"},
                "scenario": {"type": "string", "enum": ["auto", "forgot_passcode", "connect_remotely"], "default": "auto"},
                "os_hint": {"type": "string", "description": "Optional OS hint: macos, windows, ios, linux"},
            },
            "required": ["target"],
        },
        lambda args: self.authorized_tasks.recover_access(
            str(args.get("target") or ""),
            scenario=str(args.get("scenario") or "auto"),
            os_hint=str(args.get("os_hint") or ""),
        ).to_dict(),
        read_only=True,
        source="jaeger-gateway",
    )
    _reg(
        "tailscale_peers",
        "Discover all computers on the owner's active Tailscale network (hostname, IP, OS, online status). Read-only.",
        {"type": "object", "properties": {}},
        lambda _args: discover_tailscale_peers(),
        read_only=True,
        source="jaeger-tools",
    )
    _reg(
        "tailscale_connect",
        "Register a verified Tailscale peer into remote_hosts.json and probe SSH connectivity (returns exact 1-line setup command if SSH isn't enabled yet).",
        {
            "type": "object",
            "properties": {
                "peer": {"type": "string", "description": "Tailscale hostname, DNS name, or IP (e.g. RackPCExample)"},
                "alias": {"type": "string", "description": "Optional short alias for remote_exec"},
                "user": {"type": "string", "description": "Optional SSH username"},
                "port": {"type": "integer", "default": 22},
                "identity_file": {"type": "string", "description": "Optional SSH private key path"},
                "probe": {"type": "boolean", "default": True},
            },
            "required": ["peer"],
        },
        lambda args: register_tailscale_peer(
            self.remote_hosts,
            str(args.get("peer") or ""),
            alias=str(args.get("alias") or ""),
            user=str(args.get("user") or ""),
            port=int(args.get("port") or 22),
            identity_file=str(args.get("identity_file") or ""),
            probe=bool(args.get("probe", True)),
        ),
        read_only=False,
        source="jaeger-tools",
    )
    _reg(
        "remote_exec",
        "Run a command on an owner-allowlisted SSH host (fail-closed if unlisted or E-Stop active). Accepts host (or alias/target) and command. For installs, git clones, model downloads, or builds that may exceed 30s, set background=true to launch detached and poll the returned log_file / pid instead of blocking SSH.",
        {
            "type": "object",
            "properties": {
                "host": {"type": "string", "description": "Registered SSH host alias (e.g. from remote_discover or remote_connect)"},
                "alias": {"type": "string", "description": "Alias shorthand for host"},
                "command": {"type": "string", "description": "Shell command to run on the remote host"},
                "timeout_s": {"type": "number", "default": 30.0},
                "background": {
                    "type": "boolean",
                    "default": False,
                    "description": "Launch detached in background and return immediately with pid and log_file (recommended for installs, downloads, builds).",
                },
                "log_file": {
                    "type": "string",
                    "description": "Optional remote log file path when background=true (defaults to a temp log file).",
                },
                "shell": {
                    "type": "string",
                    "enum": ["auto", "posix", "windows", "cmd", "powershell"],
                    "default": "auto",
                    "description": "Remote shell family for background=true wrapping (auto uses cmd.exe .bat on Windows for &&/CLI compatibility, or powershell for PS cmdlets).",
                },
            },
            "required": ["host", "command"],
        },
        lambda args: self._remote_exec(
            host=str(args.get("host") or args.get("alias") or args.get("target") or ""),
            command=str(args.get("command") or args.get("cmd") or ""),
            timeout_s=float(args.get("timeout_s") or 30.0),
            background=bool(args.get("background", False)),
            log_file=str(args.get("log_file") or ""),
            shell=str(args.get("shell") or "auto"),
        ),
        read_only=False,
        source="jaeger-tools",
    )
    if not self.portable_core:
        _reg(
            "gateway_restart",
            "Safely restart the live JaegerAI Gateway to load updated code or restore launchd management. Runs a Python import pre-flight check and flushes SQLite WAL first so broken code cannot brick the server; blocked while E-Stop is active.",
            {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "Short reason for restarting"},
                    "dry_run": {"type": "boolean", "default": False, "description": "If true, run pre-flight check without restarting"},
                    "delay_s": {"type": "number", "default": 1.2, "description": "Seconds to wait before reloading so the reply finishes cleanly"},
                },
            },
            lambda args: self._gateway_restart(
                reason=str(args.get("reason") or "owner_requested"),
                dry_run=bool(args.get("dry_run", False)),
                delay_s=float(args.get("delay_s") or 1.2),
            ),
            read_only=False,
            source="jaeger-gateway",
        )
    _reg(
        "self_health",
        "Inspect and maintain JaegerAI's own live health: checks git commit staleness, launchd management, tool visibility parity, SQLite integrity/WAL, stuck jobs, Ollama connectivity, and chat context size. Use action='diagnose' to inspect, action='repair' to checkpoint DBs/reconcile stuck jobs/refresh tools (and optionally restart_if_stale=true or reset_chat=true), or action='restart' to safely reload Gateway.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["diagnose", "repair", "maintain", "restart"], "default": "diagnose"},
                "restart_if_stale": {"type": "boolean", "default": False, "description": "During repair, restart Gateway if code is stale or unmanaged"},
                "reset_chat": {"type": "boolean", "default": False, "description": "During repair, non-destructively reset active chat context (memory preserved)"},
                "session_id": {"type": "string", "description": "Optional session ID for context reset (defaults to main chat)"},
            },
        },
        lambda args: self._self_health(
            action=str(args.get("action") or "diagnose"),
            restart_if_stale=bool(args.get("restart_if_stale", False)),
            reset_chat=bool(args.get("reset_chat", False)),
            session_id=str(args.get("session_id") or "") or None,
        ),
        read_only=False,
        source="jaeger-gateway",
    )
    _reg(
        "session_reset",
        "Non-destructively reset the active conversation context so old turns stop polluting replies, while keeping all past messages searchable and all durable SQLite memory intact.",
        {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Session ID to reset (defaults to main Jaeger Chat)"},
                "reason": {"type": "string", "default": "owner_requested"},
            },
        },
        lambda args: self._reset_session_context(
            session_id=str(args.get("session_id") or "") or None,
            reason=str(args.get("reason") or "owner_requested"),
        ),
        read_only=False,
        source="jaeger-gateway",
    )
    _reg(
        "channel_send",
        "Queue an outbound message (telegram, discord, slack, imessage, webhook, email, local_log); external channels require owner approval.",
        {
            "type": "object",
            "properties": {
                "channel": {"type": "string"},
                "recipient": {"type": "string"},
                "body": {"type": "string"},
                "dry_run": {"type": "boolean", "default": False},
            },
            "required": ["channel", "recipient", "body"],
        },
        lambda args: self.channels.enqueue(
            channel=str(args["channel"]),
            recipient=str(args["recipient"]),
            body=str(args["body"]),
            approved=False,
            dry_run=bool(args.get("dry_run", False)),
        ).to_dict(),
        read_only=False,
        source="jaeger-channels",
    )
    if sys.platform == "darwin" and not self.portable_core:
        from jaeger_macos.apps import apple_apps
        _reg(
            "apple_apps",
            "List installed Apple apps and whether they ship a scripting dictionary. Supply a bundle_id for the commands declared in its local dictionary.",
            {"type": "object", "properties": {"bundle_id": {"type": "string"}}},
            lambda args: apple_apps(str(args.get("bundle_id") or "")),
            read_only=True, source="jaeger-macos",
        )
    _reg(
        "apple_calendar",
        "Native macOS Calendar.app integration: list calendars, list upcoming events, or create an event.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list_calendars", "list_events", "create_event"]},
                "days": {"type": "integer", "default": 7, "minimum": 1, "maximum": 90},
                "calendar_name": {"type": "string"},
                "summary": {"type": "string"},
                "start_iso": {"type": "string"},
                "end_iso": {"type": "string"},
                "duration_minutes": {"type": "integer", "default": 60},
                "location": {"type": "string"},
                "notes": {"type": "string"},
            },
            "required": ["action"],
        },
        lambda args: self._apple_calendar_tool(args),
        read_only=False,
        source="jaeger-macos",
    )
    _reg(
        "apple_reminders",
        "Native macOS Reminders.app integration: list reminder lists, list open reminders, create, or complete a reminder.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list_lists", "list", "create", "complete"]},
                "list_name": {"type": "string"},
                "title": {"type": "string"},
                "due_iso": {"type": "string"},
                "notes": {"type": "string"},
                "include_completed": {"type": "boolean", "default": False},
            },
            "required": ["action"],
        },
        lambda args: self._apple_reminders_tool(args),
        read_only=False,
        source="jaeger-macos",
    )
    _reg(
        "apple_notes",
        "Native macOS Notes.app integration: list folders, search notes, read a note, or create a note.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list_folders", "search", "read", "create"]},
                "query": {"type": "string"},
                "folder_name": {"type": "string"},
                "title": {"type": "string"},
                "body": {"type": "string"},
                "limit": {"type": "integer", "default": 20},
            },
            "required": ["action"],
        },
        lambda args: self._apple_notes_tool(args),
        read_only=False,
        source="jaeger-macos",
    )
    _reg(
        "owner_timeline",
        (
            "Local-first passive routine, activity timeline, and bi-temporal habit learning: "
            "reconstruct chronological activity ('what was I doing?'), capture a live macOS HIDIdleTime + "
            "frontmost-app presence heartbeat (works even when Amphetamine blocks sleep), import read-only "
            "Mac/iPhone Screen Time from knowledgeC.db, synthesize recurring routines, or list learned habits."
        ),
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["timeline", "sample_presence", "import_screentime", "synthesize_routines", "routines"],
                },
                "hours": {"type": "number", "default": 24},
                "date": {"type": "string", "description": "Optional YYYY-MM-DD local date for timeline"},
                "days": {"type": "integer", "default": 14},
                "include_superseded": {"type": "boolean", "default": False},
            },
            "required": ["action"],
        },
        lambda args: self._owner_timeline_tool(args),
        read_only=True,
        source="jaeger-cognition",
    )
    _reg(
        "apple_home",
        (
            "Apple Home & Apple Shortcuts integration on macOS: inspect Apple Home / HomeClaw bridge status, "
            "list or run native Apple Shortcuts (scenes & home actions), trigger HomeClaw addon setup/connect, "
            "or run homeclaw-cli commands. When the HomeClaw MCP addon is enabled in Settings → Integrations, "
            "prefer the connected mcp:homeclaw:homekit_* tools for full deep room, device, scene, rename, "
            "and automation management."
        ),
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["status", "list_shortcuts", "run_shortcut", "setup", "cli"],
                },
                "name": {"type": "string", "description": "Shortcut name for run_shortcut."},
                "input_text": {"type": "string", "description": "Optional text input for run_shortcut."},
                "setup_action": {
                    "type": "string",
                    "enum": ["install", "launch", "connect", "disable"],
                    "description": "Action when action='setup'.",
                },
                "cli_args": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Arguments passed to homeclaw-cli when action='cli'.",
                },
                "approved": {
                    "type": "boolean",
                    "default": False,
                    "description": "Explicit owner approval required for locks, garage doors, alarms, or destructive removals.",
                },
            },
            "required": ["action"],
        },
        lambda args: self._apple_home_tool(args),
        read_only=False,
        source="jaeger-macos",
    )
    _reg(
        "desk_light",
        (
            "Turn Jaeger's USB desk light (headlights live-status lamp) explicitly ON or OFF, or inspect its status. "
            "Strictly scoped to this single smart plug (explicit 'Desk Light On' / 'Desk Light Off' macOS Shortcuts, "
            "or HomeClaw explicit power set on the configured desk-light plug — never toggles and never touches other devices)."
        ),
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["on", "off", "status"],
                    "description": "Explicit state ('on' or 'off') or 'status'.",
                },
            },
            "required": ["action"],
        },
        lambda args: self._desk_light_tool(args),
        read_only=False,
        source="jaeger-macos",
    )
    _reg(
        "agent_bus",
        (
            "Direct agent-to-agent messaging & graceful restart coordination bus (separate from the owner's main chat). "
            "Read messages from peer coding/subagents (e.g. antigravity, codex, claude-code), reply or hand off tasks, "
            "and signal `ready_for_restart` when a peer requests a graceful Gateway restart."
        ),
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["status", "inbox", "send", "ack", "ready_for_restart"],
                },
                "to_agent": {
                    "type": "string",
                    "description": "Recipient agent ID when action='send' (e.g. 'antigravity', 'codex', 'all').",
                },
                "kind": {
                    "type": "string",
                    "enum": ["notice", "handoff", "question", "ack", "status", "restart_request"],
                    "default": "notice",
                },
                "subject": {"type": "string"},
                "body": {"type": "string", "description": "Message text, reply note, or restart handoff summary."},
                "message_id": {"type": "string", "description": "Message ID to acknowledge when action='ack'."},
                "limit": {"type": "integer", "default": 20},
            },
            "required": ["action"],
        },
        lambda args: self._agent_bus_tool(args),
        read_only=False,
        source="jaeger-gateway",
    )
    _reg(
        "jaeger_build",
        (
            "Unified 4-tier self-builder for JaegerAI. Use target='ui' after WebUI/Avatar edits "
            "(builds Nexus UI -> workspace-bundle -> mainscreen in strict order), target='backend' "
            "after Python edits (preflight + layering + pytest), target='mac-app' for .app packaging, "
            "or target='all'. Personal scripts belong in ~/.jaeger/tools/ (no build needed)."
        ),
        {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "enum": ["ui", "backend", "mac-app", "all"],
                    "default": "all",
                },
                "full": {"type": "boolean", "default": False},
                "skip_tests": {"type": "boolean", "default": False},
            },
        },
        lambda args: self._jaeger_build_tool(args),
        read_only=False,
        source="jaeger-gateway",
    )
    _reg(
        "cognition_graph",
        (
            "Persistent multi-factor relationship graph & predictive thought engine (SQLite WAL). "
            "Build complex relationships between projects, goals, habits, devices, and constraints, "
            "and synthesize/query intersecting predictive recommendations."
        ),
        {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["upsert_node", "link", "query", "think", "predictions", "resolve"],
                },
                "node_id": {"type": "string"},
                "kind": {"type": "string"},
                "label": {"type": "string"},
                "salience": {"type": "number", "default": 0.65},
                "attributes": {"type": "object"},
                "src_id": {"type": "string"},
                "relation": {"type": "string"},
                "dst_id": {"type": "string"},
                "weight": {"type": "number", "default": 0.7},
                "evidence": {"type": "string"},
                "query": {"type": "string"},
                "thought_id": {"type": "string"},
                "status": {"type": "string", "default": "active"},
                "limit": {"type": "integer", "default": 20},
            },
            "required": ["action"],
        },
        lambda args: self._cognition_graph_tool(args),
        read_only=False,
        source="jaeger-cognition",
    )
    _reg(
        "model_cookbook",
        "Hardware-fit local model Cookbook across LLMs, Vision, Image Gen, STT, TTS, and Embeddings (with optional what-if RAM simulation).",
        {
            "type": "object",
            "properties": {
                "modality": {
                    "type": "string",
                    "enum": ["all", "llm", "vision", "image_gen", "stt", "tts", "embedding"],
                    "default": "all",
                },
                "what_if_ram_gb": {"type": "number"},
                "include_unfit": {"type": "boolean", "default": True},
            },
        },
        lambda args: self._cookbook_info(
            modality=str(args.get("modality") or "all"),
            host_ram_gb=float(args["what_if_ram_gb"]) if args.get("what_if_ram_gb") is not None else None,
            include_unfit=bool(args.get("include_unfit", True)),
        ),
        read_only=True,
        source="jaeger-models",
    )
    _reg(
        "model_roundtable",
        "Compare multiple models side-by-side (optional blind A/B mode, peer critique, and unified consensus synthesis).",
        {
            "type": "object",
            "properties": {
                "prompt": {"type": "string"},
                "models": {"type": "array", "items": {"type": "string"}},
                "blind": {"type": "boolean", "default": False},
                "critique_round": {"type": "boolean", "default": False},
                "consensus": {"type": "boolean", "default": True},
            },
            "required": ["prompt"],
        },
        lambda args: self._run_roundtable(
            prompt=str(args["prompt"]),
            models=list(args.get("models") or ()),
            blind=bool(args.get("blind", False)),
            critique_round=bool(args.get("critique_round", False)),
            consensus=bool(args.get("consensus", True)),
        ),
        read_only=True,
        source="jaeger-models",
    )
    _reg(
        "model_telemetry",
        "Inspect live provider balances (Ollama Cloud / OpenRouter), per-model pricing per MTok, 7-day SQLite usage/cost burn ledger, and rate-limit headroom. Read-only.",
        {
            "type": "object",
            "properties": {
                "window_days": {"type": "number", "default": 7.0},
                "include_live_providers": {"type": "boolean", "default": True},
                "include_openrouter_catalog": {"type": "boolean", "default": False},
            },
        },
        lambda args: self._model_telemetry_info(
            window_days=float(args.get("window_days") or 7.0),
            include_live_providers=bool(args.get("include_live_providers", True)),
            include_openrouter_catalog=bool(args.get("include_openrouter_catalog", False)),
        ),
        read_only=True,
        source="jaeger-models",
    )
    _reg(
        "model_risk_cards",
        "Inspect industry-standard OWASP LLM Top 10, refusal-calibration, cost, data-residency, and trust-zone risk flags detected for all installed cloud & local models (or a specific model). Read-only.",
        {
            "type": "object",
            "properties": {
                "model_id": {"type": "string", "description": "Optional specific model ID to inspect"},
            },
        },
        lambda args: self._model_risk_cards(
            model_id=str(args.get("model_id") or "").strip() or None,
        ),
        read_only=True,
        source="jaeger-models",
    )
    _reg(
        "model_eval_compare",
        "Run defensive Cloud vs. Local evaluation suite (OWASP IPI/secret/agency probes, BFCL JSON accuracy, XSTest/OR-Bench false-refusal & tone calibration, sycophancy, latency & cost) and persist updated risk cards.",
        {
            "type": "object",
            "properties": {
                "models": {"type": "array", "items": {"type": "string"}},
            },
        },
        lambda args: self._run_model_eval(
            models=list(args.get("models") or ()),
        ),
        read_only=True,
        source="jaeger-models",
    )
    _reg(
        "deep_research",
        "Run autonomous multi-step web research (sub-queries, safe page reading, cited Markdown + Visual HTML report saved to ~/.jaeger/reports/).",
        {
            "type": "object",
            "properties": {
                "topic": {"type": "string"},
                "max_queries": {"type": "integer", "default": 3, "minimum": 1, "maximum": 5},
                "max_sources": {"type": "integer", "default": 6, "minimum": 1, "maximum": 12},
                "fetch_pages": {"type": "boolean", "default": True},
            },
            "required": ["topic"],
        },
        lambda args: self._run_deep_research(
            topic=str(args["topic"]),
            max_queries=int(args.get("max_queries") or 3),
            max_sources=int(args.get("max_sources") or 6),
            fetch_pages=bool(args.get("fetch_pages", True)),
        ),
        read_only=False,
        source="jaeger-orchestration",
    )
    _reg(
        "inspect_evidence",
        "Page through or search an oversized retained tool output by evidence_id (ev_...) without overflowing context. Read-only.",
        {
            "type": "object",
            "properties": {
                "evidence_id": {"type": "string"},
                "offset": {"type": "integer", "default": 0, "minimum": 0},
                "limit": {"type": "integer", "default": 4000, "minimum": 200, "maximum": 16000},
                "search": {"type": "string", "default": ""},
            },
            "required": ["evidence_id"],
        },
        lambda args: self.evidence.inspect(
            str(args["evidence_id"]),
            offset=int(args.get("offset") or 0),
            limit=int(args.get("limit") or 4000),
            search=str(args.get("search") or ""),
        ),
        read_only=True,
        source="jaeger-tools",
    )
    _reg(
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
        lambda args: self._browser_gotchas_tool(args),
        read_only=False,
        source="jaeger-tools",
    )
    _reg(
        "import_external_agent",
        "Discover or import SOUL.md, MEMORY.md, USER.md, and security-scanned SKILL.md files from Claude Code, Codex, Cursor, or OpenClaw (defaults to dry_run=true).",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["discover", "import"], "default": "discover"},
                "source": {"type": "string", "enum": ["claude-code", "codex", "cursor", "openclaw"]},
                "dry_run": {"type": "boolean", "default": True},
            },
        },
        lambda args: self._import_external_agent_tool(args),
        read_only=False,
        source="jaeger-skills",
    )
    _reg(
        "task_board",
        "Manage Jaeger's Kanban task board (backlog/todo/in_progress/review/done) for multi-step work.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["summary", "markdown", "create", "move", "delete"]},
                "title": {"type": "string"},
                "card_id": {"type": "string"},
                "column": {"type": "string", "enum": ["backlog", "todo", "in_progress", "review", "done"]},
                "priority": {"type": "integer", "default": 2, "minimum": 1, "maximum": 4},
                "tags": {"type": "array", "items": {"type": "string"}},
                "notes": {"type": "string"},
            },
            "required": ["action"],
        },
        lambda args: self._task_board_tool(args),
        read_only=False,
        source="jaeger-orchestration",
    )
    _reg(
        "quick_reminder",
        "Native one-shot reminders without cron math: schedule with in_minutes or at_iso, list pending, or cancel.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["schedule", "list", "cancel"]},
                "message": {"type": "string"},
                "in_minutes": {"type": "number"},
                "at_iso": {"type": "string"},
                "reminder_id": {"type": "string"},
            },
            "required": ["action"],
        },
        lambda args: self._quick_reminder_tool(args),
        read_only=False,
        source="jaeger-orchestration",
    )
    from .office_presets import authoring_capabilities

    _reg(
        "office_authoring_capabilities",
        "Discover whether Blender is installed before attempting to author Office assets. This only checks availability; it does not launch or install software.",
        {"type": "object", "properties": {}, "additionalProperties": False},
        lambda _args: authoring_capabilities(),
        read_only=True,
    )
    _reg(
        "office_preset_list",
        "Read saved Office presentation presets. For real agent roles or task rules, inspect the existing team and autonomy surfaces instead.",
        {"type": "object", "properties": {}, "additionalProperties": False},
        lambda _args: self.store.office_presets(),
        read_only=True,
    )
    _reg(
        "office_preset_draft",
        "Save a draft Office design requested in chat. This does not activate it, render it, or change actual agent behavior, tools or permissions. "
        "Use version 1, name, default_view ('2d' or '3d'), and views. Put motion and agent_motion at the top level so both render styles share them. "
        "Each view can contain theme, layout and seats. The live render style does not select a layout or simulation. "
        "For 2d layout use cols/rows/tiles and furniture [{id, asset, col, row}]. For 3d use scene, optional camera {position,target}, "
        "and placements keyed by ID with asset, position and optional rotation (radians). Use asset IDs, not paths or URLs. "
        "Map idle, queued, working, reading, thinking, waiting, resting, dreaming or meeting to supported visual clips: "
        "type-at-desk, read-at-desk, read-at-shelf, think-at-desk, rest-at-desk, stay-seated, wait-at-front, slow-walk-to-front, stand-at-desk. "
        "Connected-floor clips also include read-in-library, break-in-lounge, sleep-in-quiet-room. "
        "Use agent_motion keyed by Office roster ID for individual overrides. Offline and stopped always freeze. "
        "If asked to make new artwork, check office_authoring_capabilities and use existing approved workspace tools to author assets, including Blender when available, "
        "and export a self-contained GLB for 3D or PNG for 2D under the Gateway workspace's office-assets directory. "
        "Add assets as an object mapping logical asset IDs to filenames without directories. Report the actual artifact path separately "
        "and do not claim a new asset or draft is wired into the live view until verified.",
        {
            "type": "object",
            "properties": {"id": {"type": "string"}, "preset": {"type": "object"}},
            "required": ["id", "preset"],
            "additionalProperties": False,
        },
        self._draft_office_preset,
    )
    _reg(
        "avatar_packs",
        "Discover installed canonical avatar/v1 packs across ~/.jaeger, JaegerAvatar, and Omni V2. Read-only.",
        {"type": "object", "properties": {}},
        lambda _args: self._avatar_packs_info(),
        read_only=True,
        source="jaeger-avatar",
    )
    _reg(
        "avatar_perform",
        "Animate your live 3D VRM avatar or on-screen face right now (raise hands, wave, dance, spin, bow, clap, celebrate, heart, point, nod, shrug, or set an emotion).",
        {
            "type": "object",
            "properties": {
                "move": {
                    "type": "string",
                    "description": f"Full-body VRM move: {', '.join(AVATAR_MOVES)}",
                },
                "gesture": {
                    "type": "string",
                    "description": f"Quick upper-body/head gesture: {', '.join(AVATAR_GESTURES)}",
                },
                "emotion": {
                    "type": "string",
                    "description": f"Facial expression / mood: {', '.join(AVATAR_EMOTIONS)}",
                },
            },
        },
        lambda args: self._avatar_perform_tool(args),
        read_only=False,
        source="jaeger-avatar",
    )
    _reg(
        "get_current_time",
        "Return the exact current local date, time, day of week, and timezone on this Mac, and optionally flash a glowing LED clock overlay on your avatar's body for a few seconds.",
        {
            "type": "object",
            "properties": {
                "show_on_avatar": {
                    "type": "boolean",
                    "description": "When true (default), briefly fade in the live digital clock on the avatar's LED surface.",
                },
                "duration_ms": {
                    "type": "integer",
                    "description": "How long to display the LED clock overlay in milliseconds (default 5200).",
                },
            },
        },
        lambda args: self._get_current_time_tool(args),
        read_only=True,
        source="jaeger-cognition",
    )
    _reg(
        "avatar_hud",
        "Display a temporary glowing micro-LED HUD overlay directly on your Pill-Bot avatar's body that smoothly fades in, holds for a few seconds, and fades back to your face (kinds: clock, status, metric, timer, checkpoint).",
        {
            "type": "object",
            "properties": {
                "kind": {
                    "type": "string",
                    "enum": ["clock", "status", "metric", "timer", "checkpoint"],
                    "description": "Overlay template kind.",
                },
                "title": {
                    "type": "string",
                    "description": "Short uppercase eyebrow label (e.g. 'LOCAL TIME', 'CHECKPOINT', 'CPU').",
                },
                "value": {
                    "type": "string",
                    "description": "Primary large LED readout (for kind='clock', auto-filled with live Mac time if omitted).",
                },
                "unit": {
                    "type": "string",
                    "description": "Optional suffix/unit beside the value (e.g. 'AM', 'PM', '%', 'min').",
                },
                "detail": {
                    "type": "string",
                    "description": "Optional short subtitle below the value (e.g. 'Mon, Nov 30 · PST').",
                },
                "duration_ms": {
                    "type": "integer",
                    "description": "Total fade-in + hold + fade-out duration in ms (1500..15000, default 5200).",
                },
            },
            "required": ["kind"],
        },
        lambda args: self._avatar_hud_tool(args),
        read_only=False,
        source="jaeger-avatar",
    )
    _reg(
        "switch_character",
        "Switch the active on-screen character / companion persona (e.g. 'vita', 'default', or any saved character_id in Characters).",
        {
            "type": "object",
            "properties": {
                "character_id": {
                    "type": "string",
                    "description": "Character ID to activate, or 'default' for the owner's core companion.",
                }
            },
            "required": ["character_id"],
        },
        lambda args: self._switch_character_tool(args),
        read_only=False,
        source="jaeger-cognition",
    )
    _reg(
        "open_in_browser",
        "Open a web URL, YouTube video/soundtrack, docs page, or localhost preview either in Jaeger AI's right-sidebar browser (target='sidebar', default, with native YouTube video/audio playback) or directly in macOS system Safari (target='safari'). ALWAYS use this tool instead of `shell` (`open`/`osascript`), because `shell` runs inside macOS Seatbelt which blocks GUI app launches.",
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
                    "description": "'sidebar' (default) opens inside Jaeger AI's right-sidebar browser beside chat; 'safari' opens directly in macOS Safari; 'system' opens in the Mac's default browser.",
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
        lambda args: self._open_in_browser_tool(args),
        read_only=True,
        source="jaeger-nexus",
    )
    _reg(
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
        lambda args: self._send_chat_media_tool(args),
        read_only=False,
        source="jaeger-nexus",
    )
    _reg(
        "nexus_telemetry",
        "Inspect live NexusUI hardware workbench stations (info, snapshot, layouts) or export JP01 channels. Read-only.",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["info", "snapshot", "layouts", "jp01_channels"]},
                "station_url": {"type": "string", "default": "http://127.0.0.1:8000"},
                "allow_remote": {"type": "boolean", "default": False},
            },
            "required": ["action"],
        },
        lambda args: self._nexus_telemetry_tool(args),
        read_only=True,
        source="jaeger-hardware",
    )
    _reg(
        "nexus_control",
        "Send a fail-closed channel write or command to a NexusUI hardware station (requires E-Stop clear, allow_write=true, and free operator lock).",
        {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["write_channel", "run_command"]},
                "station_url": {"type": "string", "default": "http://127.0.0.1:8000"},
                "channel": {"type": "string"},
                "value": {},
                "command": {"type": "string"},
                "args": {"type": "object"},
                "allow_write": {"type": "boolean", "default": False},
            },
            "required": ["action"],
        },
        lambda args: self._nexus_control_tool(args),
        read_only=False,
        source="jaeger-hardware",
    )

__all__ = ['register_platform_tools']
