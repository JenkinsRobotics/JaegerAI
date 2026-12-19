"""Exercise real Gateway registration and rendering without touching the user's hardware."""

from __future__ import annotations

import asyncio
import io
import json
from types import SimpleNamespace

import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.modules import ModuleToggleRegistry
from jaeger_gateway.routes_nexus_compat import register_nexus_compat_routes
from jaeger_hardware.streamdeck_hid import MacIOKitStreamDeckV2
from PIL import Image


class Display:
    def __init__(self):
        self.keys = {}
        self.events = []

    def attach(self, monkeypatch):
        def connect(hid):
            self.events.append("open")
            hid._dev = 1
            hid._connected = True
            self.hid = hid
            return True

        def write(hid, key, data):
            self.keys[key] = Image.open(io.BytesIO(data)).getbbox() is not None
            self.events.append(("key", key))
            return True

        def light(hid, value):
            self.events.append(("brightness", value))
            return True

        monkeypatch.setattr(MacIOKitStreamDeckV2, "open", connect)
        monkeypatch.setattr(MacIOKitStreamDeckV2, "set_key_jpeg", write)
        monkeypatch.setattr(MacIOKitStreamDeckV2, "set_brightness", light)


def make_app(root, voice, coordinator=None, droid=None):
    app = web.Application()
    registry = ModuleToggleRegistry(root)
    store = SimpleNamespace(
        db_path=root / "test.sqlite",
        list_pending_approvals=list,
        main_chat_session=lambda: {"session_id": "test"},
    )
    register_nexus_compat_routes(
        app,
        store=store,
        coordinator=coordinator,
        droid_embodiment=droid,
        hub=None,
        modules_registry=registry,
        policy=GatewayAuthPolicy(allow_loopback_unauthenticated=True),
        headless_voice=voice,
        headlights=SimpleNamespace(status=lambda **_: {}),
    )
    return app, registry


@pytest.mark.asyncio
async def test_idle_camera_ready_is_standby_and_worker_lights_widgets(tmp_path):
    counts = {"running": 0}
    app, _ = make_app(tmp_path, SimpleNamespace(status=dict),
                      SimpleNamespace(activity_counts=lambda: counts),
                      SimpleNamespace(observe=lambda: {"awake": True, "camera": "ready"}))
    assert not (await state(app))["droid_awake"]
    counts["running"] = 1
    assert (await state(app))["droid_awake"]
    counts["running"] = 0
    assert not (await state(app))["droid_awake"]


async def state(app):
    req = make_mocked_request("GET", "/deck/state", app=app)
    req._cache["remote"] = "127.0.0.1"
    route = await app.router.resolve(req)
    return json.loads((await route.handler(req)).body)


async def wait_for(predicate):
    async with asyncio.timeout(4):
        while not predicate():
            await asyncio.sleep(0.025)


@pytest.mark.asyncio
async def test_gateway_uses_voice_as_awake_and_does_not_inherit_legacy_wallpaper(
    tmp_path,
):
    Image.new("RGB", (72, 72), "red").save(tmp_path / "deck-wallpaper.png")
    voice = SimpleNamespace(status=lambda: {"running": True})
    app, _ = make_app(tmp_path, voice)
    st = await state(app)
    assert st["droid_awake"] and not st["camera_awake"]
    assert not st["deck_wallpaper_visible"]
    assert st["native_deck"]["owner"] == "none"


@pytest.mark.asyncio
async def test_native_deck_claims_once_dispatches_on_loop_and_blanks_on_exit(
    tmp_path, monkeypatch
):
    from jaeger_gateway import native_deck

    monkeypatch.setattr(native_deck, "IS_MACOS", True)
    Image.new("RGB", (72, 72), "red").save(tmp_path / "deck-wallpaper.png")
    display = Display()
    display.attach(monkeypatch)
    interrupted = []
    voice = SimpleNamespace(
        running=False,
        interrupt=lambda reason: interrupted.append(reason) or {"ok": True},
    )
    voice.status = lambda: {"running": voice.running}
    app, modules = make_app(tmp_path, voice)
    deck = app[native_deck.NATIVE_DECK]
    await deck.start()
    assert display.events == []  # No local opt-in
    (tmp_path / "native-stream-deck.json").write_text(
        json.dumps(
            {
                "key_layout": ["voice.interrupt"] * 7
                + ["droid.wake_ritual"]
                + ["system.status"] * 7
            }
        )
    )
    try:
        await deck.start()
        await deck.start()
        await wait_for(lambda: len(display.keys) == 15)
        assert display.events.count("open") == 1
        assert {key for key, lit in display.keys.items() if lit} == {7}
        assert (await state(app))["native_deck"]["owner"] == "jaeger_native_hid"
        display.hid._on_key_down(0)
        assert not interrupted
        voice.running = True
        await wait_for(lambda: all(display.keys.values()))
        display.hid._on_key_down(0)
        await wait_for(lambda: interrupted == ["stream_deck"])
        modules.set_module("stream_deck", False)
        await wait_for(lambda: not display.hid.connected)
        assert not any(display.keys.values())
        assert ("brightness", 0) in display.events
        modules.set_module("stream_deck", True)
        await wait_for(lambda: all(display.keys.values()))
    finally:
        await deck.stop()
    assert not display.hid.connected and not any(display.keys.values())
    assert [item[1] for item in display.events if item[0] == "brightness"][-1] == 0
    assert (await state(app))["native_deck"]["owner"] == "none"


