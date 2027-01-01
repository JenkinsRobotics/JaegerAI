"""Mux an original Director cut and a separate commentary recording for review."""

import math
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from uuid import uuid4

PARAMETERS: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["episode_id", "draft", "narration"],
    "properties": {
        "episode_id": {"type": "string", "maxLength": 64},
        "draft": {
            "type": "string",
            "description": "Filename returned by cut_draft, without its folder.",
        },
        "narration": {
            "type": "string",
            "description": "Original WAV filename in creator-footage.",
        },
    },
}


def _local(folder, name):
    if not name or len(name) > 255 or Path(name).name != name or folder.is_symlink():
        raise ValueError("Use local filenames without folders.")
    path = folder / name
    if (
        path.is_symlink()
        or not path.is_file()
        or not 0 < path.stat().st_size <= 120 * 1024**2
    ):
        raise ValueError("Check both files and the 120 MiB limit per file.")
    return path


def _duration(path, stream):
    is_wav = path.suffix.lower() == ".wav"
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-f",
            "wav" if is_wav else "mov",
            "-select_streams",
            stream,
            "-show_entries",
            "format=duration" if is_wav else "stream=duration",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        check=True,
        text=True,
        timeout=10,
    )
    seconds = float(result.stdout.strip())
    if not math.isfinite(seconds) or not 0 < seconds <= 14400:
        raise ValueError("Invalid media duration.")
    return seconds


def finish_video(director, args):
    try:
        if args.keys() != PARAMETERS["properties"].keys() or not all(
            isinstance(v, str) for v in args.values()
        ):
            raise ValueError("Supply an episode ID, draft and narration.")
        episode = director.episodes.get_episode(args["episode_id"])
        if episode is None:
            raise ValueError("Episode not found.")
        if not re.fullmatch("[0-9a-f]{32}\\.mp4", args["draft"]) or not args[
            "narration"
        ].lower().endswith(".wav"):
            raise ValueError("Use a Director MP4 draft and original WAV commentary.")
        drafts = director.root / "creator-drafts"
        draft = _local(drafts, args["draft"])
        audio = _local(director.root / "creator-footage", args["narration"])
        duration = _duration(draft, "v:0")
        if _duration(audio, "a:0") > duration + 0.001:
            raise ValueError(
                "Narration exceeds the draft. Shorten the recording or extend the cut."
            )
        with tempfile.TemporaryDirectory(dir=drafts) as tmp:
            output = Path(tmp) / "review.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-protocol_whitelist",
                    "file",
                    "-f",
                    "mov",
                    "-i",
                    str(draft),
                    "-protocol_whitelist",
                    "file",
                    "-f",
                    "wav",
                    "-i",
                    str(audio),
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-map_metadata",
                    "-1",
                    "-map_chapters",
                    "-1",
                    "-c:v",
                    "copy",
                    "-af",
                    "apad",
                    "-t",
                    str(duration),
                    "-c:a",
                    "aac",
                    "-ar",
                    "48000",
                    "-b:a",
                    "192k",
                    "-movflags",
                    "+faststart",
                    str(output),
                ],
                check=True,
                capture_output=True,
                timeout=90,
            )
            if any(
                abs(_duration(output, stream) - duration) > 0.05
                for stream in ("v:0", "a:0")
            ):
                raise ValueError(
                    "Exported audio and video durations do not match the cut."
                )
            path = drafts / f"review-{uuid4().hex}.mp4"
            output.replace(path)
            try:
                asset = director.archive.add(
                    kind="video",
                    project_id=episode.episode_id,
                    source_path=str(path),
                    scene_description=episode.title,
                    tags=["edited", "owner-review"],
                )
            except Exception:
                path.unlink(missing_ok=True)
                raise
        return {
            "ok": True,
            "status": "ready_for_review",
            "path": str(path),
            "duration_s": round(duration, 3),
            "asset_id": asset.asset_id,
            "episode_id": episode.episode_id,
        }
    except (OSError, subprocess.SubprocessError):
        return {
            "ok": False,
            "error": "Cannot export. Check FFmpeg, FFprobe, the draft and WAV recording.",
        }
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
