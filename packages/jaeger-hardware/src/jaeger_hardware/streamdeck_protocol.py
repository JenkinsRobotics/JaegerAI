"""Elgato Stream Deck V2 hardware constants, settings model, and USB HID packet encoders."""

from __future__ import annotations

import io
import struct
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ELGATO_VENDOR_ID = 0x0FD9
STREAMDECK_V2_PIDS = (0x006D, 0x0080)  # Original V2 + MK.2 (both 5x3, 72x72 JPEG, 180 deg)
KEY_COUNT = 15
COLS = 5
ROWS = 3
KEY_PX = 72

# Default 1-page centered 15-key Droid Cockpit layout (key 7 = dead center Row 2 Col 3 = CORE / WAKE Iris)
DEFAULT_KEY_LAYOUT: tuple[str, ...] = (
    "mode.cycle",               # 0: Row 1 Col 1 — Droid State (ASSIST / DROID / FOCUS / PRIVACY)
    "autonomy.cycle",           # 1: Row 1 Col 2 — Live Autonomy Score (0-100) + Level L0-L4
    "approvals.approve_next",   # 2: Row 1 Col 3 — Pending Owner Approvals Gate
    "system.status",            # 3: Row 1 Col 4 — Live RAM / GPU / Pressure Vitals
    "estop.toggle",             # 4: Row 1 Col 5 — Hardware E-Stop & Clean Reset
    "duplex.toggle",            # 5: Row 2 Col 1 — Sense 1: MIC (Hearing / Voice Chat)
    "droid.eyes_cycle",         # 6: Row 2 Col 2 — Sense 2: EYES (Combined Camera + Gimbal)
    "droid.wake_ritual",        # 7: Row 2 Col 3 — CENTER CORE (WAKE / AWAKE / THINK / SPEAK / INTERRUPT)
    "droid.live_vision_toggle", # 8: Row 2 Col 4 — Sense 3: VISION (Live Scene Understanding)
    "screen.toggle",            # 9: Row 2 Col 5 — Sense 4: SCREEN (Monitor Read Permission)
    "watch.toggle",             # 10: Row 3 Col 1 — Sense 5: WATCH (Media / YouTube Audio Watch)
    "droid.headlights_toggle",  # 11: Row 3 Col 2 — Automatic webcam and microphone indicator
    "audio.output_toggle",      # 12: Row 3 Col 3 — Media Audio Output (Monitor <-> Mac Speakers)
    "droid.look_now",           # 13: Row 3 Col 4 — Single-Frame Camera Glance
    "droid.sleep_mode",         # 14: Row 3 Col 5 — Zero-Resource Standby Sleep
)

AVAILABLE_KEY_ACTIONS: tuple[dict[str, str], ...] = (
    {"id": "mode.cycle", "label": "Droid State", "group": "State & Autonomy", "hint": "Cycle Assistant / Droid / Focus / Privacy"},
    {"id": "autonomy.cycle", "label": "Autonomy Score", "group": "State & Autonomy", "hint": "Live 0-100 score; tap steps L1-L4"},
    {"id": "approvals.approve_next", "label": "Approvals Gate", "group": "State & Autonomy", "hint": "Shows pending approvals; tap approves next"},
    {"id": "system.status", "label": "System Vitals", "group": "State & Autonomy", "hint": "Live Mac Studio RAM, GPU sparkline & pressure"},
    {"id": "estop.toggle", "label": "E-Stop / Reset", "group": "State & Autonomy", "hint": "Hard emergency halt and clean app restart"},
    {"id": "duplex.toggle", "label": "Mic (Hearing)", "group": "Sensory Inputs", "hint": "Toggle live full-duplex AEC microphone"},
    {"id": "droid.eyes_cycle", "label": "Eyes (Cam + Gimbal)", "group": "Sensory Inputs", "hint": "Cycle Tracking -> Fixed -> Parked (-85 deg)"},
    {"id": "droid.live_vision_toggle", "label": "Live Vision", "group": "Sensory Inputs", "hint": "Toggle continuous room scene understanding"},
    {"id": "screen.toggle", "label": "Screen Input", "group": "Sensory Inputs", "hint": "Toggle whether Jaeger can inspect your screen"},
    {"id": "watch.toggle", "label": "Watch-Along", "group": "Sensory Inputs", "hint": "Toggle media / YouTube audio watch-along"},
    {"id": "droid.wake_ritual", "label": "Jaeger Core / Wake", "group": "Controls", "hint": "Wake from standby; interrupt while speaking"},
    {"id": "droid.headlights_toggle", "label": "Capture light", "group": "Controls", "hint": "Show automatic webcam and microphone indicator"},
    {"id": "audio.output_toggle", "label": "Audio Output", "group": "Controls", "hint": "Toggle Safari/media audio Monitor <-> Mac Speakers"},
    {"id": "droid.look_now", "label": "Look Now", "group": "Controls", "hint": "Single-frame camera look right now"},
    {"id": "droid.sleep_mode", "label": "Sleep (Standby)", "group": "Controls", "hint": "Zero-resource standby (parks eyes, unloads models)"},
    {"id": "voice.interrupt", "label": "Stop / Interrupt", "group": "Extra", "hint": "Cut Jaeger off mid-sentence immediately"},
    {"id": "droid.camera_toggle", "label": "Camera Only", "group": "Extra", "hint": "Toggle Insta360 Link 2 camera power only"},
    {"id": "droid.track_toggle", "label": "Gimbal Track Only", "group": "Extra", "hint": "Toggle gimbal person tracking only"},
    {"id": "daily.brief", "label": "Daily Brief", "group": "Extra", "hint": "Ask Jaeger for your daily briefing"},
    {"id": "webui.toggle", "label": "Web UI Status", "group": "Extra", "hint": "Show / open Studio Web UI"},
    {"id": "none", "label": "Blank Key", "group": "Extra", "hint": "Keep this OLED key dark and unassigned"},
)

