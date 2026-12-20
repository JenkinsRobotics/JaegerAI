"""No Apple Home or physical sensor I/O in these tests."""

import asyncio
import time
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from jaeger_gateway.deck_action_dispatch import dispatch_deck_action
from jaeger_gateway.runtime_modules.tool_apple_integration import desk_light_tool


def runtime():
    cam = {"camera": "streaming", "awake": True, "last_capture_at": time.time()}
    mic = {
        "running": True,
        "muted": False,
        "duplex": {
            "running": True,
            "simulated": False,
            "handle_open": True,
            "muted": False,
            "input_callbacks": 4,
            "last_input_age_s": 0.04,
        },
    }
    return NS(
        droid=NS(observe=lambda: cam),
        headless_voice=NS(status=lambda: mic),
        governor=NS(estop_active=False),
        modules=NS(is_enabled=lambda _: True),
        estop_latch=NS(engaged=False),
    )


@pytest.mark.parametrize(
    "action", ["droid.wake_ritual", "duplex.toggle", "droid.headlights_toggle"]
)
def test_commands_cannot_light_a_ready_camera_or_mic_alone(action):
    light = Mock(lit=False)
    light.set_power.return_value = {"ok": True}
    light.status.return_value = {"lit": False}
    voice = NS(running=False, start=lambda **_: {"ok": True})
    asyncio.run(
        dispatch_deck_action(
            action,
            {},
            headless_voice=voice,
            headlights=light,
            droid_actor=lambda *_: {"ok": True, "awake": True, "camera": "ready"},
        )
    )
    light.set_power.assert_not_called()


@pytest.mark.parametrize(
    "case",
    [
        "both",
        "mic_only",
        "camera_only",
        "muted",
        "simulated",
        "stalled_mic",
        "stalled_cam",
        "opening",
        "ready",
        "stopped",
        "sleep",
        "estop",
        "disabled",
        "missing",
        "paused",
        "no_callbacks",
    ],
)
def test_live_voice_indicator(case):
    from jaeger_gateway.capture_indicator import capturing

    rt = runtime()
    cam, voice = rt.droid.observe(), rt.headless_voice.status()
    dup = voice["duplex"]
    if case == "mic_only":
        cam.update(camera="parked", awake=False)
    if case == "camera_only":
        voice["running"] = False
    if case == "muted":
        voice["muted"] = True
    if case == "simulated":
        dup["simulated"] = True
    if case == "stalled_mic":
        dup["last_input_age_s"] = 5
    if case == "stalled_cam":
        cam["last_capture_at"] -= 5
    if case == "opening":
        dup["handle_open"] = False
    if case == "ready":
        cam["camera"] = "ready"
    if case == "stopped":
        dup["running"] = False
    if case == "sleep":
        cam["sleeping"] = True
    if case == "estop":
        rt.estop_latch.engaged = True
    if case == "disabled":
        rt.modules.is_enabled = lambda _: False
    if case == "missing":
        dup.pop("last_input_age_s")
    if case == "paused":
        cam["paused"] = True
    if case == "no_callbacks":
        dup["input_callbacks"] = 0
    assert capturing(rt) is (case in {"both", "mic_only", "ready", "stalled_cam", "paused", "sleep"})


def test_auto_indicator_recovers_and_forces_off_at_shutdown():
    from jaeger_gateway.capture_indicator import HeadlightsController

    rt = runtime()
    writes = []
    lamp = HeadlightsController(rt)
    lamp._power = lambda on: writes.append(on) or on
    lamp._read = lambda: writes[-1]
    lamp.sync()
    lamp.sync()
    assert writes == [True]
    rt.headless_voice.status()["muted"] = True
    lamp.sync()
    assert writes == [True, False]
    rt.headless_voice.status()["muted"] = False
    lamp.sync()
    lamp.stop()
    lamp.sync()
    assert writes == [True, False, True, False]
    assert lamp.status()["lit"] is False


def test_unreachable_never_reports_verified_off():
    from jaeger_gateway.capture_indicator import HeadlightsController

    lamp = HeadlightsController(runtime())
    lamp._power = Mock(side_effect=OSError("unreachable"))
    lamp._managed = True
    lamp.stop()
    lamp._power.assert_called_with(False)
    assert lamp.status()["lit"] is None and not lamp.status()["ready"]


@pytest.mark.parametrize("action", ["on", "off", "status"])
def test_desk_light_cannot_override_indicator(action):
    from jaeger_gateway.capture_indicator import HeadlightsController

    rt = runtime()
    rt.headlights = HeadlightsController(rt)
    rt.headlights._power = Mock()
    result = desk_light_tool(rt, {"action": action})
    assert result["ok"] is (action == "status")
    rt.headlights._power.assert_not_called()


