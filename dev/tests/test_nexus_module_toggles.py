"""Tests for Nexus Screen hot module toggles and Stream Deck live sync/lockout."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from jaeger_ai.interfaces.nexus.serve import Screen
from jaeger_gateway import ModuleToggleRegistry


class _FakeGateway:
    def __init__(self, tmp_path: Path) -> None:
        self.reg = ModuleToggleRegistry(tmp_path)
        self.estop = False

    def call(self, method: str, path: str, body: dict | None = None, timeout: float = 2.0):  # noqa: ARG002
        if method == "GET" and path == "/v1/system/modules":
            return 200, self.reg.snapshot()
        if method == "POST" and path == "/v1/system/modules":
            payload = body or {}
            if payload.get("cycle_preset"):
                snap, changed = self.reg.cycle_preset()
            elif payload.get("preset"):
                snap, changed = self.reg.apply_preset(str(payload["preset"]))
            elif payload.get("module"):
                en = payload.get("enabled")
                snap, changed = self.reg.set_module(str(payload["module"]), None if en is None else bool(en))
            else:
                return 400, {"ok": False, "error": "bad payload"}
            return 200, {**snap, "changed": changed, "side_effects": {}}
        if method == "POST" and path == "/v1/system/estop":
            self.estop = bool((body or {}).get("active", True))
            return 200, {"ok": True, "estop_active": self.estop}
        if method == "GET" and path == "/v1/droid/status":
            return 200, {"awake": False, "sleeping": True, "estop_active": self.estop, "pose": {}}
        return 200, {}


def _make_screen(tmp_path: Path) -> tuple[Screen, _FakeGateway, list[str]]:
    gw = _FakeGateway(tmp_path)
    bridge = SimpleNamespace(gw=gw, session="sess_test", ready=True, subs=set(), send=lambda op: {"ok": True, "op": op})
    actions = SimpleNamespace()
    screen = Screen(bridge, actions, {"name": "Jaeger", "faces": []}, port=0)

    calls: list[str] = []

    class _FakeDuplex:
        running = False

        def status(self):
            return {"audio": {"available": True, "voice_processing_aec": True, "vad_state": "off", "playing": False}}

        def start(self):
            calls.append("duplex.start")
            self.running = True
            return {"ok": True}

        def stop(self):
            calls.append("duplex.stop")
            self.running = False
            return {"ok": True}

        def toggle(self):
            return self.stop() if self.running else self.start()

        def speak_direct(self, _text: str):
            return {"ok": True}

    class _FakeWatch:
        def __init__(self):
            self.running = True

        def status(self):
            return {"running": self.running}

        def stop(self):
            calls.append("watch.stop")
            self.running = False
            return {"ok": True}

    screen.host_duplex = _FakeDuplex()  # type: ignore[assignment]
    screen.watch_live = _FakeWatch()  # type: ignore[assignment]
    return screen, gw, calls


def test_nexus_hot_module_toggles_and_stream_deck_lockout(tmp_path: Path) -> None:
    screen, _gw, calls = _make_screen(tmp_path)
    try:
        st0 = screen.deck_state()
        assert st0["preset"] == "assistant"
        assert st0["stream_deck_enabled"] is True

        # Cycle Assistant -> Voice starts local full-duplex voice cleanly
        c1 = screen.deck_action("mode.cycle")
        assert c1["ok"] is True
        assert c1["preset"] == "voice"
        assert "duplex.start" in calls
        assert screen.host_duplex.running is True

        # Switch to Privacy stops duplex + watch_with_me cleanly without restarting Nexus
        c2 = screen.set_modules({"preset": "privacy"})
        assert c2["ok"] is True
        assert c2["preset"] == "privacy"
        assert "duplex.stop" in calls
        assert screen.host_duplex.running is False

        # Disable Stream Deck from the app -> physical deck actions lock out safely
        lock_res = screen.set_modules({"module": "stream_deck", "enabled": False})
        assert lock_res["ok"] is True
        assert screen.deck_state()["stream_deck_enabled"] is False

        blocked = screen.deck_action("duplex.toggle")
        assert blocked["ok"] is False
        assert blocked["error"] == "stream_deck_disabled"

        # Safety E-Stop and status remain accessible even when Stream Deck controls are locked
        estop_res = screen.deck_action("estop.toggle")
        assert estop_res["ok"] is True
        assert estop_res["action"] == "estop.restart"
        assert estop_res["estop_latched"] is True
        assert estop_res["standby_reset"] is True
        # E-Stop resets all inputs to privacy/everything-off standby and stops voice/watch
        assert screen.deck_state()["preset"] == "privacy"
        assert screen.host_duplex.running is False
        assert screen.watch_live.running is False

        # Re-enable Stream Deck from the app -> controls work again
        screen.set_modules({"module": "stream_deck", "enabled": True})
        assert screen.deck_state()["stream_deck_enabled"] is True

        # Headlights are opt-in and fail-closed by default (never switch smart plug unconfirmed)
        hl_blocked = screen.deck_action("droid.headlights_toggle")
        assert hl_blocked["ok"] is False
        assert hl_blocked["error"] == "headlights_disabled"
    finally:
        screen.http.server_close()
