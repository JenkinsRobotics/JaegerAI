"""Native Pillow 72x72 OLED tile renderers for Elgato Stream Deck V2 keys."""

from __future__ import annotations

import functools
import logging
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from .streamdeck_protocol import KEY_PX, image_to_v2_jpeg

logger = logging.getLogger(__name__)

# ── Native Pillow OLED Tile Renderer (72x72 crisp high-contrast tiles) ──────────

@functools.lru_cache(maxsize=32)
def _font(size: int, *, bold: bool = False):
    from PIL import ImageFont

    candidates = (
        ("/System/Library/Fonts/SFNS.ttf", "/System/Library/Fonts/Helvetica.ttc")
        if bold
        else ("/System/Library/Fonts/SFNS.ttf", "/System/Library/Fonts/Helvetica.ttc")
    )
    for path in candidates:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except OSError:
                logger.debug("Font candidate %s failed to load", path, exc_info=True)
                continue
    return ImageFont.load_default()


def _draw_centered(draw: Any, xy: tuple[int, int], text: str, font: Any, fill: tuple[int, int, int]) -> None:
    bbox = draw.textbbox((0, 0), text, font=font)
    w = bbox[2] - bbox[0]
    h = bbox[3] - bbox[1]
    draw.text((xy[0] - w // 2, xy[1] - h // 2), text, font=font, fill=fill)


def _hex_rgb(code: str) -> tuple[int, int, int]:
    c = code.lstrip("#")
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16))


def _render_simple_tile(
    top: str,
    main: str,
    sub: str,
    accent: str,
    *,
    active: bool = False,
    flash: bool = False,
) -> bytes:
    from PIL import Image, ImageDraw

    bg = (16, 27, 36) if active else (11, 14, 20)
    border = (239, 68, 68) if flash else (_hex_rgb(accent) if active else (35, 42, 54))
    acc = _hex_rgb(accent)
    img = Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, KEY_PX - 3, KEY_PX - 3), radius=10, fill=bg, outline=border, width=2 if (active or flash) else 1)
    d.ellipse((8, 8, 14, 14), fill=acc if active else (71, 85, 105))
    d.text((20, 7), top[:8], font=_font(9, bold=True), fill=acc if active else (100, 116, 139))
    _draw_centered(d, (36, 37), main[:7], _font(14, bold=True), (248, 250, 252))
    _draw_centered(d, (36, 56), sub[:10], _font(9), (226, 232, 240) if active else (148, 163, 184))
    return image_to_v2_jpeg(img)


def _render_wake_tile(state: dict[str, Any], frame: int) -> bytes:
    from PIL import Image, ImageDraw

    awake = bool(state.get("droid_awake"))
    quiet = (not awake) and bool(state.get("quiet_hours")) and (not state.get("deck_wallpaper_visible"))
    thinking = bool((state.get("resources") or {}).get("thinking"))
    speaking = bool(state.get("speaking"))
    unit = str(state.get("unit_id") or state.get("ai_name") or "JAEGER")[:8]
    accent_hex = "#38bdf8" if speaking else "#a855f7" if thinking else "#10b981" if awake else "#334155" if quiet else "#38bdf8"
    acc = _hex_rgb(accent_hex)
    bg = (10, 25, 26) if awake else (0, 0, 0) if quiet else (8, 14, 22)
    border = acc if awake else ((17, 24, 39) if quiet else (30, 58, 95))

    img = Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, KEY_PX - 3, KEY_PX - 3), radius=10, fill=bg, outline=border, width=2 if awake else 1)
    _draw_centered(d, (36, 11), unit, _font(9, bold=True), acc)
    phase = frame * (0.38 if speaking else 0.30 if thinking else 0.22 if awake else 0.18)
    pulse = int(round((12.5 if awake else 10.5) + math.sin(phase) * (3.2 if speaking else 2.2 if awake else 1.5)))
    if quiet:
        pulse = 9
    d.ellipse((36 - 17, 34 - 17, 36 + 17, 34 + 17), outline=(26, 36, 52), width=2)
    if awake or thinking or speaking:
        start_a = int((frame * (18 if thinking or speaking else 10)) % 360)
        d.arc((36 - 17, 34 - 17, 36 + 17, 34 + 17), start=start_a, end=start_a + 115, fill=acc, width=2)
        opp_a = (start_a + 180) % 360
        d.arc((36 - 17, 34 - 17, 36 + 17, 34 + 17), start=opp_a, end=opp_a + 45, fill=acc, width=1)
    elif not quiet:
        # Subtle breathing orbital glint even while idle/sleeping
        start_a = int((frame * 8) % 360)
        d.arc((36 - 16, 34 - 16, 36 + 16, 34 + 16), start=start_a, end=start_a + 65, fill=acc, width=1)
    d.ellipse((36 - pulse, 34 - pulse, 36 + pulse, 34 + pulse), outline=acc, width=2)
    core_r = 5 if speaking and (frame % 4) < 2 else 4
    d.ellipse((36 - core_r, 34 - core_r, 36 + core_r, 34 + core_r), fill=acc)
    label = "SPEAK" if speaking else "THINK" if thinking else "AWAKE" if awake else "DND" if quiet else "WAKE"
    _draw_centered(d, (36, 60), label, _font(11, bold=True), (100, 116, 139) if quiet else (248, 250, 252))
    return image_to_v2_jpeg(img, quality=85)


