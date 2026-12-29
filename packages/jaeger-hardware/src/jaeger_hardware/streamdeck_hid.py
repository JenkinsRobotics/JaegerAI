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

from .streamdeck_protocol import (
    AVAILABLE_KEY_ACTIONS,
    COLS,
    DEFAULT_KEY_LAYOUT,
    DeckSettings,
    ELGATO_VENDOR_ID,
    KEY_COUNT,
    KEY_PX,
    ROWS,
    STREAMDECK_V2_PIDS,
    VALID_KEY_ACTION_IDS,
    _normalize_key_layout,
    encode_v2_brightness_report,
    encode_v2_key_packets,
    image_to_v2_jpeg,
    slice_wallpaper_to_keys,
)
from .streamdeck_tiles import (
    _draw_centered,
    _font,
    _hex_rgb,
    _render_approvals_tile,
    _render_audio_out_tile,
    _render_autonomy_tile,
    _render_camera_tile,
    _render_eyes_tile,
    _render_mic_tile,
    _render_screen_tile,
    _render_simple_tile,
    _render_sysmon_tile,
    _render_track_tile,
    _render_wake_tile,
)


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
            except (OSError, ValueError) as exc:
                logger.debug("_load_settings: suppressed %s: %s", type(exc).__name__, exc)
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
            except Exception as exc:  # noqa: BLE001
                logger.debug("_ensure_wallpaper_cache: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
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
