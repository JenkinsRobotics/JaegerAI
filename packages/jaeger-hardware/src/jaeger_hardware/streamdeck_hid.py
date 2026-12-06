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

import ctypes
import io
import math
import struct
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

ELGATO_VENDOR_ID = 0x0FD9
STREAMDECK_V2_PIDS = (0x006D, 0x0080)  # Original V2 + MK.2 (both 5x3, 72x72 JPEG, 180 deg)
KEY_COUNT = 15
COLS = 5
ROWS = 3
KEY_PX = 72

# Default 1-page centered 15-key layout (key 7 = dead center Row 2 Col 3 = WAKE / Core Iris)
DEFAULT_KEY_LAYOUT: tuple[str, ...] = (
    "mode.cycle",             # 0: Row 1 Col 1
    "droid.headlights_toggle",# 1: Row 1 Col 2
    "droid.look_now",         # 2: Row 1 Col 3
    "voice.interrupt",        # 3: Row 1 Col 4
    "estop.toggle",           # 4: Row 1 Col 5
    "duplex.toggle",          # 5: Row 2 Col 1
    "droid.camera_toggle",    # 6: Row 2 Col 2
    "droid.wake_ritual",      # 7: Row 2 Col 3 (CENTER)
    "droid.live_vision_toggle",# 8: Row 2 Col 4
    "droid.track_toggle",     # 9: Row 2 Col 5
    "watch.toggle",           # 10: Row 3 Col 1
    "daily.brief",            # 11: Row 3 Col 2
    "droid.sleep_mode",       # 12: Row 3 Col 3
    "webui.toggle",           # 13: Row 3 Col 4
    "system.status",          # 14: Row 3 Col 5
)


@dataclass(frozen=True)
class DeckSettings:
    awake_brightness: int = 90
    idle_brightness: int = 55
    quiet_brightness: int = 8
    wallpaper_path: str = ""
    wallpaper_mode: str = "auto"  # "auto" | "on" | "off"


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

            rc = iokit.IOHIDManagerOpen(mgr, 0)
            if rc != 0:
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

            # Try exclusive seize first so no competing app hijacks keys; fall back to normal open
            open_rc = iokit.IOHIDDeviceOpen(dev, 1)  # kIOHIDOptionsTypeSeizeDevice = 1
            if open_rc != 0:
                open_rc = iokit.IOHIDDeviceOpen(dev, 0)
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
                        pass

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
                pass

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
            try:
                from PIL import Image

                black_jpg = image_to_v2_jpeg(Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0)), quality=80)
                for k in range(KEY_COUNT):
                    self.set_key_jpeg(k, black_jpg)
                self.set_brightness(0)
            except Exception:  # noqa: BLE001
                pass
        rl = self._run_loop
        if rl and self._cf is not None:
            try:
                self._cf.CFRunLoopStop(rl)
            except Exception:  # noqa: BLE001
                pass
        if self._reader_thread is not None and self._reader_thread.is_alive():
            self._reader_thread.join(timeout=1.5)
        with self._lock:
            dev, mgr = self._dev, self._mgr
            self._dev = self._mgr = None
            self._connected = False
        if dev and self._iokit is not None:
            try:
                self._iokit.IOHIDDeviceClose(dev, 0)
            except Exception:  # noqa: BLE001
                pass
            try:
                self._cf.CFRelease(dev)
            except Exception:  # noqa: BLE001
                pass
        if mgr and self._iokit is not None:
            try:
                self._iokit.IOHIDManagerClose(mgr, 0)
            except Exception:  # noqa: BLE001
                pass
            try:
                self._cf.CFRelease(mgr)
            except Exception:  # noqa: BLE001
                pass

    def status(self) -> dict[str, Any]:
        return {
            "connected": self.connected,
            "vendor_id": f"0x{ELGATO_VENDOR_ID:04x}",
            "product_id": f"0x{self._pid:04x}" if self._pid is not None else None,
            "keys": KEY_COUNT,
            "last_error": self.last_error,
        }