def _render_mic_tile(state: dict[str, Any], frame: int) -> bytes:
    from PIL import Image, ImageDraw

    on = bool(state.get("host_duplex_running"))
    vad = str(state.get("vad_state") or "off")
    speaking = bool(state.get("speaking"))
    rms = min(1.0, float(state.get("mic_rms") or 0.0) * 18.0)
    accent_hex = "#10b981" if speaking else "#f59e0b" if vad == "hearing" else "#06b6d4" if on else "#475569"
    acc = _hex_rgb(accent_hex)
    peak_col = (248, 250, 252)
    img = Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, KEY_PX - 3, KEY_PX - 3), radius=10, fill=(8, 24, 34) if on else (11, 14, 20), outline=acc if on else (35, 42, 54), width=2 if on else 1)
    _draw_centered(d, (36, 11), "MIC AEC" if on else "MIC OFF", _font(9, bold=True), acc)
    for i in range(5):
        h = 5
        if on:
            wave = 0.5 + 0.5 * math.sin(frame * 0.45 + i * 1.15)
            wave2 = 0.5 + 0.5 * math.cos(frame * 0.27 - i * 0.8)
            energy = (
                (0.50 + 0.50 * wave)
                if speaking
                else max(0.32, min(1.0, rms * 0.85 + 0.32 * wave))
                if vad == "hearing"
                else (0.14 + 0.20 * (0.6 * wave + 0.4 * wave2))
            )
            h = max(5, int(5 + energy * 26))
        x = 14 + i * 10
        y0 = 36 - h // 2
        d.rounded_rectangle((x, y0, x + 6, y0 + h), radius=2, fill=acc)
        if on and h >= 14:
            d.rectangle((x, max(19, y0 - 3), x + 6, max(20, y0 - 2)), fill=peak_col)
    sub = "OUT" if speaking else "HEARING" if vad == "hearing" else "LISTEN" if on else "MUTED"
    _draw_centered(d, (36, 60), sub, _font(10, bold=True), (248, 250, 252))
    return image_to_v2_jpeg(img, quality=85)


