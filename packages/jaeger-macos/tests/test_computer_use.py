"""Tests for approval-gated macOS ComputerUseController (E-Stop, TCC, guard, dry-run)."""

from __future__ import annotations

from typing import Any

from jaeger_macos import (
    ComputerUseActionResult,
    ComputerUseController,
    MacOSQuartzBackend,
)


class _FakeBackend:
    def __init__(self, *, fail_on: str = "") -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self._fail_on = fail_on

    def _hit(self, action: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((action, payload))
        if self._fail_on == action:
            raise RuntimeError(f"simulated failure on {action}")
        return {"backend_dispatched": action, **payload}

    def capture_screen(
        self,
        *,
        display_id: int = 0,
        region: tuple[int, int, int, int] | None = None,
    ) -> dict[str, Any]:
        return self._hit("capture_screen", {"display_id": display_id, "region": region, "bytes": 4096})

    def read_window(
        self,
        app_name: str,
        *,
        window_title: str = "",
        max_depth: int = 4,
    ) -> dict[str, Any]:
        return self._hit(
            "read_window",
            {
                "app_name": app_name,
                "window_title": window_title,
                "max_depth": max_depth,
                "windows": [{"role": "AXWindow", "title": window_title or "Main"}],
            },
        )

    def click(self, x: float, y: float, *, button: str = "left", clicks: int = 1) -> dict[str, Any]:
        return self._hit("click", {"x": x, "y": y, "button": button, "clicks": clicks})

    def type_text(self, text: str) -> dict[str, Any]:
        return self._hit("type_text", {"chars_typed": len(text)})

    def scroll(
        self,
        delta_x: int,
        delta_y: int,
        *,
        x: float | None = None,
        y: float | None = None,
    ) -> dict[str, Any]:
        return self._hit("scroll", {"delta_x": delta_x, "delta_y": delta_y, "x": x, "y": y})

    def hotkey(self, keys: tuple[str, ...]) -> dict[str, Any]:
        return self._hit("hotkey", {"keys": list(keys)})


def _all_tcc_granted() -> dict[str, bool | None]:
    return {"accessibility": True, "screen_recording": True}


def test_default_dry_run_never_dispatches_to_os_backend() -> None:
    backend = _FakeBackend()
    ctrl = ComputerUseController(tcc_probe=_all_tcc_granted, backend=backend)
    assert ctrl.dry_run is True

    results = [
        ctrl.capture_screen(owner_approved=True),
        ctrl.read_window("Terminal", window_title="Jaeger", owner_approved=True),
        ctrl.click(120, 240, app_name="Terminal", owner_approved=True),
        ctrl.type_text("echo hello", app_name="Terminal", owner_approved=True),
        ctrl.scroll(0, -3, app_name="Terminal", owner_approved=True),
        ctrl.hotkey(["cmd", "k"], app_name="Terminal", owner_approved=True),
    ]
    assert all(isinstance(r, ComputerUseActionResult) and r.ok and r.dry_run for r in results)
    assert backend.calls == []
    assert len(ctrl.audit_log) == 6
    assert all(rec.execution["status"] == "dry_run" for rec in ctrl.audit_log)
    assert all(rec.business_verification["status"] == "unverified" for rec in ctrl.audit_log)


def test_explicit_owner_approval_is_mandatory_for_every_action() -> None:
    backend = _FakeBackend()
    ctrl = ComputerUseController(dry_run=False, tcc_probe=_all_tcc_granted, backend=backend)

    blocked = [
        ctrl.capture_screen(),
        ctrl.read_window("Terminal"),
        ctrl.click(10, 20, app_name="Terminal"),
        ctrl.type_text("hello", app_name="Terminal"),
        ctrl.scroll(0, -1, app_name="Terminal"),
        ctrl.hotkey(["cmd", "c"], app_name="Terminal"),
    ]
    assert all(not r.ok and "owner_approved" in r.blocked_reason for r in blocked)
    assert backend.calls == []
    assert len(ctrl.audit_log) == 6
    assert all(rec.authorization["allowed"] is False for rec in ctrl.audit_log)


def test_estop_latch_fails_closed_and_requires_owner_release() -> None:
    backend = _FakeBackend()
    ctrl = ComputerUseController(dry_run=False, tcc_probe=_all_tcc_granted, backend=backend)

    ctrl.latch_estop("hardware_button")
    assert ctrl.is_estop_latched() is True
    res = ctrl.click(50, 50, app_name="Terminal", owner_approved=True)
    assert res.ok is False
    assert "E-Stop" in res.blocked_reason
    assert backend.calls == []

    # Release without owner approval fails closed.
    assert ctrl.release_estop() is False
    assert ctrl.is_estop_latched() is True

    # Release with explicit owner approval restores operation.
    assert ctrl.release_estop(owner_approved=True) is True
    assert ctrl.is_estop_latched() is False
    ok_res = ctrl.click(50, 50, app_name="Terminal", owner_approved=True)
    assert ok_res.ok is True
    assert len(backend.calls) == 1


def test_external_estop_probe_failure_fails_closed() -> None:
    backend = _FakeBackend()

    def _broken_estop() -> bool:
        raise RuntimeError("estop bus offline")

    ctrl = ComputerUseController(
        dry_run=False,
        estop_check=_broken_estop,
        tcc_probe=_all_tcc_granted,
        backend=backend,
    )
    assert ctrl.is_estop_latched() is True
    res = ctrl.read_window("Terminal", owner_approved=True)
    assert res.ok is False
    assert "E-Stop" in res.blocked_reason
    assert backend.calls == []


def test_tcc_availability_gates_screen_recording_and_accessibility_separately() -> None:
    backend = _FakeBackend()
    tcc_state: dict[str, bool | None] = {"accessibility": False, "screen_recording": True}
    ctrl = ComputerUseController(dry_run=False, tcc_probe=lambda: tcc_state, backend=backend)

    cap = ctrl.capture_screen(owner_approved=True)
    assert cap.ok is True
    click_denied = ctrl.click(10, 10, app_name="Terminal", owner_approved=True)
    assert click_denied.ok is False
    assert "accessibility" in click_denied.blocked_reason

    # Undeterminable (None) screen_recording fails closed.
    tcc_state["screen_recording"] = None
    tcc_state["accessibility"] = True
    cap_none = ctrl.capture_screen(owner_approved=True)
    assert cap_none.ok is False
    assert "screen_recording" in cap_none.blocked_reason
    assert ctrl.read_window("Terminal", owner_approved=True).ok is True

    # Raising TCC probe fails closed.
    broken = ComputerUseController(
        dry_run=False,
        tcc_probe=lambda: (_ for _ in ()).throw(OSError("tcc unavailable")),
        backend=backend,
    )
    res = broken.click(10, 10, app_name="Terminal", owner_approved=True)
    assert res.ok is False
    assert "TCC probe failed" in res.blocked_reason


def test_sensitive_apps_and_window_titles_are_blocked_fail_closed() -> None:
    backend = _FakeBackend()
    ctrl = ComputerUseController(dry_run=False, tcc_probe=_all_tcc_granted, backend=backend)

    assert ctrl.click(10, 10, app_name="1Password", owner_approved=True).ok is False
    assert ctrl.type_text("secret", app_name="Keychain Access", owner_approved=True).ok is False
    assert ctrl.read_window("System Settings", owner_approved=True).ok is False
    assert ctrl.click(10, 10, app_name="Safari", window_title="1Password Vault", owner_approved=True).ok is False
    assert ctrl.capture_screen(window_title="Recovery Key Export", owner_approved=True).ok is False
    assert backend.calls == []


def test_live_backend_dispatch_separates_delivery_from_verification_and_avoids_text_leak() -> None:
    backend = _FakeBackend()
    ctrl = ComputerUseController(dry_run=False, tcc_probe=_all_tcc_granted, backend=backend)

    r_cap = ctrl.capture_screen(display_id=1, region=(0, 0, 800, 600), owner_approved=True)
    r_win = ctrl.read_window("Terminal", window_title="Build", max_depth=3, owner_approved=True)
    r_clk = ctrl.click(300, 400, app_name="Terminal", button="right", clicks=2, owner_approved=True)
    r_typ = ctrl.type_text("sensitive-inline-value", app_name="Terminal", owner_approved=True)
    r_scr = ctrl.scroll(0, -5, app_name="Terminal", x=300, y=400, owner_approved=True)
    r_key = ctrl.hotkey(["Cmd", "Shift", "P"], app_name="Terminal", owner_approved=True)

    assert all(r.ok and not r.dry_run for r in (r_cap, r_win, r_clk, r_typ, r_scr, r_key))
    assert [name for name, _ in backend.calls] == [
        "capture_screen",
        "read_window",
        "click",
        "type_text",
        "scroll",
        "hotkey",
    ]
    # Typed plaintext must not appear in the audit model_decision.
    type_rec = ctrl.audit_log[3]
    assert "sensitive-inline-value" not in str(type_rec.to_dict())
    assert type_rec.model_decision["char_count"] == len("sensitive-inline-value")
    # Delivery never auto-verifies business completion.
    assert type_rec.execution["status"] == "delivered"
    assert type_rec.business_verification["status"] == "unverified"
    type_rec.mark_verified(evidence="terminal_prompt_updated")
    assert type_rec.business_verification["status"] == "verified"

    snap = ctrl.status()
    assert snap["dry_run"] is False
    assert snap["estop_latched"] is False
    assert snap["audit_count"] == 6
    assert snap["tcc"]["accessibility"]["granted"] is True


def test_input_validation_and_backend_error_handling() -> None:
    backend = _FakeBackend(fail_on="click")
    ctrl = ComputerUseController(dry_run=False, tcc_probe=_all_tcc_granted, backend=backend)

    assert ctrl.capture_screen(region=(0, 0, 0, 100), owner_approved=True).ok is False
    assert ctrl.click(1, 1, app_name="Terminal", button="invalid", owner_approved=True).ok is False
    assert ctrl.type_text("", app_name="Terminal", owner_approved=True).ok is False
    assert ctrl.scroll(0, 0, app_name="Terminal", owner_approved=True).ok is False
    assert ctrl.hotkey([], app_name="Terminal", owner_approved=True).ok is False

    err = ctrl.click(5, 5, app_name="Terminal", owner_approved=True)
    assert err.ok is False
    assert "simulated failure on click" in err.blocked_reason
    assert isinstance(MacOSQuartzBackend(), MacOSQuartzBackend)