# ── Native Pillow OLED Tile Renderer (72x72 crisp high-contrast tiles) ──────────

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
    pulse = int(round(12 + math.sin(frame * 0.5) * (3 if speaking else 2))) if awake else (9 if quiet else 11)
    d.ellipse((36 - 16, 34 - 16, 36 + 16, 34 + 16), outline=(30, 41, 59), width=2)
    if awake or thinking:
        start_a = (frame * 28) % 360
        d.arc((36 - 16, 34 - 16, 36 + 16, 34 + 16), start=start_a, end=start_a + 110, fill=acc, width=2)
    d.ellipse((36 - pulse, 34 - pulse, 36 + pulse, 34 + pulse), outline=acc, width=2)
    d.ellipse((36 - 4, 34 - 4, 36 + 4, 34 + 4), fill=acc)
    label = "SPEAK" if speaking else "THINK" if thinking else "AWAKE" if awake else "DND" if quiet else "WAKE"
    _draw_centered(d, (36, 60), label, _font(11, bold=True), (100, 116, 139) if quiet else (248, 250, 252))
    return image_to_v2_jpeg(img)


def _render_mic_tile(state: dict[str, Any], frame: int) -> bytes:
    from PIL import Image, ImageDraw

    on = bool(state.get("host_duplex_running"))
    vad = str(state.get("vad_state") or "off")
    speaking = bool(state.get("speaking"))
    rms = min(1.0, float(state.get("mic_rms") or 0.0) * 18.0)
    accent_hex = "#10b981" if speaking else "#f59e0b" if vad == "hearing" else "#06b6d4" if on else "#475569"
    acc = _hex_rgb(accent_hex)
    img = Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, KEY_PX - 3, KEY_PX - 3), radius=10, fill=(8, 24, 34) if on else (11, 14, 20), outline=acc if on else (35, 42, 54), width=2 if on else 1)
    _draw_centered(d, (36, 11), "MIC AEC" if on else "MIC OFF", _font(9, bold=True), acc)
    for i in range(5):
        h = 5
        if on:
            wave = 0.5 + 0.5 * math.sin(frame * 0.7 + i * 1.1)
            energy = (0.55 + 0.45 * wave) if speaking else max(0.35, rms * 0.8 + 0.3 * wave) if vad == "hearing" else (0.18 + 0.22 * wave)
            h = max(5, int(5 + energy * 24))
        x = 14 + i * 10
        y0 = 36 - h // 2
        d.rounded_rectangle((x, y0, x + 6, y0 + h), radius=2, fill=acc)
    sub = "OUT" if speaking else "HEARING" if vad == "hearing" else "LISTEN" if on else "MUTED"
    _draw_centered(d, (36, 60), sub, _font(10, bold=True), (248, 250, 252))
    return image_to_v2_jpeg(img)