def _render_camera_tile(state: dict[str, Any], frame: int, *, mode: str = "cam") -> bytes:
    from PIL import Image, ImageDraw

    if mode == "vision":
        on = bool(state.get("live_vision_running"))
        top = "VISION"
        sub = f"{state.get('objects_count', 0)} OBJ" if on else "OFF"
        acc = _hex_rgb("#a855f7" if on else "#475569")
        bg = (22, 14, 34) if on else (11, 14, 20)
    else:
        on = bool(state.get("camera_awake"))
        top = "LINK 2"
        sub = f"{state.get('faces_count', 0)}F {state.get('objects_count', 0)}O" if on else "PARKED"
        acc = _hex_rgb("#22c55e" if on else "#475569")
        bg = (10, 26, 20) if on else (11, 14, 20)

    img = Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, KEY_PX - 3, KEY_PX - 3), radius=10, fill=bg, outline=acc if on else (35, 42, 54), width=2 if on else 1)
    _draw_centered(d, (36, 11), top, _font(9, bold=True), acc)

    # Viewfinder frame + live scanning laser sweep when active
    x0, y0, x1, y1 = 16, 21, 56, 48
    corner = 6
    col_frame = acc if on else (60, 72, 90)
    for (cx, cy, dx, dy) in ((x0, y0, corner, corner), (x1, y0, -corner, corner), (x0, y1, corner, -corner), (x1, y1, -corner, -corner)):
        d.line((cx, cy, cx + dx, cy), fill=col_frame, width=2)
        d.line((cx, cy, cx, cy + dy), fill=col_frame, width=2)

    if on:
        # Smooth triangle-wave laser scan across viewfinder
        span = (y1 - y0) - 4
        t = (frame % 24) / 12.0
        pos = t if t <= 1.0 else 2.0 - t
        scan_y = int(y0 + 2 + pos * span)
        d.line((x0 + 3, scan_y, x1 - 3, scan_y), fill=acc, width=2)
        # Blinking REC/LIVE dot
        if (frame % 16) < 11:
            d.ellipse((50, 23, 54, 27), fill=(239, 68, 68) if mode == "cam" else (216, 180, 254))
    else:
        _draw_centered(d, (36, 35), "VISION" if mode == "vision" else "CAM", _font(11, bold=True), (148, 163, 184))

    _draw_centered(d, (36, 60), sub[:10], _font(10, bold=True), (248, 250, 252) if on else (148, 163, 184))
    return image_to_v2_jpeg(img, quality=85)


def _render_track_tile(state: dict[str, Any], frame: int) -> bytes:
    from PIL import Image, ImageDraw

    on = bool(state.get("tracking"))
    pose = state.get("pose") or {}
    pan = max(-60.0, min(60.0, float(pose.get("pan_deg") or 0.0)))
    tilt = max(-45.0, min(45.0, float(pose.get("tilt_deg") or 0.0)))
    acc = _hex_rgb("#14b8a6" if on else "#475569")
    img = Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, KEY_PX - 3, KEY_PX - 3), radius=10, fill=(10, 26, 28) if on else (11, 14, 20), outline=acc if on else (35, 42, 54), width=2 if on else 1)
    _draw_centered(d, (36, 11), "GIMBAL", _font(9, bold=True), acc)
    # Radar circle + live pan/tilt crosshair dot
    d.ellipse((20, 19, 52, 51), outline=(30, 46, 56), width=1)
    d.line((36, 19, 36, 51), fill=(25, 38, 46), width=1)
    d.line((20, 35, 52, 35), fill=(25, 38, 46), width=1)
    if on:
        cx = int(36 + (pan / 60.0) * 12 + math.sin(frame * 0.25) * 1.2)
        cy = int(35 - (tilt / 45.0) * 12)
        d.ellipse((cx - 5, cy - 5, cx + 5, cy + 5), outline=acc, width=2)
        d.ellipse((cx - 2, cy - 2, cx + 2, cy + 2), fill=(248, 250, 252))
    else:
        d.ellipse((34, 33, 38, 37), fill=(100, 116, 139))
    _draw_centered(d, (36, 60), "LOCKED" if on else "TRACK", _font(10, bold=True), (248, 250, 252) if on else (148, 163, 184))
    return image_to_v2_jpeg(img, quality=85)


