"""Render the bundled VRM player offline, with no browser login, microphone or screen capture."""

from __future__ import annotations

import base64
import io
import json
import math
import re
import shutil
import subprocess
import sys
import time
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from ..routes_nexus_ui import nexus_ui_dir
from .presenter import timelines

FPS = 30
MAX_SECONDS = 360
_ORIGIN = "http://127.0.0.1:17330"


def narration(hub, scenes, voice, check):
    audio = io.BytesIO()
    lengths = []
    rate = None
    engine = None
    with wave.open(audio, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        for i, shot in enumerate(scenes):
            check(f"Voicing scene {i + 1} of {len(scenes)}")
            pcm, mime, source, hz = hub.synthesize_speech(
                shot["text"], voice=voice, fmt="pcm"
            )
            if not rate:
                rate, engine = hz, source
                out.setframerate(hz)
            if (
                hz != rate
                or source != engine
                or mime != "audio/pcm"
                or len(pcm) < hz // 10
                or len(pcm) % 2
            ):
                raise ValueError(
                    "Local narration was empty or changed voices. Check your voice engine."
                )
            lengths.append(len(pcm) / (2 * rate))
            if sum(lengths) > MAX_SECONDS:
                raise ValueError(
                    "Narration exceeds six minutes. Split it into shorter episodes."
                )
            out.writeframesraw(pcm)
    return audio.getvalue(), timelines(scenes, lengths), engine


def _browser_page(browser, web, model, images):
    page = browser.new_page(
        viewport={"width": 680, "height": 800}, service_workers="block"
    )

    # No HTTP server is opened. Only the compiled player, chosen model and
    # validated stills are visible to this throwaway browser context.
    def local(route):
        address = route.request.url
        if not address.startswith(_ORIGIN + "/"):
            return route.abort()
        path = address[len(_ORIGIN) :]
        if path == "/presenter.html":
            return route.fulfill(
                path=web / "presenter.html",
                content_type="text/html",
                headers={
                    "Content-Security-Policy": "default-src 'none'; script-src 'self'; connect-src 'self' blob: data:; img-src 'self' data: blob:; style-src 'unsafe-inline'; worker-src blob:"
                },
            )
        if path == "/model.vrm":
            return route.fulfill(path=model, content_type="model/gltf-binary")
        if path in images:
            return route.fulfill(path=images[path])
        if re.fullmatch(r"/assets/[a-zA-Z0-9_.-]+\.js", path):
            return route.fulfill(
                path=web / path[1:], content_type="application/javascript"
            )
        return route.abort()

    page.route("**/*", local)
    page.route_web_socket("**/*", lambda ws: ws.close())
    page.goto(_ORIGIN + "/presenter.html")
    page.wait_for_function("() => !!window.presenter", timeout=12000)
    return page


def _frames(page, output, audio_path, seconds, check):
    count = math.ceil(seconds * FPS)
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-n",
        "-loglevel",
        "error",
        "-threads",
        "2",
        "-f",
        "image2pipe",
        "-framerate",
        str(FPS),
        "-c:v",
        "mjpeg",
        "-i",
        "pipe:0",
        "-i",
        str(audio_path),
        "-map",
        "0:v",
        "-map",
        "1:a",
        "-c:v",
        "libx264",
        "-threads",
        "4",
        "-preset",
        "fast",
        "-crf",
        "16",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-movflags",
        "+faststart",
        str(output),
    ]
    last = time.monotonic()
    peak = 0.0
    proc = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        assert proc.stdin
        for i in range(count):
            if i % 10 == 0:
                now = time.monotonic()
                report = now - last > 4 or not i
                check(f"Drawing frame {i + 1} of {count}" if report else "")
                if report:
                    last = now
            frame, jaw = page.evaluate("t=>window.drawFrame(t)", i / FPS)
            peak = max(peak, jaw)
            proc.stdin.write(base64.b64decode(frame, validate=True))
        proc.stdin.close()
        if proc.wait(timeout=90) != 0:
            raise ValueError(
                "Encoding failed. Check free disk space and FFmpeg H.264/AAC support."
            )
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()
    if peak < 0.03:
        raise ValueError("Speech did not animate the jaw. Check the narration engine.")
    return count


def verify(path, seconds, count):
    data = json.loads(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,codec_name,width,height,duration,nb_frames",
                "-of",
                "json",
                str(path),
            ],
            capture_output=True,
            check=True,
            timeout=30,
        ).stdout
    )
    streams = {item["codec_type"]: item for item in data["streams"]}
    video = streams.get("video", {})
    audio = streams.get("audio", {})
    if (
        video.get("codec_name") != "h264"
        or audio.get("codec_name") != "aac"
        or (video.get("width"), video.get("height")) != (1280, 720)
        or int(video.get("nb_frames", 0)) != count
        or any(
            abs(float(s.get("duration", 0)) - seconds) > 0.08 for s in (video, audio)
        )
    ):
        raise ValueError(
            "Export failed the audio, frame count or duration check. Retry with a shorter script."
        )