def _render_sysmon_tile(state: dict[str, Any]) -> bytes:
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
    d.ellipse((19, 19, 53, 53), outline=(30, 41, 59), width=4)
    d.arc((19, 19, 53, 53), start=-90, end=-90 + int(3.6 * ram_pct), fill=acc, width=4)
    _draw_centered(d, (36, 36), f"{ram_used}G", _font(10, bold=True), (248, 250, 252))
    _draw_centered(d, (36, 61), pressure[:8], _font(9, bold=True), acc)
    return image_to_v2_jpeg(img)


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
        self._black_jpeg: bytes = b""
        self._frame = 0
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
        return DeckSettings(
            awake_brightness=max(10, min(100, int(data.get("awake_brightness", 90)))),
            idle_brightness=max(5, min(100, int(data.get("idle_brightness", 55)))),
            quiet_brightness=max(0, min(50, int(data.get("quiet_brightness", 8)))),
            wallpaper_path=wp,
            wallpaper_mode=str(data.get("wallpaper_mode") or "auto").strip().lower(),
        )

    def update_settings(self, **changes: Any) -> dict[str, Any]:
        import json

        with self._lock:
            cur = self._settings
            nxt = DeckSettings(
                awake_brightness=max(10, min(100, int(changes.get("awake_brightness", cur.awake_brightness)))),
                idle_brightness=max(5, min(100, int(changes.get("idle_brightness", cur.idle_brightness)))),
                quiet_brightness=max(0, min(50, int(changes.get("quiet_brightness", cur.quiet_brightness)))),
                wallpaper_path=str(changes.get("wallpaper_path", cur.wallpaper_path)).strip(),
                wallpaper_mode=str(changes.get("wallpaper_mode", cur.wallpaper_mode)).strip().lower(),
            )
            self._settings = nxt
            self._last_brightness = None
            self._last_jpegs.clear()
            self._settings_path.parent.mkdir(parents=True, exist_ok=True)
            self._settings_path.write_text(
                json.dumps(
                    {
                        "awake_brightness": nxt.awake_brightness,
                        "idle_brightness": nxt.idle_brightness,
                        "quiet_brightness": nxt.quiet_brightness,
                        "wallpaper_path": nxt.wallpaper_path,
                        "wallpaper_mode": nxt.wallpaper_mode,
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
        return self.status()

    def _ensure_wallpaper_cache(self) -> list[bytes]:
        wp = self._settings.wallpaper_path
        if wp == self._wallpaper_loaded_from and self._wallpaper_jpegs:
            return self._wallpaper_jpegs
        self._wallpaper_loaded_from = wp
        if wp and Path(wp).expanduser().is_file():
            try:
                self._wallpaper_jpegs = slice_wallpaper_to_keys(wp)
            except Exception:  # noqa: BLE001
                self._wallpaper_jpegs = []
        else:
            self._wallpaper_jpegs = []
        return self._wallpaper_jpegs

    def _get_black_jpeg(self) -> bytes:
        if not self._black_jpeg:
            from PIL import Image

            self._black_jpeg = image_to_v2_jpeg(Image.new("RGB", (KEY_PX, KEY_PX), (0, 0, 0)), quality=80)
        return self._black_jpeg

    def _handle_key_down(self, key_index: int) -> None:
        if not (0 <= key_index < len(DEFAULT_KEY_LAYOUT)):
            return
        action = DEFAULT_KEY_LAYOUT[key_index]
        st = self._last_state or {}
        awake = bool(st.get("droid_awake"))
        estop = bool(st.get("estop_latched"))
        if not awake and action != "droid.wake_ritual" and not (action == "estop.toggle" and estop):
            return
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
            pass

    def _render_tile_for_key(self, key_index: int, state: dict[str, Any], frame: int) -> bytes:
        action = DEFAULT_KEY_LAYOUT[key_index]
        awake = bool(state.get("droid_awake"))
        estop = bool(state.get("estop_latched"))
        if not awake:
            if action == "droid.wake_ritual":
                return _render_wake_tile(state, frame)
            if action == "estop.toggle" and estop:
                return _render_simple_tile("SAFETY", "E-STOP", "LATCHED", "#ef4444", active=True, flash=(frame % 4) < 2)
            if state.get("deck_wallpaper_visible"):
                wps = self._ensure_wallpaper_cache()
                if len(wps) == KEY_COUNT:
                    return wps[key_index]
            return self._get_black_jpeg()

        if state.get("stream_deck_enabled") is False and action not in ("estop.toggle", "system.status", "droid.wake_ritual"):
            return _render_simple_tile("DECK", "LOCKED", "Enable App", "#64748b", active=False)

        if action == "droid.wake_ritual":
            return _render_wake_tile(state, frame)
        if action == "duplex.toggle":
            return _render_mic_tile(state, frame)
        if action == "system.status":
            return _render_sysmon_tile(state)
        if action == "mode.cycle":
            preset = str(state.get("preset") or "assistant").upper()
            acc = "#10b981" if preset == "DROID" else "#06b6d4" if preset == "VOICE" else "#f59e0b" if preset == "PRIVACY" else "#6366f1"
            return _render_simple_tile("MODE", "ASSIST" if preset == "ASSISTANT" else preset, "Tap Switch", acc, active=preset != "PRIVACY")
        if action == "droid.headlights_toggle":
            hl = state.get("headlights") or {}
            ready = bool(hl.get("ready") or hl.get("shortcuts_installed"))
            has_backend = bool(hl.get("shortcuts_installed") or hl.get("homeclaw_available"))
            enabled = bool(hl.get("enabled"))
            lit = bool(hl.get("lit"))
            sub = "SETUP" if not has_backend else "OFFLINE" if not ready else "OPT-IN" if not enabled else "LIVE ON" if lit else "OFF"
            acc = "#fbbf24" if lit else "#ef4444" if (has_backend and not ready) else "#38bdf8" if enabled else "#64748b"
            return _render_simple_tile("LAMP", "LIGHTS", sub, acc, active=lit)
        if action == "droid.look_now":
            return _render_simple_tile("CAMERA", "LOOK", "Inspect" if state.get("camera_awake") else "Wake Cam", "#38bdf8", active=bool(state.get("camera_awake")))
        if action == "voice.interrupt":
            active = bool(state.get("speaking") or (state.get("resources") or {}).get("thinking"))
            return _render_simple_tile("CUT", "STOP", "Speaking" if state.get("speaking") else "Interrupt", "#f97316", active=active)
        if action == "estop.toggle":
            return _render_simple_tile("SAFETY", "E-STOP", "LATCHED" if estop else "SAFE", "#ef4444" if estop else "#64748b", active=estop, flash=estop and (frame % 4) < 2)
        if action == "droid.camera_toggle":
            on = bool(state.get("camera_awake"))
            sub = f"{state.get('faces_count', 0)}F {state.get('objects_count', 0)}O" if on else "PARKED"
            return _render_simple_tile("LINK 2", "CAM", sub, "#22c55e", active=on)
        if action == "droid.live_vision_toggle":
            on = bool(state.get("live_vision_running"))
            return _render_simple_tile("GEMMA", "VISION", f"{state.get('objects_count', 0)} OBJ" if on else "OFF", "#a855f7", active=on)
        if action == "droid.track_toggle":
            on = bool(state.get("tracking"))
            return _render_simple_tile("GIMBAL", "TRACK", "LOCKED" if on else "OFF", "#14b8a6", active=on)
        if action == "watch.toggle":
            wl = state.get("watch_live") or {}
            on = bool(wl.get("running"))
            return _render_simple_tile("AUDIO", "WATCH", f"{wl.get('segments_ingested', 0)} seg" if on else "OFF", "#ec4899", active=on)
        if action == "daily.brief":
            return _render_simple_tile("ASSIST", "BRIEF", "Schedule", "#818cf8", active=False)
        if action == "droid.sleep_mode":
            return _render_simple_tile("PARK", "SLEEP", "Lens -85", "#f59e0b", active=not awake)
        if action == "webui.toggle":
            on = bool(state.get("webui_live"))
            return _render_simple_tile("UI", "WEB UI", f"LIVE ({state.get('webui_clients', 0)})" if on else "OFF", "#3b82f6", active=on)
        return self._get_black_jpeg()

    def _target_brightness(self, state: dict[str, Any]) -> int:
        s = self._settings
        if state.get("droid_awake") or state.get("estop_latched"):
            return s.awake_brightness
        if state.get("deck_wallpaper_visible"):
            return s.idle_brightness
        return s.quiet_brightness

    def start(self) -> dict[str, Any]:
        if self._thread is not None and self._thread.is_alive():
            return self.status()
        self._stop_ev.clear()
        self._hid.open()
        self._thread = threading.Thread(target=self._render_loop, name="jaeger-native-deck", daemon=True)
        self._thread.start()
        return self.status()

    def _render_loop(self) -> None:
        last_poll = 0.0
        while not self._stop_ev.is_set():
            if not self._hid.connected:
                if not self._hid.open():
                    self._stop_ev.wait(3.0)
                    continue
                self._last_jpegs.clear()
                self._last_brightness = None
            now = time.monotonic()
            awake = bool(self._last_state.get("droid_awake"))
            poll_interval = 0.45 if awake else 1.5
            if now - last_poll >= poll_interval:
                try:
                    self._last_state = self._state_provider() or {}
                except Exception:  # noqa: BLE001
                    pass
                last_poll = now
            state = self._last_state
            if state:
                target_b = self._target_brightness(state)
                if target_b != self._last_brightness:
                    if self._hid.set_brightness(target_b):
                        self._last_brightness = target_b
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
            self._stop_ev.wait(0.22 if awake else 0.75)

    def stop(self) -> None:
        self._stop_ev.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._hid.close(blank_hardware=True)

    def status(self) -> dict[str, Any]:
        return {
            "owner": "jaeger_native_hid",
            "hid": self._hid.status(),
            "brightness": self._last_brightness,
            "settings": {
                "awake_brightness": self._settings.awake_brightness,
                "idle_brightness": self._settings.idle_brightness,
                "quiet_brightness": self._settings.quiet_brightness,
                "wallpaper_path": self._settings.wallpaper_path,
                "wallpaper_loaded": bool(self._wallpaper_jpegs) or bool(self._settings.wallpaper_path and Path(self._settings.wallpaper_path).is_file()),
            },
        }