@pytest.mark.asyncio
async def test_stop_key_reports_real_governor_state():
    from jaeger_gateway.deck_action_dispatch import dispatch_deck_action
    from jaeger_orchestration.governor import ResourceGovernor

    governor = ResourceGovernor()
    for expected in (True, False):
        _, result = await dispatch_deck_action("estop.toggle", {}, governor=governor)
        assert result["ok"]
        assert result["estop_latched"] is expected
        assert governor.snapshot()["estop_active"] is expected


def test_deleting_active_photo_cannot_restore_unselected_old_wallpaper(tmp_path):
    from jaeger_gateway.nexus_deck_service import delete_wallpaper
    from jaeger_hardware import NativeStreamDeckController

    legacy = tmp_path / "deck-wallpaper.png"
    Image.new("RGB", (72, 72), "red").save(legacy)
    current = tmp_path / "deck-wallpapers" / "new.png"
    current.parent.mkdir()
    Image.new("RGB", (72, 72), "green").save(current)
    controller = NativeStreamDeckController(
        settings_path=tmp_path / "native-stream-deck.json",
        state_provider=dict,
        action_handler=lambda *_: {},
    )
    controller.update_settings(
        wallpaper_path=str(current), wallpaper_gallery=[str(current)]
    )
    result = delete_wallpaper(tmp_path, current.name, controller)
    assert legacy.exists() and result["active_path"] == ""


@pytest.mark.asyncio
async def test_serving_gateway_owns_one_display_and_blanks_before_runtime_close(
    tmp_path, monkeypatch
):
    """Exercise the real two-listener launcher without sockets, hardware, or a live runtime."""
    from jaeger_gateway import native_deck, runtime
    from jaeger_gateway.runtime_modules import serve_launcher

    monkeypatch.setattr(native_deck, "IS_MACOS", True)
    display = Display()
    display.attach(monkeypatch)
    (tmp_path / "native-stream-deck.json").write_text("{}")
    apps = []
    stopped = []

    class Runtime:
        def __init__(self, **kwargs):
            self.auth = GatewayAuthPolicy()
            self.routing = SimpleNamespace(
                load=lambda: SimpleNamespace(routing_mode="test")
            )

        def build_app(self, **kwargs):
            app, _ = make_app(tmp_path, None)
            apps.append(app)
            return app

        def close(self):
            stopped.append(not display.hid.connected and not any(display.keys.values()))

    class Site:
        def __init__(self, *args):
            pass

        async def start(self):
            pass

    class Stop:
        def set(self):
            pass

        async def wait(self):
            await wait_for(lambda: len(display.keys) == 15 and display.keys[7])
            assert len(apps) == 2
            assert (
                apps[0][native_deck.NATIVE_DECK].status()["owner"]
                == "jaeger_native_hid"
            )
            assert apps[1][native_deck.NATIVE_DECK].status()["owner"] == "none"

    monkeypatch.setattr(runtime, "ModularGatewayRuntime", Runtime)
    monkeypatch.setattr(
        runtime, "web", SimpleNamespace(AppRunner=web.AppRunner, TCPSite=Site)
    )
    monkeypatch.setattr(
        runtime,
        "asyncio",
        SimpleNamespace(
            Event=Stop,
            get_running_loop=lambda: SimpleNamespace(
                add_signal_handler=lambda *_: None
            ),
        ),
    )
    monkeypatch.setattr(serve_launcher, "arm_startup_watchdog", lambda **kwargs: None)
    await serve_launcher.run_serve_modular_gateway(
        state_dir=tmp_path,
        workspace=tmp_path,
        static_ui_dir=tmp_path,
        port=45317,
    )
    assert display.events.count("open") == 1
    assert display.events[:18] == [
        "open",
        ("brightness", 0),
        *(("key", i) for i in range(15)),
        ("brightness", 8),
    ]
    assert stopped == [True]
