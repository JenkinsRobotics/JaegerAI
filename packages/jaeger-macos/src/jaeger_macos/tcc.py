"""Pure macOS TCC permission diagnostics & prompt helpers."""

from __future__ import annotations

import ctypes
import sys
import threading
from collections.abc import Callable

from .appleevents import run_applescript
import logging

logger = logging.getLogger(__name__)


class _AEDesc(ctypes.Structure):
    _fields_ = [("descriptor_type", ctypes.c_uint32), ("data_handle", ctypes.c_void_p)]


def request_automation_permission(bundle_id: str) -> dict[str, object]:
    """Ask macOS to let the current signed app automate ``bundle_id``."""
    target = (bundle_id or "").strip()
    if sys.platform != "darwin":
        return {"ok": False, "error": "Automation permission is only available on macOS"}
    if not target.startswith("com.apple.") or len(target) > 128:
        return {"ok": False, "error": "A supported Apple application bundle identifier is required"}
    try:
        framework = ctypes.CDLL(
            "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
        )
        create = framework.AECreateDesc
        create.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.c_long, ctypes.POINTER(_AEDesc)]
        create.restype = ctypes.c_int32
        determine = framework.AEDeterminePermissionToAutomateTarget
        determine.argtypes = [ctypes.POINTER(_AEDesc), ctypes.c_uint32, ctypes.c_uint32, ctypes.c_bool]
        determine.restype = ctypes.c_int32
        dispose = framework.AEDisposeDesc
        dispose.argtypes = [ctypes.POINTER(_AEDesc)]
        dispose.restype = ctypes.c_int32
        raw = target.encode("utf-8")
        buffer = ctypes.create_string_buffer(raw)
        desc = _AEDesc()
        # typeApplicationBundleID == 'bund'; typeWildCard == '****'.
        status = int(create(0x62756E64, buffer, len(raw), ctypes.byref(desc)))
        if status != 0:
            return {"ok": False, "status": status, "error": f"AECreateDesc failed ({status})"}
        try:
            status = int(determine(ctypes.byref(desc), 0x2A2A2A2A, 0x2A2A2A2A, True))
        finally:
            dispose(ctypes.byref(desc))
        if status == 0:
            return {"ok": True, "status": 0, "bundle_id": target}
        message = "Automation access was not granted"
        if status == -1743:
            message += "; enable Jaeger AI for this app in System Settings > Privacy & Security > Automation"
        return {"ok": False, "status": status, "bundle_id": target, "error": message}
    except Exception as exc:  # noqa: BLE001
        logger.debug("request_automation_permission: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def request_device_permission(kind: str) -> dict[str, object]:
    """Request one app-owned capture/control permission from macOS."""
    permission = (kind or "").strip().lower()
    if sys.platform != "darwin":
        return {"ok": False, "error": "Device permissions are only available on macOS"}
    try:
        if permission == "accessibility":
            import ApplicationServices as ax

            trusted = bool(ax.AXIsProcessTrustedWithOptions({ax.kAXTrustedCheckOptionPrompt: True}))
            return {"ok": trusted, "permission": permission, "allowed": trusted}
        if permission == "screen_recording":
            import Quartz

            allowed = bool(Quartz.CGPreflightScreenCaptureAccess() or Quartz.CGRequestScreenCaptureAccess())
            return {"ok": allowed, "permission": permission, "allowed": allowed}
        if permission == "camera":
            import AVFoundation

            media = AVFoundation.AVMediaTypeVideo
            status = int(AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(media))
            if status == 3:  # AVAuthorizationStatusAuthorized
                return {"ok": True, "permission": permission, "allowed": True}
            if status in (1, 2):  # restricted / denied
                return {"ok": False, "permission": permission, "allowed": False}
            done = threading.Event()
            result = {"allowed": False}

            def completed(granted: bool) -> None:
                result["allowed"] = bool(granted)
                done.set()

            AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(media, completed)
            done.wait(30)
            return {"ok": bool(result["allowed"]), "permission": permission, "allowed": bool(result["allowed"])}
        return {"ok": False, "error": f"Unsupported device permission: {permission}"}
    except Exception as exc:  # noqa: BLE001
        logger.debug("request_device_permission: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
        return {"ok": False, "permission": permission, "error": f"{type(exc).__name__}: {exc}"}


def probe_tcc_status(*, fda_probe: Callable[[], bool | None] | None = None) -> dict[str, bool | None]:
    """Read-only TCC grant state; ``None`` = undeterminable. Never prompts."""
    if sys.platform != "darwin":
        return {}
    out: dict[str, bool | None] = {}
    try:
        import ApplicationServices as _AX
        out["accessibility"] = bool(_AX.AXIsProcessTrusted())
    except Exception as exc:  # noqa: BLE001 — PyObjC missing
        logger.debug("probe_tcc_status: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
        out["accessibility"] = None
    try:
        import Quartz
        out["screen_recording"] = bool(Quartz.CGPreflightScreenCaptureAccess())
    except Exception as exc:  # noqa: BLE001
        logger.debug("probe_tcc_status: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
        out["screen_recording"] = None
    if fda_probe is not None:
        try:
            out["full_disk_access"] = fda_probe()
        except Exception as exc:  # noqa: BLE001
            logger.debug("probe_tcc_status: boundary catch (%s): %s", type(exc).__name__, exc, exc_info=True)
            out["full_disk_access"] = None
    return out


def request_tcc_permissions(
    *,
    automation_targets: tuple[str, ...] = ("System Events", "Finder"),
    fda_probe: Callable[[], bool | None] | None = None,
) -> dict[str, bool | None]:
    """Trigger OS TCC prompts once, then return :func:`probe_tcc_status`."""
    if sys.platform != "darwin":
        return {}
    try:
        import ApplicationServices as _AX
        _AX.AXIsProcessTrustedWithOptions({_AX.kAXTrustedCheckOptionPrompt: True})
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
    try:
        import Quartz
        Quartz.CGRequestScreenCaptureAccess()
    except Exception:  # noqa: BLE001
        logger.debug("Suppressed exception", exc_info=True)
    for target in automation_targets:
        run_applescript(
            f'tell application "{target}" to count windows',
            timeout_seconds=15.0,
            target="tcc",
        )
    return probe_tcc_status(fda_probe=fda_probe)
