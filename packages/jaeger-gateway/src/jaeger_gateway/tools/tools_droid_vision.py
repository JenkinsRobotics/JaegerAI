"""Droid, Live Vision, Avatar, JP01 & NexusUI hardware domain tool pack."""

from __future__ import annotations

from typing import Any

from jaeger_cognition import AVATAR_EMOTIONS, AVATAR_GESTURES, AVATAR_MOVES

from ..runtime_modules.vision_camera_service import capture_droid_frame
from . import ToolRegFn


def register_droid_vision_tools(runtime: Any, reg: ToolRegFn) -> None:
    reg(
        "droid_devices",
        "Inspect connected host Droid Mode peripherals (gimbal camera like Insta360 Link 2, microphones, speakers).",
        {"type": "object", "properties": {"refresh": {"type": "boolean", "default": True}}},
        lambda args: runtime.droid.refresh_devices() if args.get("refresh", True) else runtime.droid.observe()["devices"],
        read_only=True,
        source="jaeger-droid",
    )
    reg(
        "droid_look",
        "Describe visible objects in the latest Droid live-camera frame using local vision. "
        "Use when the owner asks what is visible or what an object in view is.",
        {"type": "object", "properties": {"question": {"type": "string"}}},
        lambda args: runtime._look_at_droid(str(args.get("question") or "")),
        read_only=True,
        source="jaeger-droid",
    )
    reg(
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
        lambda args: runtime._droid_act(str(args["action"]), args),
        read_only=False,
        source="jaeger-droid",
    )
    reg(
        "identify_room_people",
        "Scan the live Droid camera frame right now to count how many people are in the room, identify any known people "
        "by face from local memory, and report unrecognized faces with their positions (left/center/right).",
        {
            "type": "object",
            "properties": {
                "center_on_primary": {"type": "boolean", "default": False},
            },
        },
        lambda args: runtime._identify_room_people(center_on_primary=bool(args.get("center_on_primary", False))),
        read_only=True,
        source="jaeger-droid",
    )
    reg(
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
        lambda args: runtime._remember_person(
            name=str(args.get("name") or ""),
            role=str(args.get("role") or "friend"),
            notes=str(args.get("notes") or ""),
            position=str(args.get("position") or "auto"),
            face_slot=int(args["face_slot"]) if args.get("face_slot") is not None else None,
        ),
        read_only=False,
        source="jaeger-droid",
    )
    reg(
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
        lambda args: runtime._save_operator_calibration(args),
        read_only=False,
        source="jaeger-cognition",
    )
    reg(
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
        lambda args: runtime._inspect_saved_image(
            path=str(args["path"]),
            prompt=str(args.get("prompt") or "Describe what you see accurately."),
        ),
        read_only=True,
        source="jaeger-vision",
    )
    reg(
        "droid_capture",
        "Capture a single live frame from the connected host camera into the bounded RollingFrameBuffer and WorldModel.",
        {
            "type": "object",
            "properties": {
                "device_index": {"type": "string", "default": "0"},
                "summary": {"type": "string", "default": ""},
            },
        },
        lambda args: capture_droid_frame(
            runtime,
            device_index=str(args.get("device_index") or "0"),
            summary=str(args.get("summary") or ""),
        ),
        read_only=True,
        source="jaeger-droid",
    )
    reg(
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
        lambda args: runtime._live_vision_start(
            device_index=str(args.get("device_index") or "0"),
            poll_interval_s=float(args.get("poll_interval_s") or 1.0),
            min_scene_gap_s=float(args.get("min_scene_gap_s") or 2.0),
        ),
        read_only=False,
        source="jaeger-vision",
    )
    reg(
        "live_vision_stop",
        "Stop the real-time live camera reasoning loop and report final stats.",
        {"type": "object", "properties": {"reason": {"type": "string", "default": "owner_request"}}},
        lambda args: runtime._live_vision_stop(reason=str(args.get("reason") or "owner_request")),
        read_only=False,
        source="jaeger-vision",
    )
    reg(
        "live_vision_status",
        "Report live camera reasoning loop status: running state, frames seen, labels emitted, "
        "errors, last label, and buffer stats.",
        {"type": "object", "properties": {}},
        lambda args: runtime.live_vision.status(),
        read_only=True,
        source="jaeger-vision",
    )
    reg(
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
        lambda args: runtime._express_avatar(
            emotion=args.get("emotion"),
            state=args.get("state"),
            intensity=args.get("intensity"),
        ),
        read_only=False,
        source="jaeger-avatar",
    )
    reg(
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
        lambda args: runtime.jp01.act(str(args["action"]), args),
        read_only=False,
        source="jaeger-hardware",
    )
    reg(
        "avatar_packs",
        "Discover installed canonical avatar/v1 packs across ~/.jaeger, JaegerAvatar, and Omni V2. Read-only.",
        {"type": "object", "properties": {}},
        lambda _args: runtime._avatar_packs_info(),
        read_only=True,
        source="jaeger-avatar",
    )
    reg(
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
        lambda args: runtime._avatar_perform_tool(args),
        read_only=False,
        source="jaeger-avatar",
    )
    reg(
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
        lambda args: runtime._avatar_hud_tool(args),
        read_only=False,
        source="jaeger-avatar",
    )
    reg(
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
        lambda args: runtime._switch_character_tool(args),
        read_only=False,
        source="jaeger-cognition",
    )
    reg(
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
        lambda args: runtime._nexus_telemetry_tool(args),
        read_only=True,
        source="jaeger-hardware",
    )
    reg(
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
        lambda args: runtime._nexus_control_tool(args),
        read_only=False,
        source="jaeger-hardware",
    )
