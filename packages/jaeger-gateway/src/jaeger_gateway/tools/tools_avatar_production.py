"""Native tools registered exclusively by the installed Market workflow."""

from jaeger_cognition import AVATAR_EMOTIONS, AVATAR_GESTURES, AVATAR_MOVES


def register_avatar_production_tools(runtime, reg):
    reg(
        "avatar_express",
        "Update Jaeger's live on-screen 2D/3D VR Avatar emotion and state.",
        {
            "type": "object",
            "properties": {
                "emotion": {
                    "type": "string",
                    "enum": [
                        "neutral",
                        "calm",
                        "happy",
                        "warm",
                        "focused",
                        "curious",
                        "concerned",
                        "surprised",
                    ],
                },
                "state": {
                    "type": "string",
                    "enum": ["idle", "listening", "thinking", "speaking"],
                },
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
