"""Bounded, public YouTube reference clips. A capture is not an observation."""

import json
import math
import tempfile
from pathlib import Path

from .research import _run_cmd, extract_video_id

PARAMETERS = {
    "type": "object",
    "additionalProperties": False,
    "required": ["source"],
    "properties": {
        "source": {
            "type": "string",
            "maxLength": 512,
            "description": "Public YouTube URL or ID.",
        },
        "start_s": {
            "type": "integer",
            "minimum": 0,
            "maximum": 604800,
            "description": "Whole seconds into the original video.",
        },
    },
}


def _probe(path):
    if (
        path.is_symlink()
        or not path.is_file()
        or not 0 < path.stat().st_size <= 120 * 1024**2
    ):
        raise ValueError("Missing, unsafe or oversized clip.")
    raw = _run_cmd(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-f",
            "mov",
            "-show_entries",
            "stream=codec_type,duration,height",
            "-of",
            "json",
            str(path),
        ],
        stage="Check reference tracks",
        timeout=10,
    )
    tracks = {stream["codec_type"]: stream for stream in json.loads(raw)["streams"]}
    if not {"audio", "video"} <= tracks.keys() or tracks["video"]["height"] > 480:
        raise ValueError("A clip with audio and video up to 480p is required.")
    seconds = [float(tracks[k]["duration"]) for k in ("video", "audio")]
    if (
        any(not math.isfinite(v) or not 0.04 <= v <= 12.25 for v in seconds)
        or abs(seconds[0] - seconds[1]) > 0.25
    ):
        raise ValueError("Mismatched or invalid clip duration.")
    return round(min(seconds), 3)


def capture_window(root: Path, args):
    source = args.get("source")
    start = args.get("start_s", 0)
    vid = (
        extract_video_id(source)
        if isinstance(source, str) and len(source) <= 512
        else ""
    )
    if (
        not vid
        or type(start) is not int
        or not 0 <= start <= 604800
        or args.keys() - {"source", "start_s"}
    ):
        return {
            "ok": False,
            "error": "Supply a YouTube URL or ID and a nonnegative whole-second offset.",
        }
    intake = root / "video-intake"
    path = intake / f"{vid}-{start}-{start + 12}.mp4"
    try:
        if intake.is_symlink() or path.is_symlink():
            raise ValueError("Use a local intake folder and file.")
        intake.mkdir(mode=0o700, exist_ok=True)
        if path.exists():
            duration = _probe(path)
        else:
            with tempfile.TemporaryDirectory(dir=intake) as scratch:
                staged = Path(scratch) / "clip.mp4"
                isolated = (
                    root / "plugins" / "youtube-director" / ".venv" / "bin" / "yt-dlp"
                )
                _run_cmd(
                    [
                        str(isolated) if isolated.is_file() else "yt-dlp",
                        "--ignore-config",
                        "--no-plugin-dirs",
                        "--no-playlist",
                        "--no-progress",
                        "--no-warnings",
                        "--socket-timeout",
                        "10",
                        "--retries",
                        "1",
                        "--max-filesize",
                        "120M",
                        "--download-sections",
                        f"*{start}-{start + 12}",
                        "--force-keyframes-at-cuts",
                        "-f",
                        "b[height<=480][ext=mp4]/bv[height<=480][ext=mp4]+ba[ext=m4a]",
                        "--merge-output-format",
                        "mp4",
                        "-o",
                        str(staged),
                        f"https://www.youtube.com/watch?v={vid}",
                    ],
                    stage="YouTube window capture",
                    timeout=90,
                )
                duration = _probe(staged)
                staged.replace(path)
        return {
            "ok": True,
            "status": "captured",
            "source": path.name,
            "video_id": vid,
            "reference_start_s": start,
            "clip_duration_s": duration,
            "next": "Call study_video with the returned filename and start_s 0. Timestamps are clip-relative. Only this window was captured.",
        }
    except (RuntimeError, OSError, ValueError, TypeError, KeyError) as exc:
        return {
            "ok": False,
            "error": str(exc)[:240],
            "hint": "Check current yt-dlp, FFmpeg and public access or supply an authorized local file.",
        }
