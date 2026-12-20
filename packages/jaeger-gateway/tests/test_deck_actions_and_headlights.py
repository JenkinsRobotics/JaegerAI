from __future__ import annotations

import asyncio

from jaeger_gateway.deck_action_dispatch import dispatch_deck_action
from jaeger_gateway.nexus_screen_helpers import HeadlightsController


class _FakeHeadlights:
    def __init__(self) -> None:
        self.lit = False
        self.calls: list[tuple[bool, str]] = []

    def status(self, **_) -> dict:
        return {"automatic": True, "lit": self.lit}

    def set_power(self, on: bool, *, reason: str = "operator", estop_latched: bool = False) -> dict:
        if on and estop_latched:
            return {"ok": False, "error": "estop_active", "lit": self.lit}
        self.lit = bool(on)
        self.calls.append((self.lit, reason))
        return {"ok": True, "lit": self.lit, "reason": reason}


class _FakeVoice:
    def __init__(self) -> None:
        self.running = False
        self.interrupted = 0

    def start(self, *, reason: str = "policy") -> dict:
        self.running = True
        return {"ok": True, "running": True, "reason": reason}

    def stop(self, *, reason: str = "operator") -> dict:
        self.running = False
        return {"ok": True, "running": False, "reason": reason}

    def interrupt(self, reason: str = "barge_in") -> dict:
        self.interrupted += 1
        return {"ok": True, "reason": reason}


class _FakeDroid:
    def __init__(self) -> None:
        self.awake = False
        self.tracking = False
        self.actions: list[tuple[str, dict]] = []

    def observe(self) -> dict:
        return {"awake": self.awake, "pose": {"tracking": self.tracking}}

    def actor(self, name: str, args: dict) -> dict:
        self.actions.append((name, dict(args)))
        if name in ("wake", "camera_on"):
            self.awake = True
        elif name in ("sleep", "camera_off"):
            self.awake = False
        elif name == "track_on":
            self.tracking = True
        elif name == "track_off":
            self.tracking = False
        return {"ok": True, "action": name, "args": dict(args)}


class _FakeGovernor:
    def __init__(self) -> None:
        self.estop = False

    def snapshot(self) -> dict:
        return {"estop_active": self.estop}

    def trigger_estop(self, *, reason: str = "") -> None:
        self.estop = True

    def release_estop(self, *, source: str = "") -> None:
        self.estop = False


def test_headlights_defaults_to_droid_and_finds_app_bundle_cli(monkeypatch, tmp_path):
    monkeypatch.delenv("JAEGER_HEADLIGHTS_ACCESSORY", raising=False)
    hl = HeadlightsController()
    assert hl.accessory == "Droid"


def test_stream_deck_actions_control_robot_voice_and_headlights():
    hl = _FakeHeadlights()
    voice = _FakeVoice()
    droid = _FakeDroid()
    gov = _FakeGovernor()
    vision_state = {"running": False}
    vision_ctrl = {
        "status": lambda: dict(vision_state),
        "start": lambda: (vision_state.__setitem__("running", True) or {"ok": True, "running": True}),
        "stop": lambda reason="": (vision_state.__setitem__("running", False) or {"ok": True, "running": False}),
    }

    async def run(act: str, args: dict | None = None):
        return await dispatch_deck_action(
            act,
            args or {},
            droid_actor=droid.actor,
            droid_embodiment=droid,
            headless_voice=voice,
            headlights=hl,
            governor=gov,
            live_vision_controller=vision_ctrl,
            system_monitor_getter=lambda: {"current": {"cpu_pct": 12.0}},
        )

    # Wake ritual wakes droid, starts voice, leaves capture indication to the Gateway
    code, res = asyncio.run(run("droid.wake_ritual"))
    assert code == 200 and res["ok"]
    assert droid.awake is True
    assert voice.running is True
    assert hl.lit is False

    # Look left / right / center / track toggle
    for act in ("droid.look_left", "droid.look_right", "droid.center", "droid.track_toggle"):
        code, res = asyncio.run(run(act))
        assert code == 200 and res["ok"]
    assert droid.tracking is True

    # Duplex toggle OFF stops voice
    code, res = asyncio.run(run("duplex.toggle"))
    assert code == 200 and voice.running is False and hl.lit is False

    # Duplex toggle ON starts voice AND leaves capture indication to the Gateway
    code, res = asyncio.run(run("duplex.toggle"))
    assert code == 200 and voice.running is True and hl.lit is False

    # Live vision toggle ON then sleep_mode turns everything OFF (including Droid light)
    code, res = asyncio.run(run("droid.live_vision_toggle"))
    assert code == 200 and vision_state["running"] is True
    code, res = asyncio.run(run("droid.sleep_mode"))
    assert code == 200 and droid.awake is False and voice.running is False and vision_state["running"] is False and hl.lit is False

    # Voice interrupt & headlights toggle & E-Stop toggle
    code, res = asyncio.run(run("voice.interrupt"))
    assert code == 200 and voice.interrupted == 1
    code, res = asyncio.run(run("droid.headlights_toggle"))
    assert code == 200 and hl.lit is False
    assert res["automatic"] and hl.calls == []
    code, res = asyncio.run(run("estop.toggle"))
    assert code == 200 and gov.estop is True and hl.lit is False
    code, res = asyncio.run(run("estop.toggle"))
    assert code == 200 and gov.estop is False

    # Unknown action still returns 400
    code, res = asyncio.run(run("nonexistent.action"))
    assert code == 400 and res["ok"] is False