def _render_autonomy_tile(state: dict[str, Any], frame: int) -> bytes:
    from PIL import Image, ImageDraw

    auto = state.get("autonomy") if isinstance(state.get("autonomy"), dict) else {}
    score = max(0, min(100, int(auto.get("score") or 0)))
    level = int(auto.get("level") or 0)
    label = str(auto.get("label") or ("IDLE" if level >= 4 else "COPILOT" if level == 3 else "ASSIST" if level == 2 else "PASSIVE" if level == 1 else "STANDBY")).upper()[:8]
    accent_hex = (
        "#ef4444" if state.get("estop_latched")
        else "#f59e0b" if level >= 4
        else "#a855f7" if level == 3
        else "#10b981" if level == 2
        else "#38bdf8" if level == 1
        else "#64748b"
    )
    acc = _hex_rgb(accent_hex)
    img = Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0))
    d = ImageDraw.Draw(img)
    bg = (max(8, acc[0] // 8), max(10, acc[1] // 8), max(14, acc[2] // 8))
    d.rounded_rectangle((2, 2, KEY_PX - 3, KEY_PX - 3), radius=10, fill=bg, outline=acc, width=2 if score > 0 else 1)
    _draw_centered(d, (36, 11), f"AUTO L{level}", _font(9, bold=True), acc)
    d.ellipse((19, 18, 53, 52), outline=(30, 41, 59), width=4)
    if score > 0:
        d.arc((19, 18, 53, 52), start=-90, end=-90 + int(3.6 * score), fill=acc, width=4)
    if level >= 3 and (frame % 16) < 8:
        d.ellipse((34, 15, 38, 19), fill=acc)
    _draw_centered(d, (36, 35), str(score), _font(13, bold=True), (248, 250, 252))
    _draw_centered(d, (36, 61), label, _font(9, bold=True), (226, 232, 240))
    return image_to_v2_jpeg(img, quality=85)


def _render_approvals_tile(state: dict[str, Any], frame: int) -> bytes:
    from PIL import Image, ImageDraw

    ap = state.get("approvals") if isinstance(state.get("approvals"), dict) else {}
    pending = int(ap.get("pending_count") or 0)
    flash = pending > 0 and (frame % 6) < 3
    acc = _hex_rgb("#f59e0b" if pending > 0 else "#475569")
    bg = (52, 30, 6) if flash else ((30, 18, 6) if pending > 0 else (11, 14, 20))
    img = Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, KEY_PX - 3, KEY_PX - 3), radius=10, fill=bg, outline=acc if pending > 0 else (35, 42, 54), width=2 if pending > 0 else 1)
    _draw_centered(d, (36, 11), "APPROVE" if pending > 0 else "GATE", _font(9, bold=True), acc)
    _draw_centered(d, (36, 35), f"{pending} PEND" if pending > 0 else "CLEAR", _font(13 if pending > 0 else 12, bold=True), (255, 255, 255) if pending > 0 else (148, 163, 184))
    _draw_centered(d, (36, 60), "TAP OK" if pending > 0 else "0 PEND", _font(9, bold=True), (253, 224, 71) if pending > 0 else (100, 116, 139))
    return image_to_v2_jpeg(img, quality=85)


def _render_eyes_tile(state: dict[str, Any], frame: int) -> bytes:
    from PIL import Image, ImageDraw

    cam_on = bool(state.get("camera_awake"))
    tracking = bool(state.get("tracking")) and cam_on
    mode_lbl = "TRACK" if tracking else "FIXED" if cam_on else "PARKED"
    acc = _hex_rgb("#10b981" if tracking else "#38bdf8" if cam_on else "#475569")
    bg = (8, 28, 22) if tracking else (8, 22, 34) if cam_on else (11, 14, 20)
    img = Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, KEY_PX - 3, KEY_PX - 3), radius=10, fill=bg, outline=acc if cam_on else (35, 42, 54), width=2 if cam_on else 1)
    _draw_centered(d, (36, 11), "EYES", _font(9, bold=True), acc)
    # Eye almond + moving iris when tracking, steady when fixed, closed lid when parked
    if cam_on:
        d.ellipse((14, 23, 58, 47), outline=acc, width=2)
        pose = state.get("pose") or {}
        pan = max(-50.0, min(50.0, float(pose.get("pan_deg") or 0.0)))
        dx = int((pan / 50.0) * 8 + (math.sin(frame * 0.3) * 1.5 if tracking else 0.0))
        d.ellipse((30 + dx, 29, 42 + dx, 41), outline=acc, width=2)
        d.ellipse((34 + dx, 33, 38 + dx, 37), fill=(248, 250, 252))
    else:
        d.arc((16, 26, 56, 44), start=15, end=165, fill=(100, 116, 139), width=2)
    _draw_centered(d, (36, 60), mode_lbl, _font(10, bold=True), (248, 250, 252) if cam_on else (148, 163, 184))
    return image_to_v2_jpeg(img, quality=85)