VALID_KEY_ACTION_IDS: frozenset[str] = frozenset(item["id"] for item in AVAILABLE_KEY_ACTIONS)


def _normalize_key_layout(raw: Any) -> tuple[str, ...]:
    if isinstance(raw, (list, tuple)) and len(raw) == KEY_COUNT:
        cleaned = tuple(
            str(x).strip() if str(x).strip() in VALID_KEY_ACTION_IDS else DEFAULT_KEY_LAYOUT[i]
            for i, x in enumerate(raw)
        )
        return cleaned
    return DEFAULT_KEY_LAYOUT


@dataclass(frozen=True)
class DeckSettings:
    awake_brightness: int = 90
    idle_brightness: int = 55
    quiet_brightness: int = 8
    wallpaper_path: str = ""
    wallpaper_mode: str = "auto"  # "auto" | "on" | "off"
    standby_mode: str = "photo"   # "photo" | "slideshow" | "black"
    slideshow_interval_s: int = 300
    wallpaper_gallery: tuple[str, ...] = ()
    key_layout: tuple[str, ...] = DEFAULT_KEY_LAYOUT


def encode_v2_key_packets(key_index: int, jpeg_bytes: bytes) -> list[bytes]:
    """Encode a 72x72 rotated JPEG into exact 1024-byte Stream Deck V2 HID output reports."""
    if not (0 <= key_index < KEY_COUNT):
        raise ValueError(f"key_index out of range: {key_index}")
    max_payload = 1016
    packets: list[bytes] = []
    offset = 0
    page = 0
    total = len(jpeg_bytes)
    while offset < total or page == 0:
        chunk = jpeg_bytes[offset : offset + max_payload]
        offset += len(chunk)
        is_last = 1 if offset >= total else 0
        header = struct.pack("<BBBBHH", 0x02, 0x07, key_index, is_last, len(chunk), page)
        pad = b"\x00" * (1024 - len(header) - len(chunk))
        packets.append(header + chunk + pad)
        page += 1
        if is_last:
            break
    return packets


def encode_v2_brightness_report(percent: int) -> bytes:
    """Encode the 32-byte Stream Deck V2 hardware brightness feature report (0..100%)."""
    clamped = max(0, min(100, int(percent)))
    return bytes([0x03, 0x08, clamped]) + (b"\x00" * 29)


def image_to_v2_jpeg(img: Any, *, quality: int = 90) -> bytes:
    """Convert a PIL Image to 72x72 RGB 180-degree rotated JPEG for Stream Deck V2."""
    from PIL import Image

    if img.size != (KEY_PX, KEY_PX):
        img = img.resize((KEY_PX, KEY_PX), Image.Resampling.LANCZOS)
    if img.mode != "RGB":
        img = img.convert("RGB")
    rotated = img.rotate(180)
    buf = io.BytesIO()
    rotated.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def slice_wallpaper_to_keys(image_path: Path | str) -> list[bytes]:
    """Center-crop a wallpaper image to 5:3 and slice it into 15 V2-encoded key JPEGs."""
    from PIL import Image, ImageOps

    p = Path(image_path).expanduser()
    if not p.is_file():
        return []
    with Image.open(p) as raw:
        fitted = ImageOps.fit(raw.convert("RGB"), (COLS * KEY_PX, ROWS * KEY_PX), method=Image.Resampling.LANCZOS)
    out: list[bytes] = []
    for row in range(ROWS):
        for col in range(COLS):
            box = (col * KEY_PX, row * KEY_PX, (col + 1) * KEY_PX, (row + 1) * KEY_PX)
            tile = fitted.crop(box)
            out.append(image_to_v2_jpeg(tile, quality=88))
    return out