def test_unused_indicator_never_writes_on_bind_failure():
    from jaeger_gateway.capture_indicator import HeadlightsController

    lamp = HeadlightsController(runtime())
    lamp._power = Mock()
    lamp.stop()
    lamp._power.assert_not_called()


def test_enabled_indicator_stops_even_if_no_first_sample(monkeypatch):
    from jaeger_gateway.capture_indicator import HeadlightsController

    lamp = HeadlightsController(runtime())
    lamp._power = Mock(return_value=False)
    monkeypatch.setattr("jaeger_gateway.capture_indicator.sys.platform", "darwin")
    monkeypatch.setattr(lamp, "_run", lambda: None)
    lamp.start()
    lamp.stop()
    lamp.stop()
    lamp._power.assert_called_once_with(False)


@pytest.mark.parametrize("simulated", [True, False])
def test_camera_hub_cannot_gate_live_voice(simulated):
    from jaeger_gateway.capture_indicator import capturing

    rt = runtime()
    rt.droid.observe()["camera"] = "ready"
    state = {
        "simulated": simulated,
        "handle_open": True,
        "running": True,
        "frames_captured": 1,
        "last_frame_age_s": 0.2,
    }
    rt.camera_hub = NS(running=True, status=lambda: state)
    assert capturing(rt)
    state["last_frame_age_s"] = 4
    assert capturing(rt)


@pytest.mark.parametrize("fresh", [True, False])
def test_only_a_fresh_readback_confirms_shutdown(fresh, monkeypatch):
    import json

    from jaeger_gateway.capture_indicator import HeadlightsController

    lamp = HeadlightsController(runtime())
    lamp.cli = "fixture"
    lamp._managed = True
    reply = {
        "reachable": True,
        "refreshed": fresh,
        "services": [{"characteristics": [{"name": "power", "value": "false"}]}],
    }
    run = Mock(
        side_effect=[
            NS(returncode=0, stdout=""),
            NS(returncode=0, stdout=json.dumps(reply)),
        ]
    )
    monkeypatch.setattr("jaeger_gateway.capture_indicator.subprocess.run", run)
    lamp.stop()
    assert [c.args[0] for c in run.call_args_list] == [
        ["fixture", "set", lamp.accessory, "power", "false", "--json"],
        ["fixture", "get", lamp.accessory, "--json"],
    ]
    assert lamp.lit is (False if fresh else None)


@pytest.mark.parametrize("on", [True, False])
def test_independent_read_rejects_stale_then_recovers_without_rewriting(on):
    from jaeger_gateway.capture_indicator import HeadlightsController

    rt = runtime()
    rt.headless_voice.status()["muted"] = not on
    lamp = HeadlightsController(rt)
    ack = dict(verified=True, reachable=True, characteristic="power", value=on)
    stale = dict(reachable=True, refreshed=False,
                 services=[{"characteristics": [{"name": "power", "value": on}]}])
    lamp._call = Mock(side_effect=[ack, stale, dict(stale, refreshed=True)])
    lamp.sync()
    assert lamp.status()["lit"] is None
    assert lamp.status()["verification"] == "stale"
    assert lamp.status()["homeclaw_reachable"] is None
    lamp._next_check = 0
    lamp.sync()
    assert lamp.status()["lit"] is on
    assert [c.args[0] for c in lamp._call.call_args_list] == ["set", "get", "get"]


def test_transient_failure_rechecks_before_retry_and_expires(monkeypatch):
    from jaeger_gateway.capture_indicator import HeadlightsController

    now = [100.0]
    monkeypatch.setattr("jaeger_gateway.capture_indicator.time.monotonic", lambda: now[0])
    lamp = HeadlightsController(runtime())
    lamp._power = Mock(side_effect=[OSError("not reachable"), True])
    lamp._read = Mock(return_value=False)
    lamp.sync()
    assert lamp.status()["verification"] == "unreachable"
    lamp.sync()
    assert lamp._power.call_count == 1
    now[0] += 4
    lamp.sync()
    assert lamp._power.call_count == 2 and lamp.status()["lit"] is True
    now[0] += 60
    assert lamp.status()["verification"] == "stale"
    assert lamp.status()["power"] is None
    assert lamp.status()["last_verified_power"] is True


def test_unverified_targeted_power_requires_fresh_read():
    from jaeger_gateway.capture_indicator import HeadlightsController

    lamp = HeadlightsController(runtime())
    lamp._call = Mock(
        side_effect=[
            {
                "verified": False,
                "value": "false",
                "reachable": True,
                "characteristic": "power",
            },
            OSError("failed refresh"),
        ]
    )
    lamp.sync(shutdown=True)
    assert lamp.lit is None and lamp.last_error == "failed refresh"
