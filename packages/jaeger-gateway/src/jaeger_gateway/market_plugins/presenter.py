"""Local script-to-video tool owned by Avatar Production Studio."""

from __future__ import annotations

import logging
import re
import threading
from pathlib import Path
from typing import Any

from jaeger_cognition import AVATAR_EMOTIONS, AVATAR_GESTURES, AVATAR_MOVES
from jaeger_tools.registry import tool_checkpoint

from .production import media_path

_LOG = logging.getLogger(__name__)
_SLOT = threading.Lock()
_VISUALS = ("studio", "robot", "orbit", "signal")
_SCENE: dict[str, dict[str, Any]] = {
    "text": {"type": "string", "maxLength": 360},
    "headline": {"type": "string", "maxLength": 64},
    "emotion": {"type": "string", "enum": list(AVATAR_EMOTIONS)},
    "gesture": {"type": "string", "enum": list(AVATAR_GESTURES)},
    "move": {"type": "string", "enum": list(AVATAR_MOVES)},
    "visual": {"type": "string", "enum": list(_VISUALS)},
    "image": {
        "type": "string",
        "description": "PNG/JPG basename in generated-images or creator-footage.",
    },
}
_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "properties": {
        "script": {
            "type": "string",
            "maxLength": 6000,
            "description": "Original spoken narration. Automatic scene direction.",
        },
        "scenes": {
            "type": "array",
            "maxItems": 100,
            "items": {
                "type": "object",
                "required": ["text"],
                "properties": _SCENE,
                "additionalProperties": False,
            },
        },
        "demo": {
            "type": "boolean",
            "description": "Only for replaying the original robot sorting rehearsal.",
        },
        "title": {"type": "string", "maxLength": 56},
        "avatar": {
            "type": "string",
            "description": "Local VRM filename, pack ID or asset ID. Omit for automatic library selection.",
        },
        "voice": {
            "type": "string",
            "description": "Local voice ID, defaults to af_heart.",
        },
        "reference": {
            "type": "string",
            "description": "Optional local MP4 basename in video-intake or creator-footage to compare motion of a right-side host.",
        },
    },
}


def _plain(value, limit, field):
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or "\x00" in value
    ):
        raise ValueError(f"Use a nonempty {field} up to {limit} characters.")
    return " ".join(value.split())


def _split(script):
    for phrase in re.split(r"(?<=[.!?])\s+|\n+", script.strip()):
        words = phrase.split()
        while words:
            n = min(18, len(words))
            while n > 1 and len(" ".join(words[:n])) > 180:
                n -= 1
            yield {"text": " ".join(words[:n])}
            words = words[n:]


def _direct(text, i):
    lower = text.lower()
    if "?" in text:
        return "thinking", "tilt"
    if re.search(r"\b(missed|oops|unexpected|surprise|wrong|failed)\b", lower):
        return "surprised", "gasp"
    if re.search(r"\b(sad|tragic|loss|unfortunately|danger|warning)\b", lower):
        return "sad", "sigh"
    if re.search(r"\b(why|how|consider|imagine|think)\b", lower):
        return "thinking", "think"
    if not i:
        return "joy", "wave"
    if "!" in text:
        return "excited", "bounce"
    return (
        ("neutral", "nod"),
        ("thinking", "tilt"),
        ("joy", "nod"),
        ("neutral", None),
    )[i % 4]


def plan(args):
    if (
        args.keys() - _SCHEMA["properties"].keys()
        or type(args.get("demo", False)) is not bool
    ):
        raise ValueError("Check render_presenter parameters.")
    if sum(("script" in args, "scenes" in args, args.get("demo", False))) != 1:
        raise ValueError("Supply exactly one of script, scenes or demo=true.")
    for key, limit in (
        ("avatar", 128),
        ("voice", 48),
        ("title", 56),
        ("reference", 255),
    ):
        if key in args:
            value = _plain(args[key], limit, key)
            if key != "title" and (
                value in (".", "..") or "/" in value or "\\" in value
            ):
                raise ValueError(f"Expected a local {key} name without a path.")
    if not re.fullmatch("[A-Za-z0-9_-]{1,48}", args.get("voice", "af_heart")):
        raise ValueError("Use a local voice ID.")
    if args.get("demo"):
        return []
    if "script" in args:
        _plain(args["script"], 6000, "script")
        rows = list(_split(args["script"]))
    else:
        rows = args["scenes"]
    if not isinstance(rows, list) or not 1 <= len(rows) <= 100:
        raise ValueError("Provide 1 to 100 scenes.")
    result: list[dict[str, Any]] = []
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or row.keys() - _SCENE.keys():
            raise ValueError(
                "Use scene objects containing text and optional acting or visual cues."
            )
        # A presenter may call pointing a gesture. Use the same rig vocabulary
        # as avatar_perform while preserving explicit, non-conflicting cues.
        row = dict(row)
        if row.get("gesture") in AVATAR_MOVES and "move" not in row:
            row["move"] = row.pop("gesture")
        if row.get("move") in AVATAR_GESTURES and "gesture" not in row:
            row["gesture"] = row.pop("move")
        text = _plain(row.get("text"), 360, "scene text")
        emotion, gesture = _direct(text, i)
        for key, spec in _SCENE.items():
            if key in row and "enum" in spec and row[key] not in spec["enum"]:
                raise ValueError(f"Choose {key} from {', '.join(spec['enum'])}.")
        if "image" in row:
            image = _plain(row["image"], 255, "image")
            if (
                Path(image).name != image
                or Path(image).suffix.lower() not in {".png", ".jpg", ".jpeg"}
                or "\\" in image
            ):
                raise ValueError("Use a PNG or JPG basename.")
        if "move" in row:
            gesture = None
        headline = (
            _plain(row["headline"], 64, "headline")
            if "headline" in row
            else (text if len(text) <= 60 else (text[:56].rsplit(" ", 1)[0] + "…"))
        )
        visual = (
            "robot"
            if re.search(r"\b(robot|robots|robotics|claw|gripper)\b", text, re.I)
            else ("orbit", "signal", "studio")[i % 3]
        )
        result.append(
            {
                "emotion": emotion,
                "gesture": gesture,
                "visual": visual,
                **row,
                "text": text,
                "headline": headline,
            }
        )
    if sum(len(x["text"]) for x in result) > 6000:
        raise ValueError("Keep total narration within 6000 characters.")
    return result