def _render_screen_tile(state: dict[str, Any]) -> bytes:
    from PIL import Image, ImageDraw

    inp = state.get("inputs") if isinstance(state.get("inputs"), dict) else {}
    sc = inp.get("screen") if isinstance(inp.get("screen"), dict) else {}
    on = bool(sc.get("live", state.get("screen_input_enabled", False)))
    acc = _hex_rgb("#38bdf8" if on else "#475569")
    img = Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, KEY_PX - 3, KEY_PX - 3), radius=10, fill=(8, 22, 34) if on else (11, 14, 20), outline=acc if on else (35, 42, 54), width=2 if on else 1)
    _draw_centered(d, (36, 11), "SCREEN", _font(9, bold=True), acc)
    # Minimal monitor outline + stand
    d.rounded_rectangle((17, 21, 55, 43), radius=3, outline=acc, width=2)
    if on:
        d.rectangle((21, 25, 51, 39), fill=(18, 52, 74))
    d.line((36, 43, 36, 48), fill=acc, width=2)
    d.line((27, 48, 45, 48), fill=acc, width=2)
    _draw_centered(d, (36, 60), "LIVE" if on else "OFF", _font(10, bold=True), (248, 250, 252) if on else (148, 163, 184))
    return image_to_v2_jpeg(img, quality=85)


def _render_audio_out_tile(state: dict[str, Any]) -> bytes:
    from PIL import Image, ImageDraw

    ao = state.get("audio_output") if isinstance(state.get("audio_output"), dict) else {}
    is_internal = bool(ao.get("is_internal"))
    short_name = str(ao.get("short_label") or ("MAC SPK" if is_internal else "MONITOR")).upper()[:8]
    acc = _hex_rgb("#10b981" if is_internal else "#06b6d4")
    img = Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, KEY_PX - 3, KEY_PX - 3), radius=10, fill=(8, 24, 30), outline=acc, width=2)
    _draw_centered(d, (36, 11), "AUDIO OUT", _font(8, bold=True), acc)
    # Speaker icon + waves
    d.polygon([(20, 31), (27, 31), (34, 24), (34, 46), (27, 39), (20, 39)], fill=acc)
    d.arc((35, 28, 45, 42), start=-55, end=55, fill=acc, width=2)
    d.arc((39, 24, 52, 46), start=-55, end=55, fill=acc, width=2)
    _draw_centered(d, (36, 60), short_name, _font(10, bold=True), (248, 250, 252))
    return image_to_v2_jpeg(img, quality=85)


def _render_sysmon_tile(state: dict[str, Any], gpu_history: Sequence[float] | None = None) -> bytes:
    from PIL import Image, ImageDraw

    r = state.get("resources") or {}
    ram_used = r.get("ram_used_gb", "?")
    ram_pct = max(0, min(100, int(float(r.get("ram_pct") or 0))))
    gpu_pct = int(round(float(r.get("gpu_pct") or 0)))
    pressure = str(r.get("pressure_level") or "nominal").upper()
    acc = _hex_rgb("#ef4444" if pressure == "CRITICAL" else "#f59e0b" if pressure == "HIGH" else "#10b981")
    img = Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, KEY_PX - 3, KEY_PX - 3), radius=10, fill=(11, 17, 24), outline=acc, width=2)
    _draw_centered(d, (36, 11), f"GPU {gpu_pct}%", _font(9, bold=True), (168, 85, 247))
    d.ellipse((21, 18, 51, 48), outline=(30, 41, 59), width=3)
    d.arc((21, 18, 51, 48), start=-90, end=-90 + int(3.6 * ram_pct), fill=acc, width=3)
    _draw_centered(d, (36, 33), f"{ram_used}G", _font(10, bold=True), (248, 250, 252))
    # Live scrolling GPU sparkline along bottom strip
    pts = list(gpu_history or ())[-16:]
    if len(pts) >= 2:
        coords = []
        step = 54.0 / max(1, len(pts) - 1)
        for idx, val in enumerate(pts):
            x = int(9 + idx * step)
            y = int(65 - (max(0.0, min(100.0, float(val))) / 100.0) * 12)
            coords.append((x, y))
        d.line(coords, fill=(192, 132, 252), width=2)
    else:
        _draw_centered(d, (36, 61), pressure[:8], _font(9, bold=True), acc)
    return image_to_v2_jpeg(img, quality=85)


