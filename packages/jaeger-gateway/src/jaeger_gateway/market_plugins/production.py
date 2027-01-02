"""Local owner-supplied footage. No screen, microphone or camera access."""

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4


def media_path(state, folder, filename, extensions):
    root = state / folder
    if (
        root.is_symlink()
        or not isinstance(filename, str)
        or Path(filename).name != filename
        or not filename
    ):
        raise ValueError(f"Use a plain filename inside {folder}.")
    path = root / filename
    if (
        path.is_symlink()
        or path.suffix.lower() not in extensions
        or not path.is_file()
        or not 0 < path.stat().st_size <= 8 * 1024**3
    ):
        raise ValueError(
            f"Expected a regular local {'/'.join(sorted(extensions))} file up to 8 GiB in {folder}."
        )
    return path


def probe(path):
    data = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-f",
            "mov",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height:format=duration",
            "-of",
            "json",
            str(path),
        ],
        check=True,
        capture_output=True,
        timeout=20,
    )
    info = json.loads(data.stdout)
    if (
        not info.get("streams")
        or not 0 < float(info.get("format", {}).get("duration", 0)) <= 12 * 3600
    ):
        raise ValueError("Expected video with a valid duration up to 12 hours.")
    return {**info["streams"][0], "duration_s": float(info["format"]["duration"])}


def _input(path):
    return [
        "-protocol_whitelist",
        "file",
        "-f",
        {".wav": "wav", ".webm": "matroska"}.get(path.suffix.lower(), "mov"),
        "-i",
        str(path),
    ]


def _render(ctx, args, composite):
    root = ctx.state_dir
    drafts = root / "creator-drafts"
    if drafts.is_symlink():
        raise ValueError("Use a local draft directory.")
    drafts.mkdir(mode=0o700, exist_ok=True)
    cmd = ["ffmpeg", "-nostdin", "-n", "-v", "error", "-filter_complex_threads", "2"]
    with TemporaryDirectory(dir=drafts) as tmp:
        output = Path(tmp) / "render.mp4"
        if composite:
            screen = media_path(
                root,
                "creator-drafts" if args.get("draft") else "creator-footage",
                args["screen"],
                {".mov", ".mp4", ".webm"},
            )
            avatar = media_path(
                root, "creator-footage", args["avatar"], {".mov", ".mp4", ".webm"}
            )
            if screen.suffix.lower() == ".webm":
                # Browser WebM streams usually omit a duration. Remux to a seekable MP4.
                normalized = Path(tmp) / "screen.mp4"
                subprocess.run(
                    cmd
                    + _input(screen)
                    + [
                        "-c:v",
                        "libx264",
                        "-threads",
                        "2",
                        "-c:a",
                        "aac",
                        str(normalized),
                    ],
                    check=True,
                    timeout=900,
                    stderr=subprocess.DEVNULL,
                )
                screen = normalized
            size = probe(screen)
            width = max(2, int(size["width"] * 0.30) // 2 * 2)
            cmd += _input(screen) + _input(avatar)
            audio = "0:a:0?"
            if args.get("narration"):
                cmd += _input(
                    media_path(
                        root, "creator-footage", args["narration"], {".wav", ".webm"}
                    )
                )
                audio = "2:a:0"
            cmd += [
                "-filter_complex",
                f"[1:v]scale={width}:-2,format=rgba,colorkey=0x00FF00:0.28:0.12[fg];[0:v][fg]overlay=W-w-8:H-h-8:eof_action=pass[v]",
                "-map",
                "[v]",
                "-map",
                audio,
                "-t",
                str(size["duration_s"]),
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                str(output),
            ]
        else:
            from jaeger_youtube.insta360_pipeline import (
                build_videotoolbox_transcode_argv,
            )

            source = media_path(root, "creator-footage", args["source"], {".mp4"})
            size = probe(source)
            codec = "h264_videotoolbox" if args.get("hardware") else "libx264"
            argv = build_videotoolbox_transcode_argv(
                source, output, codec=codec, bitrate="12M"
            )
            cmd += _input(source) + ["-threads", "2"] + argv[argv.index("-vf") :]
        subprocess.run(cmd, check=True, timeout=1800, stderr=subprocess.DEVNULL)
        result = probe(output)
        if abs(result["duration_s"] - size["duration_s"]) > 0.5:
            raise ValueError("Unexpected render duration. Review the source tracks.")
        dest = drafts / f"review-{uuid4().hex}.mp4"
        output.replace(dest)
        return {"ok": True, "path": str(dest), "file": dest.name, **result}


def _scan(ctx):
    from jaeger_youtube.insta360_pipeline import scan_360_intake

    root = ctx.state_dir / "creator-footage"
    if root.is_symlink():
        raise ValueError("Use a local footage folder.")
    info = scan_360_intake(root).to_dict()
    for group in ("insv_files", "stitched_mp4_files"):
        info[group] = [
            Path(p).name
            for p in info[group]
            if Path(p).parent == root and not Path(p).is_symlink() and Path(p).is_file()
        ][:100]
    return {
        "ok": True,
        **info,
        "next": "Stitch raw INSV in Insta360 Studio before exporting a flat MP4.",
    }


def register_media(ctx):
    def tool(name, description, required, properties):
        def execute(args):
            try:
                if args.keys() - properties.keys() or set(required) - args.keys():
                    raise ValueError("Check the required parameters.")
                if name == "camera_intake":
                    return _scan(ctx)
                return _render(ctx, args, name == "composite_avatar")
            except (ValueError, OSError, TypeError, subprocess.SubprocessError) as exc:
                return {
                    "ok": False,
                    "error": str(exc)
                    if isinstance(exc, ValueError)
                    else "Check local clips and FFmpeg/ffprobe. For camera exports try hardware=false.",
                }

        ctx.register_tool(
            name,
            execute,
            read_only=name == "camera_intake",
            description=description,
            parameters={
                "type": "object",
                "required": required,
                "additionalProperties": False,
                "properties": properties,
            },
        )

    file = {"type": "string", "maxLength": 255}
    if ctx.plugin_id == "avatar-production":
        from .presenter import register_presenter

        register_presenter(ctx)
        tool(
            "composite_avatar",
            "Overlay a green-screen avatar on an original MP4/MOV/WebM with optional WAV/WebM narration. Use creator-footage filenames, or draft=true for a screen in creator-drafts.",
            ["screen", "avatar"],
            {
                "screen": file,
                "avatar": file,
                "narration": file,
                "draft": {"type": "boolean"},
            },
        )
    else:
        tool(
            "camera_intake",
            "List local Insta360 raw and stitched files at the top of creator-footage.",
            [],
            {},
        )
        tool(
            "camera_export",
            "Export an original stitched MP4 in creator-footage to a local review draft. Set hardware=true for Apple VideoToolbox.",
            ["source"],
            {"source": file, "hardware": {"type": "boolean"}},
        )
