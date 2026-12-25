"""Zero-dependency native macOS IOKit USB HID driver & OLED renderer for Elgato Stream Deck V2 (5x3).

Gives Jaeger AI 100% direct hardware ownership of the physical Stream Deck without
requiring Elgato Stream Deck.app:
  - Hardware LCD backlight brightness (0..100%): true hardware dimming in DND/quiet hours
    and 0% backlight OFF when Jaeger AI quits.
  - Full-bleed Jaeger-owned wallpaper sliced cleanly across all 15 keys when online & idle.
  - Stealth 1-button center WAKE page (key 7) that illuminates all 15 live OLED dashboard &
    interface toggles the instant Droid wakes.
  - Pure stdlib ``ctypes`` (macOS ``IOKit.framework`` + ``CoreFoundation.framework``) + Pillow.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

import ctypes
from collections import deque
from collections.abc import Sequence
import functools
import io
import math
import struct
import sys
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable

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


class MacIOKitStreamDeckV2:
    """Direct macOS IOKit USB HID transport for Elgato Stream Deck V2 (0x0fd9:0x006d / 0x0080)."""

    def __init__(self, on_key_down: Callable[[int], None] | None = None) -> None:
        self._on_key_down = on_key_down
        self._lock = threading.Lock()
        self._stop_ev = threading.Event()
        self._cf: Any = None
        self._iokit: Any = None
        self._mgr: Any = None
        self._dev: Any = None
        self._run_loop: Any = None
        self._reader_thread: threading.Thread | None = None
        self._cb_ref: Any = None
        self._report_buf: Any = None
        self._prev_keys: list[int] = [0] * KEY_COUNT
        self._connected = False
        self._pid: int | None = None
        self.last_error = ""

    @property
    def connected(self) -> bool:
        return self._connected and self._dev is not None

    def _load_frameworks(self) -> None:
        if sys.platform != "darwin":
            raise RuntimeError("Native IOKit Stream Deck HID driver requires macOS")
        if self._cf is not None and self._iokit is not None:
            return
        cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        iokit = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/IOKit.framework/IOKit")

        cf.CFNumberCreate.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
        cf.CFNumberCreate.restype = ctypes.c_void_p
        cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
        cf.CFStringCreateWithCString.restype = ctypes.c_void_p
        cf.CFDictionaryCreateMutable.argtypes = [ctypes.c_void_p, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p]
        cf.CFDictionaryCreateMutable.restype = ctypes.c_void_p
        cf.CFDictionarySetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        cf.CFDictionarySetValue.restype = None
        cf.CFSetGetCount.argtypes = [ctypes.c_void_p]
        cf.CFSetGetCount.restype = ctypes.c_long
        cf.CFSetGetValues.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        cf.CFSetGetValues.restype = None
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        cf.CFRelease.restype = None
        cf.CFRetain.argtypes = [ctypes.c_void_p]
        cf.CFRetain.restype = ctypes.c_void_p
        cf.CFRunLoopGetCurrent.argtypes = []
        cf.CFRunLoopGetCurrent.restype = ctypes.c_void_p
        cf.CFRunLoopRunInMode.argtypes = [ctypes.c_void_p, ctypes.c_double, ctypes.c_bool]
        cf.CFRunLoopRunInMode.restype = ctypes.c_int32
        cf.CFRunLoopStop.argtypes = [ctypes.c_void_p]
        cf.CFRunLoopStop.restype = None

        iokit.IOHIDManagerCreate.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDManagerCreate.restype = ctypes.c_void_p
        iokit.IOHIDManagerSetDeviceMatching.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        iokit.IOHIDManagerSetDeviceMatching.restype = None
        iokit.IOHIDManagerOpen.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDManagerOpen.restype = ctypes.c_int32
        iokit.IOHIDManagerClose.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDManagerClose.restype = ctypes.c_int32
        iokit.IOHIDManagerCopyDevices.argtypes = [ctypes.c_void_p]
        iokit.IOHIDManagerCopyDevices.restype = ctypes.c_void_p
        iokit.IOHIDDeviceOpen.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDDeviceOpen.restype = ctypes.c_int32
        iokit.IOHIDDeviceClose.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        iokit.IOHIDDeviceClose.restype = ctypes.c_int32
        iokit.IOHIDDeviceSetReport.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_long, ctypes.c_char_p, ctypes.c_long,
        ]
        iokit.IOHIDDeviceSetReport.restype = ctypes.c_int32
        iokit.IOHIDDeviceScheduleWithRunLoop.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        iokit.IOHIDDeviceScheduleWithRunLoop.restype = None
        iokit.IOHIDDeviceUnscheduleFromRunLoop.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        iokit.IOHIDDeviceUnscheduleFromRunLoop.restype = None

        self._cf = cf
        self._iokit = iokit

    def _cfstr(self, text: str) -> ctypes.c_void_p:
        return self._cf.CFStringCreateWithCString(None, text.encode("utf-8"), 0x08000100)  # kCFStringEncodingUTF8

    def _cfint(self, val: int) -> ctypes.c_void_p:
        cval = ctypes.c_int32(int(val))
        return self._cf.CFNumberCreate(None, 3, ctypes.byref(cval))  # kCFNumberSInt32Type = 3

    def open(self) -> bool:
        with self._lock:
            if self._connected and self._dev is not None:
                return True
        self._load_frameworks()
        cf, iokit = self._cf, self._iokit
        for pid in STREAMDECK_V2_PIDS:
            mgr = iokit.IOHIDManagerCreate(None, 0)
            if not mgr:
                continue
            mdict = cf.CFDictionaryCreateMutable(None, 0, None, None)
            k_vid = self._cfstr("VendorID")
            k_pid = self._cfstr("ProductID")
            v_vid = self._cfint(ELGATO_VENDOR_ID)
            v_pid = self._cfint(pid)
            cf.CFDictionarySetValue(mdict, k_vid, v_vid)
            cf.CFDictionarySetValue(mdict, k_pid, v_pid)
            iokit.IOHIDManagerSetDeviceMatching(mgr, mdict)
            for ref in (k_vid, k_pid, v_vid, v_pid, mdict):
                cf.CFRelease(ref)

            rc = iokit.IOHIDManagerOpen(mgr, 1)
            if rc != 0:
                self.last_error = f"Exclusive HID manager open failed (0x{rc & 0xFFFFFFFF:08x})"
                cf.CFRelease(mgr)
                continue
            dev_set = iokit.IOHIDManagerCopyDevices(mgr)
            if not dev_set:
                iokit.IOHIDManagerClose(mgr, 0)
                cf.CFRelease(mgr)
                continue
            count = cf.CFSetGetCount(dev_set)
            if count <= 0:
                cf.CFRelease(dev_set)
                iokit.IOHIDManagerClose(mgr, 0)
                cf.CFRelease(mgr)
                continue
            arr = (ctypes.c_void_p * count)()
            cf.CFSetGetValues(dev_set, arr)
            dev = arr[0]
            cf.CFRetain(dev)
            cf.CFRelease(dev_set)

            # A shared open would let another application repaint keys behind our back.
            open_rc = iokit.IOHIDDeviceOpen(dev, 1)  # kIOHIDOptionsTypeSeizeDevice = 1
            if open_rc != 0:
                cf.CFRelease(dev)
                iokit.IOHIDManagerClose(mgr, 0)
                cf.CFRelease(mgr)
                self.last_error = f"IOHIDDeviceOpen failed (0x{open_rc & 0xFFFFFFFF:08x}) — close Elgato Stream Deck.app"
                continue

            with self._lock:
                self._mgr = mgr
                self._dev = dev
                self._pid = pid
                self._connected = True
                self._stop_ev.clear()
                self._prev_keys = [0] * KEY_COUNT
                self.last_error = ""
            self._start_reader()
            return True

        if not self.last_error:
            self.last_error = "No Elgato Stream Deck V2 (0x0fd9:0x006d/0x0080) detected on USB"
        return False

    def _start_reader(self) -> None:
        if self._reader_thread is not None and self._reader_thread.is_alive():
            return
        self._reader_thread = threading.Thread(target=self._read_loop, name="jaeger-streamdeck-hid", daemon=True)
        self._reader_thread.start()

    def _read_loop(self) -> None:
        cf, iokit = self._cf, self._iokit
        CB_TYPE = ctypes.CFUNCTYPE(
            None,
            ctypes.c_void_p,
            ctypes.c_int32,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.c_long,
        )
        iokit.IOHIDDeviceRegisterInputReportCallback.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.c_long,
            CB_TYPE,
            ctypes.c_void_p,
        ]
        iokit.IOHIDDeviceRegisterInputReportCallback.restype = None

        self._report_buf = (ctypes.c_uint8 * 512)()

        def _on_report(_ctx, _result, _sender, _rtype, report_id, report_ptr, report_len):
            if report_id != 0x01 or report_len < 4 + KEY_COUNT:
                return
            for k in range(KEY_COUNT):
                pressed = 1 if report_ptr[4 + k] else 0
                prev = self._prev_keys[k]
                self._prev_keys[k] = pressed
                if pressed and not prev and self._on_key_down is not None:
                    try:
                        self._on_key_down(k)
                    except Exception:  # noqa: BLE001
                        logger.debug("Suppressed exception", exc_info=True)

        self._cb_ref = CB_TYPE(_on_report)
        rl = cf.CFRunLoopGetCurrent()
        self._run_loop = rl
        mode = ctypes.c_void_p.in_dll(cf, "kCFRunLoopDefaultMode")
        with self._lock:
            dev = self._dev
        if not dev:
            return
        iokit.IOHIDDeviceRegisterInputReportCallback(dev, self._report_buf, 512, self._cb_ref, None)
        iokit.IOHIDDeviceScheduleWithRunLoop(dev, rl, mode)
        try:
            while not self._stop_ev.is_set():
                cf.CFRunLoopRunInMode(mode, 0.15, False)
        finally:
            try:
                iokit.IOHIDDeviceUnscheduleFromRunLoop(dev, rl, mode)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)

    def set_brightness(self, percent: int) -> bool:
        with self._lock:
            dev = self._dev
            if not self._connected or not dev:
                return False
            report = encode_v2_brightness_report(percent)
            rc = self._iokit.IOHIDDeviceSetReport(dev, 2, 0x03, report, len(report))
            return rc == 0

    def set_key_jpeg(self, key_index: int, jpeg_bytes: bytes) -> bool:
        packets = encode_v2_key_packets(key_index, jpeg_bytes)
        with self._lock:
            dev = self._dev
            if not self._connected or not dev:
                return False
            for pkt in packets:
                rc = self._iokit.IOHIDDeviceSetReport(dev, 1, 0x02, pkt, len(pkt))
                if rc != 0:
                    self.last_error = f"Key {key_index} HID write failed (0x{rc & 0xFFFFFFFF:08x})"
                    return False
            return True

    def close(self, *, blank_hardware: bool = True) -> None:
        self._stop_ev.set()
        if blank_hardware and self.connected:
            if not self.set_brightness(0):
                self.last_error = "Could not turn off the Stream Deck backlight"
            try:
                from PIL import Image

                black_jpg = image_to_v2_jpeg(Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0)), quality=80)
                for k in range(KEY_COUNT):
                    self.set_key_jpeg(k, black_jpg)
            except (ImportError, OSError, ValueError) as exc:
                self.last_error = f"Could not blank the Stream Deck: {exc}"
        rl = self._run_loop
        if rl and self._cf is not None:
            try:
                self._cf.CFRunLoopStop(rl)
            except Exception:  # noqa: BLE001
                logger.debug("Suppressed exception", exc_info=True)
        if self._reader_thread is not None and self._reader_thread.is_alive():
            self._reader_thread.join(timeout=1.5)
        with self._lock:
            dev, mgr = self._dev, self._mgr
            self._dev = self._mgr = None
            self._connected = False
        self._run_loop = None
        if self._iokit is not None:
            for ref, close in ((dev, self._iokit.IOHIDDeviceClose), (mgr, self._iokit.IOHIDManagerClose)):
                if ref:
                    close(ref, 0)
                    self._cf.CFRelease(ref)

    def status(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "vendor_id": f"0x{ELGATO_VENDOR_ID:04x}",
            "product_id": f"0x{self._pid:04x}" if self._pid is not None else None,
            "keys": KEY_COUNT,
            "last_error": self.last_error,
        }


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


class NativeStreamDeckController:
    """High-level Jaeger-owned Stream Deck V2 controller (USB HID + wallpaper + brightness + actions)."""

    def __init__(
        self,
        *,
        state_provider: Callable[[], dict[str, Any]],
        action_handler: Callable[[str, dict[str, Any]], dict[str, Any]],
        settings_path: Path | str,
        default_wallpaper: Path | str | None = None,
    ) -> None:
        self._state_provider = state_provider
        self._action_handler = action_handler
        self._settings_path = Path(settings_path).expanduser()
        self._default_wallpaper = Path(default_wallpaper).expanduser() if default_wallpaper else None
        self._lock = threading.Lock()
        self._stop_ev = threading.Event()
        self._thread: threading.Thread | None = None
        self._hid = MacIOKitStreamDeckV2(on_key_down=self._handle_key_down)
        self._last_state: dict[str, Any] = {}
        self._last_jpegs: dict[int, bytes] = {}
        self._last_brightness: int | None = None
        self._wallpaper_jpegs: list[bytes] = []
        self._wallpaper_loaded_from: str = ""
        self._wallpaper_cache: dict[str, list[bytes]] = {}
        self._slideshow_index: int = 0
        self._slideshow_last_advance: float = time.monotonic()
        self._black_jpeg: bytes = b""
        self._frame = 0
        self._gpu_history: deque[float] = deque(maxlen=16)
        self._settings = self._load_settings()

    def _load_settings(self) -> DeckSettings:
        import json

        data: dict[str, Any] = {}
        if self._settings_path.is_file():
            try:
                raw = json.loads(self._settings_path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    data = raw
            except (OSError, ValueError):
                pass
        wp = str(data.get("wallpaper_path") or "").strip()
        if not wp and self._default_wallpaper and self._default_wallpaper.is_file():
            wp = str(self._default_wallpaper)
        standby_mode = str(data.get("standby_mode") or "photo").strip().lower()
        if standby_mode not in ("photo", "slideshow", "black"):
            standby_mode = "photo"
        raw_gallery = data.get("wallpaper_gallery")
        gallery = tuple(str(p).strip() for p in raw_gallery if str(p).strip()) if isinstance(raw_gallery, list) else ()
        def _safe_int(val: Any, default: int, lo: int, hi: int) -> int:
            try:
                return max(lo, min(hi, int(val)))
            except (TypeError, ValueError):
                return default

        return DeckSettings(
            awake_brightness=_safe_int(data.get("awake_brightness", 90), 90, 10, 100),
            idle_brightness=_safe_int(data.get("idle_brightness", 55), 55, 5, 100),
            quiet_brightness=_safe_int(data.get("quiet_brightness", 8), 8, 0, 50),
            wallpaper_path=wp,
            wallpaper_mode=str(data.get("wallpaper_mode") or "auto").strip().lower(),
            standby_mode=standby_mode,
            slideshow_interval_s=_safe_int(data.get("slideshow_interval_s", 300), 300, 10, 86400),
            wallpaper_gallery=gallery,
            key_layout=_normalize_key_layout(data.get("key_layout")),
        )

    def update_settings(self, **changes: Any) -> dict[str, Any]:
        import json

        with self._lock:
            cur = self._settings
            standby_mode = str(changes.get("standby_mode", cur.standby_mode)).strip().lower()
            if standby_mode not in ("photo", "slideshow", "black"):
                standby_mode = cur.standby_mode
            if "wallpaper_gallery" in changes and isinstance(changes["wallpaper_gallery"], (list, tuple)):
                gallery = tuple(str(p).strip() for p in changes["wallpaper_gallery"] if str(p).strip())
            else:
                gallery = cur.wallpaper_gallery
            if "key_layout" in changes:
                layout = _normalize_key_layout(changes["key_layout"])
            else:
                layout = cur.key_layout
            nxt = DeckSettings(
                awake_brightness=max(10, min(100, int(changes.get("awake_brightness", cur.awake_brightness)))),
                idle_brightness=max(5, min(100, int(changes.get("idle_brightness", cur.idle_brightness)))),
                quiet_brightness=max(0, min(50, int(changes.get("quiet_brightness", cur.quiet_brightness)))),
                wallpaper_path=str(changes.get("wallpaper_path", cur.wallpaper_path)).strip(),
                wallpaper_mode=str(changes.get("wallpaper_mode", cur.wallpaper_mode)).strip().lower(),
                standby_mode=standby_mode,
                slideshow_interval_s=max(10, min(86400, int(changes.get("slideshow_interval_s", cur.slideshow_interval_s)))),
                wallpaper_gallery=gallery,
                key_layout=layout,
            )
            self._settings = nxt
            self._last_brightness = None
            self._last_jpegs.clear()
            self._slideshow_index = 0
            self._slideshow_last_advance = time.monotonic()
            self._settings_path.parent.mkdir(parents=True, exist_ok=True)
            self._settings_path.write_text(
                json.dumps(asdict(nxt), indent=2) + "\n",
                encoding="utf-8",
            )
        return self.status()

    def _active_wallpaper_path(self) -> str:
        s = self._settings
        if s.standby_mode == "black":
            return ""
        if s.standby_mode == "slideshow":
            valid = [p for p in s.wallpaper_gallery if p and Path(p).expanduser().is_file()]
            if not valid and s.wallpaper_path and Path(s.wallpaper_path).expanduser().is_file():
                valid = [s.wallpaper_path]
            if not valid:
                return ""
            now = time.monotonic()
            if len(valid) > 1 and (now - self._slideshow_last_advance) >= float(s.slideshow_interval_s):
                self._slideshow_index = (self._slideshow_index + 1) % len(valid)
                self._slideshow_last_advance = now
            return valid[self._slideshow_index % len(valid)]
        return s.wallpaper_path

    def _ensure_wallpaper_cache(self) -> list[bytes]:
        wp = self._active_wallpaper_path()
        if not wp:
            return []
        with self._lock:
            if wp in self._wallpaper_cache:
                self._wallpaper_loaded_from = wp
                self._wallpaper_jpegs = self._wallpaper_cache[wp]
                return self._wallpaper_jpegs
        slices: list[bytes] = []
        if Path(wp).expanduser().is_file():
            try:
                slices = slice_wallpaper_to_keys(wp)
            except Exception:  # noqa: BLE001
                slices = []
        with self._lock:
            self._wallpaper_loaded_from = wp
            if slices:
                if len(self._wallpaper_cache) >= 12:
                    self._wallpaper_cache.clear()
                self._wallpaper_cache[wp] = slices
            self._wallpaper_jpegs = slices
            return self._wallpaper_jpegs

    def invalidate_wallpaper_cache(self, path: str | None = None) -> None:
        with self._lock:
            if path:
                self._wallpaper_cache.pop(path, None)
            else:
                self._wallpaper_cache.clear()
            self._wallpaper_loaded_from = ""
            self._wallpaper_jpegs = []
            self._last_jpegs.clear()

    def _get_black_jpeg(self) -> bytes:
        if not self._black_jpeg:
            from PIL import Image

            self._black_jpeg = image_to_v2_jpeg(Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0)), quality=80)
        return self._black_jpeg

    def _handle_key_down(self, key_index: int) -> None:
        layout = self._settings.key_layout
        if not (0 <= key_index < len(layout)):
            return
        action = layout[key_index]
        if action == "none" or self._stop_ev.is_set() or not self._last_state:
            return
        st = self._last_state
        awake = bool(st.get("droid_awake"))
        estop = bool(st.get("estop_latched"))
        if not awake and action != "droid.wake_ritual" and not (action == "estop.toggle" and estop):
            return
        # When awake and actively speaking/thinking, pressing center Core acts as instant Interrupt
        if awake and action == "droid.wake_ritual" and (st.get("speaking") or (st.get("resources") or {}).get("thinking")):
            action = "voice.interrupt"
        threading.Thread(
            target=self._dispatch_action,
            args=(action,),
            name=f"jaeger-deck-key-{key_index}",
            daemon=True,
        ).start()

    def _dispatch_action(self, action: str) -> None:
        try:
            self._action_handler(action, {})
        except Exception:  # noqa: BLE001
            logger.debug("Suppressed exception", exc_info=True)

    def _render_tile_for_key(self, key_index: int, state: dict[str, Any], frame: int) -> bytes:
        layout = self._settings.key_layout
        action = layout[key_index] if 0 <= key_index < len(layout) else DEFAULT_KEY_LAYOUT[key_index]
        awake = bool(state.get("droid_awake"))
        estop = bool(state.get("estop_latched"))
        if not awake:
            if action == "droid.wake_ritual":
                return _render_wake_tile(state, frame)
            if action == "estop.toggle" and estop:
                return _render_simple_tile("SAFETY", "E-STOP", "LATCHED", "#ef4444", active=True, flash=(frame % 4) < 2)
            if state.get("deck_wallpaper_visible") and self._settings.standby_mode != "black":
                wps = self._ensure_wallpaper_cache()
                if len(wps) == KEY_COUNT:
                    return wps[key_index]
            return self._get_black_jpeg()

        if action == "none":
            return self._get_black_jpeg()

        if state.get("stream_deck_enabled") is False and action not in ("estop.toggle", "system.status", "droid.wake_ritual"):
            return _render_simple_tile("DECK", "LOCKED", "Enable App", "#64748b", active=False)

        if action == "droid.wake_ritual":
            return _render_wake_tile(state, frame)
        if action == "duplex.toggle":
            return _render_mic_tile(state, frame)
        if action == "autonomy.cycle":
            return _render_autonomy_tile(state, frame)
        if action == "approvals.approve_next":
            return _render_approvals_tile(state, frame)
        if action == "droid.eyes_cycle":
            return _render_eyes_tile(state, frame)
        if action == "screen.toggle":
            return _render_screen_tile(state)
        if action == "audio.output_toggle":
            return _render_audio_out_tile(state)
        if action == "system.status":
            return _render_sysmon_tile(state, self._gpu_history)
        if action == "mode.cycle":
            preset = str(state.get("preset") or "assistant").upper()
            acc = "#10b981" if preset == "DROID" else "#06b6d4" if preset == "VOICE" else "#f59e0b" if preset == "PRIVACY" else "#6366f1"
            return _render_simple_tile("STATE", "ASSIST" if preset == "ASSISTANT" else preset, "Tap Switch", acc, active=preset != "PRIVACY")
        if action == "droid.headlights_toggle":
            hl = state.get("headlights") or {}
            ready = bool(hl.get("ready") or hl.get("shortcuts_installed"))
            has_backend = bool(hl.get("shortcuts_installed") or hl.get("homeclaw_available"))
            enabled = bool(hl.get("enabled"))
            lit = bool(hl.get("lit"))
            sub = "SETUP" if not has_backend else "OFFLINE" if not ready else "OPT-IN" if not enabled else "LIVE ON" if lit else "OFF"
            acc = "#fbbf24" if lit else "#ef4444" if (has_backend and not ready) else "#38bdf8" if enabled else "#64748b"
            return _render_simple_tile("AUTO", "CAM+MIC", sub, acc, active=lit)
        if action == "droid.look_now":
            return _render_simple_tile("CAMERA", "LOOK", "Inspect" if state.get("camera_awake") else "Wake Cam", "#38bdf8", active=bool(state.get("camera_awake")))
        if action == "voice.interrupt":
            active = bool(state.get("speaking") or (state.get("resources") or {}).get("thinking"))
            return _render_simple_tile("CUT", "STOP", "Speaking" if state.get("speaking") else "Interrupt", "#f97316", active=active)
        if action == "estop.toggle":
            return _render_simple_tile("SAFETY", "E-STOP", "RESETTING" if estop else "RESET", "#ef4444", active=estop, flash=estop and (frame % 4) < 2)
        if action == "droid.camera_toggle":
            return _render_camera_tile(state, frame, mode="cam")
        if action == "droid.live_vision_toggle":
            return _render_camera_tile(state, frame, mode="vision")
        if action == "droid.track_toggle":
            return _render_track_tile(state, frame)
        if action == "watch.toggle":
            wl = state.get("watch_live") or {}
            on = bool(wl.get("running"))
            return _render_simple_tile("AUDIO", "WATCH", f"{wl.get('segments_ingested', 0)} seg" if on else "OFF", "#ec4899", active=on)
        if action == "daily.brief":
            return _render_simple_tile("ASSIST", "BRIEF", "Schedule", "#818cf8", active=False)
        if action == "droid.sleep_mode":
            return _render_simple_tile("PARK", "SLEEP", "Standby", "#f59e0b", active=not awake)
        if action == "webui.toggle":
            on = bool(state.get("webui_live"))
            return _render_simple_tile("UI", "WEB UI", f"LIVE ({state.get('webui_clients', 0)})" if on else "OFF", "#3b82f6", active=on)
        return self._get_black_jpeg()

    def _target_brightness(self, state: dict[str, Any]) -> int:
        s = self._settings
        if state.get("droid_awake") or state.get("estop_latched"):
            return s.awake_brightness
        if state.get("deck_wallpaper_visible") and s.standby_mode != "black":
            return s.idle_brightness
        return s.quiet_brightness

    def start(self) -> dict[str, Any]:
        if self._thread is not None and self._thread.is_alive():
            return self.status()
        self._stop_ev.clear()
        self._last_state = {}
        self._thread = threading.Thread(target=self._render_loop, name="jaeger-native-deck", daemon=True)
        self._thread.start()
        return self.status()

    def _render_loop(self) -> None:
        while not self._stop_ev.is_set():
            try:
                self._run_display()
            except Exception as exc:  # noqa: BLE001 - blank a failed frame before reconnect
                logger.warning("Stream Deck render failed: %s", exc, exc_info=True)
                self._hid.last_error = f"Stream Deck render failed: {exc}"
                self._last_state = {}
                self._hid.close(blank_hardware=True)
                self._stop_ev.wait(1.0)

    def _run_display(self) -> None:
        last_poll = 0.0
        while not self._stop_ev.is_set():
            if not self._hid.connected:
                if not self._hid.open():
                    self._stop_ev.wait(3.0)
                    continue
                if not self._hid.set_brightness(0):
                    raise OSError("backlight blackout failed")
                self._last_jpegs.clear()
                self._last_brightness = None
                self._last_state = {}
                last_poll = 0.0
            now = time.monotonic()
            awake = bool(self._last_state.get("droid_awake"))
            poll_interval = 0.25 if awake else 1.2
            if now - last_poll >= poll_interval:
                self._last_state = self._state_provider() or {}
                if not self._last_state:
                    raise ValueError("empty device state")
                r = self._last_state.get("resources") or {}
                self._gpu_history.append(float(r.get("gpu_pct") or 0.0))
                last_poll = now
            state = self._last_state
            if state and not self._stop_ev.is_set():
                target_b = self._target_brightness(state)
                self._frame += 1
                for k in range(KEY_COUNT):
                    jpg = self._render_tile_for_key(k, state, self._frame)
                    if self._last_jpegs.get(k) != jpg:
                        if self._hid.set_key_jpeg(k, jpg):
                            self._last_jpegs[k] = jpg
                        else:
                            # Device disconnected — reopen on next pass
                            self._hid.close(blank_hardware=False)
                            break
                else:
                    # Never illuminate the previous owner's pixels before the full first frame.
                    if target_b != self._last_brightness:
                        if not self._hid.set_brightness(target_b):
                            raise OSError("brightness write failed")
                        self._last_brightness = target_b
            self._stop_ev.wait(0.066 if awake else 0.18)

    def stop(self) -> None:
        self._stop_ev.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._hid.close(blank_hardware=True)
        self._last_brightness = 0
        self._last_state = {}

    def status(self) -> dict[str, Any]:
        return {
            "owner": "jaeger_native_hid" if self._hid.connected else "none",
            "hid": self._hid.status(),
            "brightness": self._last_brightness,
            "available_actions": list(AVAILABLE_KEY_ACTIONS),
            "default_key_layout": list(DEFAULT_KEY_LAYOUT),
            "settings": {
                "awake_brightness": self._settings.awake_brightness,
                "idle_brightness": self._settings.idle_brightness,
                "quiet_brightness": self._settings.quiet_brightness,
                "wallpaper_path": self._settings.wallpaper_path,
                "wallpaper_mode": self._settings.wallpaper_mode,
                "standby_mode": self._settings.standby_mode,
                "slideshow_interval_s": self._settings.slideshow_interval_s,
                "wallpaper_gallery": list(self._settings.wallpaper_gallery),
                "key_layout": list(self._settings.key_layout),
                "wallpaper_loaded": bool(self._wallpaper_jpegs) or bool(self._settings.wallpaper_path and Path(self._settings.wallpaper_path).is_file()),
            },
        }