def _motion(path, seconds, check):
    """Compare optical flow in a normalized crop, never reuse reference pixels."""
    import cv2
    import numpy as np

    from .production import probe

    info = probe(path)
    if max(info["width"], info["height"]) > 4096:
        raise ValueError("Use a reference with up to 4096 pixels per side.")
    # Decode only local MP4 frames, with a bounded pipe and no external references.
    raw = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-threads",
            "2",
            "-protocol_whitelist",
            "file",
            "-f",
            "mov",
            "-i",
            str(path),
            "-an",
            "-t",
            str(min(18.5, seconds)),
            "-vf",
            "fps=4,crop='min(ih*0.49,iw*0.32)':'min(ih*0.49,iw*0.32)':iw*0.79-ow/2:ih*0.07,scale=144:144:flags=area",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "pipe:1",
        ],
        check=True,
        capture_output=True,
        timeout=60,
    ).stdout
    frames = np.frombuffer(raw, dtype=np.uint8).reshape((-1, 144, 144))
    values = []
    for previous, current in zip(frames, frames[1:]):
        check()
        flow = cv2.calcOpticalFlowFarneback(
            np.asarray(previous, dtype=np.uint8),
            np.asarray(current, dtype=np.uint8),
            np.empty((144, 144, 2), np.float32),
            0.5,
            4,
            19,
            4,
            7,
            1.5,
            0,
        )
        values.append(float(np.median(np.linalg.norm(flow, axis=2))))
    return values


def compare(reference, draft, seconds, check):
    import statistics

    ref = _motion(reference, seconds, check)
    new = _motion(draft, seconds, check)
    n = min(len(ref), len(new))
    if not n:
        raise ValueError(
            "Use a readable right-host reference video at least one second long."
        )

    def metrics(values):
        return {
            "median_px": round(statistics.median(values[:n]), 2),
            "intervals_above_2px": sum(x > 2 for x in values[:n]),
        }

    return {
        "region": "right presenter, 144px crop at 4 Hz",
        "intervals": n,
        "reference": metrics(ref),
        "draft": metrics(new),
    }


def export(host, model, name, images, reference, args, scenes, check):
    web = nexus_ui_dir()
    if not web or not (web / "presenter.html").is_file():
        raise ValueError(
            "Install the matching Jaeger WebUI with the bundled presenter renderer."
        )
    if not all(shutil.which(x) for x in ("ffmpeg", "ffprobe")):
        raise ValueError(
            "Install FFmpeg including ffprobe and H.264 encoding, then restart the Gateway."
        )
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise ValueError(
            "Install the presenter dependencies and Playwright Chromium in the Gateway environment."
        ) from exc
    if reference:
        from importlib.util import find_spec

        if not find_spec("cv2"):
            raise ValueError("Install OpenCV for reference analysis or omit reference.")
    for image in images.values():
        from PIL import Image

        with Image.open(image, formats=["PNG", "JPEG"]) as src:
            if src.width * src.height > 16000000 or image.stat().st_size > 24000000:
                raise ValueError("Use stills under 16 megapixels and 24 MB.")
    if sum(image.stat().st_size for image in images.values()) > 128 * 1024**2:
        raise ValueError("Use at most 128 MB of stills per draft.")
    hub = host.voice_session_hub
    if not hub:
        raise ValueError("Enable a local voice engine in the Gateway before rendering.")
    drafts = host.state_dir / "creator-drafts"
    if drafts.is_symlink():
        raise ValueError("Use a local creator-drafts directory.")
    drafts.mkdir(mode=0o700, exist_ok=True)
    with TemporaryDirectory(dir=drafts) as temp:
        path = Path(temp) / "render.mp4"
        sound = Path(temp) / "narration.wav"
        with sync_playwright() as pw:
            if not Path(pw.chromium.executable_path).is_file():
                raise ValueError(
                    "Run playwright install chromium in the Gateway environment."
                )
            flags = (
                ["--use-angle=metal", "--enable-gpu"]
                if sys.platform == "darwin"
                else []
            )
            browser = pw.chromium.launch(headless=True, args=flags)
            try:
                page = _browser_page(browser, web, model, images)
                demo = args.get("demo", False)
                if demo:
                    scenes = [
                        {"text": page.evaluate("window.presenter.presenterScript")}
                    ]
                voice = args.get("voice", "af_heart")
                wav, shots, engine = narration(hub, scenes, voice, check)
                seconds = shots[-1]["end"]
                sound.write_bytes(wav)
                check("Loading VRM and analyzing the narration")
                page.evaluate(
                    "options=>window.presenter.init(options)",
                    {
                        "wav": base64.b64encode(wav).decode("ascii"),
                        "scenes": shots,
                        "demo": demo,
                        "title": args.get("title"),
                    },
                )
                count = _frames(page, path, sound, seconds, check)
            finally:
                browser.close()
        check("Checking video and audio tracks")
        verify(path, seconds, count)
        receipt = {
            "ok": True,
            "status": "draft",
            "avatar": name,
            "engine": engine,
            "voice": voice,
            "duration_s": round(seconds, 3),
            "frames": count,
            "fps": FPS,
            "width": 1280,
            "height": 720,
            "scenes": len(shots),
        }
        if reference:
            receipt["motion"] = compare(reference, path, seconds, check)
        check()
        target = drafts / f"presenter-{uuid4().hex}.mp4"
        path.replace(target)
        return {**receipt, "file": target.name, "path": str(target)}