def timelines(scenes, durations):
    cursor = 0.0
    result = []
    for scene, length in zip(scenes, durations, strict=True):
        result.append({**scene, "start": cursor, "end": cursor + length})
        cursor += length
    return result


def _model(host, requested):
    root = host.state_dir / "avatars"
    if root.is_symlink() or (root / "assets").is_symlink():
        raise ValueError("Use a local avatar library.")
    assets = sorted(
        host.avatars.list_assets(),
        key=lambda x: (
            (x.get("meta") or {}).get("allowedUserName") != "Everyone",
            x["sha256"],
        ),
    )
    for rec in assets:
        name = rec["name"]
        sha = rec["sha256"]
        if not name.lower().endswith(".vrm") or not re.fullmatch("[0-9a-f]{64}", sha):
            continue
        if requested and requested.casefold() not in {
            name.casefold(),
            name[:-4].casefold(),
            sha,
        }:
            continue
        path = root / "assets" / (sha + ".vrm")
        if (
            path.is_file()
            and not path.is_symlink()
            and 0 < path.stat().st_size <= 128 * 1024**2
        ):
            return path, name
    if requested and re.fullmatch("[A-Za-z0-9_-]+", requested):
        path = root / "packs" / requested / "sources/local/model.vrm"
        if (
            path.resolve() == path
            and path.is_file()
            and 0 < path.stat().st_size <= 128 * 1024**2
        ):
            return path, requested
    raise ValueError(
        "Add a local VRM to the avatar library or choose a valid VRM asset name."
    )


def _input_file(root, folders, filename, extensions):
    for folder in folders:
        try:
            return media_path(root, folder, filename, extensions)
        except ValueError:
            _LOG.debug("No accepted presenter input in this media folder")
            continue
    raise ValueError(
        f"Choose a local file in {' or '.join(folders)} with a supported extension."
    )


def _run(ctx, args):
    scenes = plan(args)
    pack = ctx.services.get("workflow")
    host = getattr(pack, "host", None)
    if not host:
        raise ValueError("Enable Avatar Production Studio in the full Gateway.")

    def check(message=""):
        tool_checkpoint(message)
        if (
            pack.host is not host
            or host.plugin_runtime.service(ctx.plugin_id, "workflow") is not pack
        ):
            raise InterruptedError("Avatar Production Studio was disabled.")
        if getattr(getattr(host, "estop_latch", None), "engaged", False):
            raise InterruptedError("The Gateway emergency stop is active.")

    check()
    model, name = _model(host, args.get("avatar"))
    images = {}
    for i, scene in enumerate(scenes):
        if image := scene.pop("image", None):
            key = f"/slide-{i}"
            images[key] = _input_file(
                ctx.state_dir,
                ("generated-images", "creator-footage"),
                image,
                {".png", ".jpg", ".jpeg"},
            )
            scene["image"] = key
    reference = (
        _input_file(
            ctx.state_dir,
            ("video-intake", "creator-footage"),
            args["reference"],
            {".mp4"},
        )
        if "reference" in args
        else None
    )
    if not _SLOT.acquire(blocking=False):
        raise ValueError(
            "A presenter render is active. Wait for its receipt before retrying."
        )
    try:
        from .presenter_render import export

        return export(host, model, name, images, reference, args, scenes, check)
    finally:
        _SLOT.release()


def register_presenter(ctx):
    def execute(args):
        try:
            return _run(ctx, args)
        except (ValueError, InterruptedError) as exc:
            return {
                "ok": False,
                "error": "presenter_unavailable",
                "hint": str(exc)[:350],
            }
        except Exception:
            _LOG.exception("Presenter export failed")
            return {
                "ok": False,
                "error": "render_failed",
                "hint": "Check your VRM, local speech engine, free disk space and Playwright Chromium, then retry.",
            }

    ctx.register_tool(
        "render_presenter",
        execute,
        read_only=False,
        parameters=_SCHEMA,
        description="Make a complete local 720p MP4 draft from an original script or directed scenes. Includes voice, VRM acting, lip sync, animated visuals and captions. Use demo=true only to reproduce the robot rehearsal. Return the verified draft path for review. Never publishes.",
    )
