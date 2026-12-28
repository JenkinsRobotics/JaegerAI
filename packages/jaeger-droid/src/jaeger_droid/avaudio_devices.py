"""CoreAudio HAL device enumeration, routing, and AVAudioEngine availability probes."""

from __future__ import annotations

import logging
import sys
from typing import Any

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)


def _default_coreaudio_device(direction: str) -> int | None:
    """Return the HAL default ID without modifying global routes."""
    import ctypes as c

    class Address(c.Structure):
        _fields_ = [(name, c.c_uint32) for name in ("selector", "scope", "element")]

    def fourcc(value: bytes) -> int:
        return int.from_bytes(value, "big")

    hal = c.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
    addr = Address(fourcc(b"dIn " if direction == "input" else b"dOut"), fourcc(b"glob"), 0)
    size, value = c.c_uint32(4), c.c_uint32()
    status = hal.AudioObjectGetPropertyData(c.c_uint32(1), c.byref(addr), 0, None, c.byref(size), c.byref(value))
    return value.value if status == 0 and value.value else None


def list_coreaudio_devices() -> dict[str, Any]:
    """Enumerate macOS Core Audio HAL devices (non-destructive, zero route mutation)."""
    if sys.platform != "darwin":
        return {"ok": True, "default_input": None, "default_output": None, "devices": []}
    try:
        import ctypes as c
        import objc  # type: ignore

        class Address(c.Structure):
            _fields_ = [(name, c.c_uint32) for name in ("selector", "scope", "element")]

        def fourcc(val: bytes) -> int:
            return int.from_bytes(val, "big")

        hal = c.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")

        def get_u32(obj: int, sel: bytes, scope: bytes = b"glob") -> int | None:
            addr = Address(fourcc(sel), fourcc(scope), 0)
            sz, val = c.c_uint32(4), c.c_uint32()
            st = hal.AudioObjectGetPropertyData(c.c_uint32(obj), c.byref(addr), 0, None, c.byref(sz), c.byref(val))
            return int(val.value) if st == 0 else None

        def get_str(obj: int, sel: bytes) -> str:
            addr = Address(fourcc(sel), fourcc(b"glob"), 0)
            sz, ptr = c.c_uint32(8), c.c_void_p()
            st = hal.AudioObjectGetPropertyData(c.c_uint32(obj), c.byref(addr), 0, None, c.byref(sz), c.byref(ptr))
            if st != 0 or not ptr.value:
                return ""
            return str(objc.objc_object(c_void_p=ptr.value))

        def has_scope(obj: int, scope: bytes) -> bool:
            addr = Address(fourcc(b"stm#"), fourcc(scope), 0)
            sz = c.c_uint32(0)
            st = hal.AudioObjectGetPropertyDataSize(c.c_uint32(obj), c.byref(addr), 0, None, c.byref(sz))
            return st == 0 and sz.value > 0

        addr = Address(fourcc(b"dev#"), fourcc(b"glob"), 0)
        sz = c.c_uint32(0)
        hal.AudioObjectGetPropertyDataSize(1, c.byref(addr), 0, None, c.byref(sz))
        n = sz.value // 4
        ids = (c.c_uint32 * n)()
        hal.AudioObjectGetPropertyData(1, c.byref(addr), 0, None, c.byref(sz), ids)
        def_in = get_u32(1, b"dIn ")
        def_out = get_u32(1, b"dOut")
        devices: list[dict[str, Any]] = []
        for dev_id in ids:
            did = int(dev_id)
            tr = get_u32(did, b"tran")
            tr_str = tr.to_bytes(4, "big").decode("ascii", "replace").strip() if tr else ""
            devices.append({
                "id": did,
                "name": get_str(did, b"lnam") or f"Device {did}",
                "transport": tr_str,
                "is_virtual": tr_str == "virt",
                "has_input": has_scope(did, b"inpt"),
                "has_output": has_scope(did, b"outp"),
                "default_input": did == def_in,
                "default_output": did == def_out,
            })
        return {"ok": True, "default_input": def_in, "default_output": def_out, "devices": devices}
    except Exception as exc:  # noqa: BLE001
        logger.debug("Handled exception in avaudio_devices", exc_info=True)
        return {"ok": False, "error": str(exc), "devices": []}


def find_internal_speaker_device(devices_info: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Return the built-in Mac internal speaker Core Audio device (without touching system defaults)."""
    info = devices_info if isinstance(devices_info, dict) else list_coreaudio_devices()
    devices = info.get("devices") if isinstance(info, dict) else None
    if not isinstance(devices, list):
        return None
    bltn_outputs = [
        d for d in devices
        if isinstance(d, dict)
        and d.get("has_output")
        and not d.get("is_virtual")
        and str(d.get("transport") or "").strip().lower() == "bltn"
    ]
    for d in bltn_outputs:
        if "speaker" in str(d.get("name") or "").lower():
            return d
    return bltn_outputs[0] if bltn_outputs else None


def set_default_coreaudio_output(device_id: int) -> dict[str, Any]:
    """Switch macOS system default Core Audio output device via HAL (for Safari/media; Jaeger voice stays internal)."""
    if sys.platform != "darwin":
        return {"ok": False, "error": "macOS Core Audio only"}
    import ctypes as c

    class Address(c.Structure):
        _fields_ = [(name, c.c_uint32) for name in ("selector", "scope", "element")]

    def fourcc(value: bytes) -> int:
        return int.from_bytes(value, "big")

    info = list_coreaudio_devices()
    devices = info.get("devices") or []
    match = next((d for d in devices if int(d.get("id") or 0) == int(device_id) and d.get("has_output")), None)
    if match is None:
        return {"ok": False, "error": f"No Core Audio output device with id {device_id}", "devices": devices}

    hal = c.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
    addr = Address(fourcc(b"dOut"), fourcc(b"glob"), 0)
    val = c.c_uint32(int(device_id))
    status = hal.AudioObjectSetPropertyData(c.c_uint32(1), c.byref(addr), 0, None, c.c_uint32(4), c.byref(val))
    actual = _default_coreaudio_device("output")
    return {
        "ok": status == 0 and actual == int(device_id),
        "status": int(status),
        "device_id": int(device_id),
        "device_name": str(match.get("name") or ""),
        "default_output": actual,
    }


def avaudio_available() -> bool:
    if np is None:
        return False
    try:
        import AVFoundation  # type: ignore  # noqa: F401
        return hasattr(AVFoundation, "AVAudioEngine")
    except Exception:  # noqa: BLE001
        logger.debug("Handled exception in avaudio_devices", exc_info=True)
        return False


