"""Approval-gated macOS desktop ComputerUseController with E-Stop, TCC, and dry-run safety.

Enforces four fail-closed gates before any desktop read or input action:
1. Operator E-Stop latch must be clear (fail-closed if external check fails).
2. Explicit ``owner_approved=True`` must be supplied.
3. Target app & window title must pass ``check_app_automation_allowed``.
4. Required macOS TCC permission (``screen_recording`` or ``accessibility``) must be granted.

Defaults to ``dry_run=True`` so tests and previews NEVER emit live OS input events.
Every attempted call records a 4-stage ``ComputerUseAuditRecord`` separating delivery
from verified business completion.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import logging
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Iterable, Mapping, Protocol, Sequence

from .computer_guard import (
    ComputerUseAuditRecord,
    ComputerUseDecision,
    check_app_automation_allowed,
)
from .tcc import probe_tcc_status

logger = logging.getLogger(__name__)

_VALID_MOUSE_BUTTONS = frozenset({"left", "right", "middle"})


@dataclass(frozen=True)
class ComputerUseActionResult:
    """Structured result for one gated macOS computer-use action."""

    ok: bool
    action: str
    dry_run: bool
    app_name: str = ""
    blocked_reason: str = ""
    data: dict[str, Any] = field(default_factory=dict)
    audit_record: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class ComputerUseBackend(Protocol):
    """Pluggable OS execution backend so tests stay deterministic with zero physical input."""

    def capture_screen(self, *, display_id: int = 0, region: tuple[int, int, int, int] | None = None) -> dict[str, Any]: ...
    def read_window(self, app_name: str, *, window_title: str = "", max_depth: int = 4) -> dict[str, Any]: ...
    def click(self, x: float, y: float, *, button: str = "left", clicks: int = 1) -> dict[str, Any]: ...
    def type_text(self, text: str) -> dict[str, Any]: ...
    def scroll(self, delta_x: int, delta_y: int, *, x: float | None = None, y: float | None = None) -> dict[str, Any]: ...
    def hotkey(self, keys: tuple[str, ...]) -> dict[str, Any]: ...


class MacOSQuartzBackend:
    """Lazy macOS Quartz / Accessibility / screencapture backend (never used in dry-run)."""

    def _require_darwin(self) -> None:
        if sys.platform != "darwin":
            raise RuntimeError("MacOSQuartzBackend is only supported on macOS (darwin)")

    def capture_screen(
        self, *, display_id: int = 0, region: tuple[int, int, int, int] | None = None
    ) -> dict[str, Any]:
        self._require_darwin()
        out_path = Path(tempfile.gettempdir()) / f"jaeger_cu_capture_{int(time.time() * 1000)}.png"
        cmd = ["screencapture", "-x"]
        if display_id > 0:
            cmd.extend(["-D", str(int(display_id))])
        if region is not None:
            rx, ry, rw, rh = (int(v) for v in region)
            cmd.extend(["-R", f"{rx},{ry},{rw},{rh}"])
        cmd.append(str(out_path))
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10.0, check=False)
        if proc.returncode != 0 or not out_path.is_file():
            raise RuntimeError(f"screencapture failed (exit {proc.returncode}): {proc.stderr.strip()}")
        return {
            "path": str(out_path),
            "bytes": out_path.stat().st_size,
            "display_id": int(display_id),
            "region": list(region) if region is not None else None,
        }

    def read_window(self, app_name: str, *, window_title: str = "", max_depth: int = 4) -> dict[str, Any]:
        self._require_darwin()
        import ApplicationServices as ax  # type: ignore[import-not-found]
        from AppKit import NSWorkspace  # type: ignore[import-not-found]

        pid = None
        for app in NSWorkspace.sharedWorkspace().runningApplications():
            if str(app.localizedName() or "").strip().lower() == app_name.strip().lower():
                pid = int(app.processIdentifier())
                break
        if pid is None:
            raise LookupError(f"running application not found: {app_name}")
        app_el = ax.AXUIElementCreateApplication(pid)
        err, windows = ax.AXUIElementCopyAttributeValue(app_el, "AXWindows", None)
        if err != 0 or not windows:
            return {"app_name": app_name, "pid": pid, "windows": [], "max_depth": max_depth}
        nodes: list[dict[str, Any]] = []
        for win in list(windows)[:12]:
            _, title = ax.AXUIElementCopyAttributeValue(win, "AXTitle", None)
            t_str = str(title or "")
            if window_title and window_title.lower() not in t_str.lower():
                continue
            nodes.append({"role": "AXWindow", "title": t_str})
        return {"app_name": app_name, "pid": pid, "windows": nodes, "max_depth": max_depth}

    def click(self, x: float, y: float, *, button: str = "left", clicks: int = 1) -> dict[str, Any]:
        self._require_darwin()
        import Quartz  # type: ignore[import-not-found]

        btn_map = {
            "left": (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp, Quartz.kCGMouseButtonLeft),
            "right": (Quartz.kCGEventRightMouseDown, Quartz.kCGEventRightMouseUp, Quartz.kCGMouseButtonRight),
            "middle": (Quartz.kCGEventOtherMouseDown, Quartz.kCGEventOtherMouseUp, Quartz.kCGMouseButtonCenter),
        }
        down_ev, up_ev, cg_btn = btn_map[button]
        pt = (float(x), float(y))
        for count in range(1, max(1, int(clicks)) + 1):
            for ev_type in (down_ev, up_ev):
                ev = Quartz.CGEventCreateMouseEvent(None, ev_type, pt, cg_btn)
                Quartz.CGEventSetIntegerValueField(ev, Quartz.kCGMouseEventClickState, count)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        return {"x": float(x), "y": float(y), "button": button, "clicks": int(clicks)}

    def type_text(self, text: str) -> dict[str, Any]:
        self._require_darwin()
        import Quartz  # type: ignore[import-not-found]

        for ch in text:
            for key_down in (True, False):
                ev = Quartz.CGEventCreateKeyboardEvent(None, 0, key_down)
                Quartz.CGEventKeyboardSetUnicodeString(ev, len(ch), ch)
                Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        return {"chars_typed": len(text)}

    def scroll(
        self, delta_x: int, delta_y: int, *, x: float | None = None, y: float | None = None
    ) -> dict[str, Any]:
        self._require_darwin()
        import Quartz  # type: ignore[import-not-found]

        if x is not None and y is not None:
            move = Quartz.CGEventCreateMouseEvent(
                None, Quartz.kCGEventMouseMoved, (float(x), float(y)), Quartz.kCGMouseButtonLeft
            )
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, move)
        ev = Quartz.CGEventCreateScrollWheelEvent(
            None, Quartz.kCGScrollEventUnitLine, 2, int(delta_y), int(delta_x)
        )
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        return {"delta_x": int(delta_x), "delta_y": int(delta_y), "x": x, "y": y}

    def hotkey(self, keys: tuple[str, ...]) -> dict[str, Any]:
        self._require_darwin()
        import Quartz  # type: ignore[import-not-found]

        mod_flags = {
            "cmd": Quartz.kCGEventFlagMaskCommand,
            "command": Quartz.kCGEventFlagMaskCommand,
            "shift": Quartz.kCGEventFlagMaskShift,
            "alt": Quartz.kCGEventFlagMaskAlternate,
            "option": Quartz.kCGEventFlagMaskAlternate,
            "ctrl": Quartz.kCGEventFlagMaskControl,
            "control": Quartz.kCGEventFlagMaskControl,
        }
        flags = 0
        non_mods = [k.strip().lower() for k in keys if k.strip().lower() not in mod_flags]
        for k in keys:
            flags |= mod_flags.get(k.strip().lower(), 0)
        target_key = non_mods[-1] if non_mods else ""
        for key_down in (True, False):
            ev = Quartz.CGEventCreateKeyboardEvent(None, 0, key_down)
            if target_key:
                Quartz.CGEventKeyboardSetUnicodeString(ev, len(target_key), target_key)
            Quartz.CGEventSetFlags(ev, flags)
            Quartz.CGEventPost(Quartz.kCGHIDEventTap, ev)
        return {"keys": list(keys)}


class ComputerUseController:
    """Fail-closed, approval-gated macOS desktop automation controller."""

    def __init__(
        self,
        *,
        dry_run: bool = True,
        estop_latched: bool = False,
        estop_check: Callable[[], bool] | None = None,
        tcc_probe: Callable[[], Mapping[str, bool | None]] | None = None,
        backend: ComputerUseBackend | None = None,
        extra_deny_apps: Iterable[str] = (),
        extra_deny_titles: Iterable[str] = (),
    ) -> None:
        self._lock = threading.RLock()
        self._dry_run = bool(dry_run)
        self._estop_latched = bool(estop_latched)
        self._estop_reason = "initial_estop_latch" if estop_latched else ""
        self._estop_check = estop_check
        self._tcc_probe = tcc_probe or probe_tcc_status
        self._backend: ComputerUseBackend = backend or MacOSQuartzBackend()
        self._extra_deny_apps = tuple(extra_deny_apps)
        self._extra_deny_titles = tuple(extra_deny_titles)
        self._audit_log: list[ComputerUseAuditRecord] = []

    @property
    def dry_run(self) -> bool:
        return self._dry_run

    @property
    def audit_log(self) -> tuple[ComputerUseAuditRecord, ...]:
        with self._lock:
            return tuple(self._audit_log)

    def latch_estop(self, reason: str = "operator_estop") -> None:
        with self._lock:
            self._estop_latched = True
            self._estop_reason = (reason or "operator_estop").strip()

    def release_estop(self, *, owner_approved: bool = False) -> bool:
        if owner_approved is not True:
            return False
        with self._lock:
            self._estop_latched = False
            self._estop_reason = ""
            return True

    def is_estop_latched(self) -> bool:
        with self._lock:
            if self._estop_latched:
                return True
        if self._estop_check is None:
            return False
        try:
            return bool(self._estop_check())
        except Exception:  # noqa: BLE001
            logger.exception("External E-Stop probe failed; failing closed")
            return True

    def check_tcc(self, permission: str) -> tuple[bool, str]:
        """Verify required TCC permission via ``jaeger_macos.tcc`` (fail-closed)."""
        try:
            status = dict(self._tcc_probe() or {})
        except Exception:  # noqa: BLE001
            logger.exception("TCC status probe failed; failing closed")
            return False, f"TCC probe failed for required permission '{permission}' (fail-closed)"
        granted = status.get(permission)
        if granted is True:
            return True, "granted"
        if granted is False:
            return False, f"macOS TCC permission '{permission}' is denied"
        return False, f"macOS TCC permission '{permission}' is unavailable or undeterminable (fail-closed)"

    def status(self) -> dict[str, Any]:
        acc_ok, acc_msg = self.check_tcc("accessibility")
        scr_ok, scr_msg = self.check_tcc("screen_recording")
        return {
            "dry_run": self._dry_run,
            "estop_latched": self.is_estop_latched(),
            "estop_reason": self._estop_reason,
            "tcc": {
                "accessibility": {"granted": acc_ok, "detail": acc_msg},
                "screen_recording": {"granted": scr_ok, "detail": scr_msg},
            },
            "audit_count": len(self.audit_log),
        }

    def _record_and_block(
        self,
        *,
        action: str,
        app_name: str,
        model_decision: dict[str, Any],
        owner_approved: bool,
        reason: str,
    ) -> ComputerUseActionResult:
        rec = ComputerUseAuditRecord(
            action=action,
            target_app=app_name,
            model_decision=model_decision,
            authorization={"owner_approved": bool(owner_approved), "allowed": False, "reason": reason},
        )
        rec.mark_failed(error=reason)
        with self._lock:
            self._audit_log.append(rec)
        return ComputerUseActionResult(
            ok=False, action=action, dry_run=self._dry_run, app_name=app_name,
            blocked_reason=reason, audit_record=rec.to_dict(),
        )

    def _preflight(
        self,
        *,
        app_name: str,
        window_title: str,
        required_tcc: str,
        owner_approved: bool,
        allow_empty_app: bool = False,
    ) -> tuple[bool, str, ComputerUseDecision | None]:
        if self.is_estop_latched():
            return False, f"blocked by E-Stop latch ({self._estop_reason or 'latched'})", None
        if owner_approved is not True:
            return False, "explicit owner_approved=True is required (fail-closed)", None
        decision: ComputerUseDecision | None = None
        if app_name.strip() or not allow_empty_app:
            decision = check_app_automation_allowed(
                app_name, window_title=window_title,
                extra_deny_apps=self._extra_deny_apps, extra_deny_titles=self._extra_deny_titles,
            )
            if not decision.allowed:
                return False, decision.reason, decision
        elif window_title.strip():
            decision = check_app_automation_allowed(
                "Desktop", window_title=window_title,
                extra_deny_apps=self._extra_deny_apps, extra_deny_titles=self._extra_deny_titles,
            )
            if not decision.allowed:
                return False, decision.reason, decision
        tcc_ok, tcc_reason = self.check_tcc(required_tcc)
        if not tcc_ok:
            return False, tcc_reason, decision
        return True, "allowed", decision

    def _execute_gated(
        self,
        *,
        action: str,
        app_name: str,
        window_title: str,
        required_tcc: str,
        owner_approved: bool,
        model_decision: dict[str, Any],
        dispatch: Callable[[], dict[str, Any]],
        allow_empty_app: bool = False,
    ) -> ComputerUseActionResult:
        allowed, reason, decision = self._preflight(
            app_name=app_name, window_title=window_title, required_tcc=required_tcc,
            owner_approved=owner_approved, allow_empty_app=allow_empty_app,
        )
        if not allowed:
            return self._record_and_block(
                action=action, app_name=app_name, model_decision=model_decision,
                owner_approved=owner_approved, reason=reason,
            )
        rec = ComputerUseAuditRecord(
            action=action,
            target_app=app_name or "Desktop",
            model_decision=model_decision,
            authorization={
                "owner_approved": True,
                "allowed": True,
                "tcc": required_tcc,
                "guard": decision.to_dict() if decision is not None else {"allowed": True},
            },
        )
        if self._dry_run:
            rec.execution = {"status": "dry_run", "details": "simulated (dry_run=True; no OS event sent)"}
            with self._lock:
                self._audit_log.append(rec)
            return ComputerUseActionResult(
                ok=True, action=action, dry_run=True, app_name=rec.target_app,
                data={"simulated": True, **model_decision}, audit_record=rec.to_dict(),
            )
        try:
            payload = dict(dispatch() or {})
        except Exception as exc:  # noqa: BLE001
            logger.exception("ComputerUseController action '%s' failed during backend execution", action)
            rec.mark_failed(error=f"{type(exc).__name__}: {exc}")
            with self._lock:
                self._audit_log.append(rec)
            return ComputerUseActionResult(
                ok=False, action=action, dry_run=False, app_name=rec.target_app,
                blocked_reason=f"backend execution error: {type(exc).__name__}: {exc}",
                audit_record=rec.to_dict(),
            )
        rec.mark_delivered(details=f"{action}_dispatched")
        with self._lock:
            self._audit_log.append(rec)
        return ComputerUseActionResult(
            ok=True, action=action, dry_run=False, app_name=rec.target_app,
            data=payload, audit_record=rec.to_dict(),
        )

    def capture_screen(
        self, *, app_name: str = "", window_title: str = "", display_id: int = 0,
        region: tuple[int, int, int, int] | None = None, owner_approved: bool = False,
    ) -> ComputerUseActionResult:
        if region is not None and (len(region) != 4 or region[2] <= 0 or region[3] <= 0):
            return self._record_and_block(
                action="capture_screen", app_name=app_name,
                model_decision={"display_id": display_id, "region": region},
                owner_approved=owner_approved, reason="capture region must be (x, y, width>0, height>0)",
            )
        return self._execute_gated(
            action="capture_screen", app_name=app_name, window_title=window_title,
            required_tcc="screen_recording", owner_approved=owner_approved, allow_empty_app=True,
            model_decision={"display_id": int(display_id), "region": list(region) if region else None},
            dispatch=lambda: self._backend.capture_screen(display_id=int(display_id), region=region),
        )

    def read_window(
        self, app_name: str, *, window_title: str = "", max_depth: int = 4, owner_approved: bool = False
    ) -> ComputerUseActionResult:
        depth = max(1, min(int(max_depth), 12))
        return self._execute_gated(
            action="read_window", app_name=app_name, window_title=window_title,
            required_tcc="accessibility", owner_approved=owner_approved,
            model_decision={"app_name": app_name, "window_title": window_title, "max_depth": depth},
            dispatch=lambda: self._backend.read_window(app_name, window_title=window_title, max_depth=depth),
        )

    def click(
        self, x: float, y: float, *, app_name: str, window_title: str = "",
        button: str = "left", clicks: int = 1, owner_approved: bool = False,
    ) -> ComputerUseActionResult:
        btn = (button or "").strip().lower()
        if btn not in _VALID_MOUSE_BUTTONS or int(clicks) < 1 or int(clicks) > 3:
            return self._record_and_block(
                action="click", app_name=app_name,
                model_decision={"x": x, "y": y, "button": btn, "clicks": clicks},
                owner_approved=owner_approved,
                reason="invalid mouse button or click count (allowed: left/right/middle, clicks 1..3)",
            )
        return self._execute_gated(
            action="click", app_name=app_name, window_title=window_title,
            required_tcc="accessibility", owner_approved=owner_approved,
            model_decision={"x": float(x), "y": float(y), "button": btn, "clicks": int(clicks)},
            dispatch=lambda: self._backend.click(float(x), float(y), button=btn, clicks=int(clicks)),
        )

    def type_text(
        self, text: str, *, app_name: str, window_title: str = "", owner_approved: bool = False
    ) -> ComputerUseActionResult:
        if not isinstance(text, str) or not text:
            return self._record_and_block(
                action="type_text", app_name=app_name, model_decision={"char_count": 0},
                owner_approved=owner_approved, reason="non-empty text string is required",
            )
        return self._execute_gated(
            action="type_text", app_name=app_name, window_title=window_title,
            required_tcc="accessibility", owner_approved=owner_approved,
            model_decision={"char_count": len(text)},
            dispatch=lambda: self._backend.type_text(text),
        )

    def scroll(
        self, delta_x: int = 0, delta_y: int = 0, *, app_name: str, window_title: str = "",
        x: float | None = None, y: float | None = None, owner_approved: bool = False,
    ) -> ComputerUseActionResult:
        if int(delta_x) == 0 and int(delta_y) == 0:
            return self._record_and_block(
                action="scroll", app_name=app_name, model_decision={"delta_x": 0, "delta_y": 0},
                owner_approved=owner_approved, reason="scroll requires non-zero delta_x or delta_y",
            )
        return self._execute_gated(
            action="scroll", app_name=app_name, window_title=window_title,
            required_tcc="accessibility", owner_approved=owner_approved,
            model_decision={"delta_x": int(delta_x), "delta_y": int(delta_y), "x": x, "y": y},
            dispatch=lambda: self._backend.scroll(int(delta_x), int(delta_y), x=x, y=y),
        )

    def hotkey(
        self, keys: Sequence[str], *, app_name: str, window_title: str = "", owner_approved: bool = False
    ) -> ComputerUseActionResult:
        cleaned = tuple(str(k).strip().lower() for k in (keys or ()) if str(k or "").strip())
        if not cleaned or len(cleaned) > 6:
            return self._record_and_block(
                action="hotkey", app_name=app_name, model_decision={"keys": list(cleaned)},
                owner_approved=owner_approved, reason="hotkey requires 1..6 non-empty key tokens",
            )
        return self._execute_gated(
            action="hotkey", app_name=app_name, window_title=window_title,
            required_tcc="accessibility", owner_approved=owner_approved,
            model_decision={"keys": list(cleaned)},
            dispatch=lambda: self._backend.hotkey(cleaned),
        )


__all__ = ["ComputerUseActionResult", "ComputerUseBackend", "ComputerUseController", "MacOSQuartzBackend"]
