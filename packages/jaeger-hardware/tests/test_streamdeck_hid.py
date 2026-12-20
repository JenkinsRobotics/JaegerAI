"""Unit tests for native Stream Deck V2 USB HID packet encoding, wallpaper slicing, and controller."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest

from jaeger_hardware.streamdeck_hid import (
    DEFAULT_KEY_LAYOUT,
    KEY_COUNT,
    KEY_PX,
    NativeStreamDeckController,
    encode_v2_brightness_report,
    encode_v2_key_packets,
    slice_wallpaper_to_keys,
)


def test_v2_brightness_and_key_packet_encoding() -> None:
    rep = encode_v2_brightness_report(75)
    assert len(rep) == 32
    assert rep[:3] == bytes([0x03, 0x08, 75])
    assert encode_v2_brightness_report(-10)[2] == 0
    assert encode_v2_brightness_report(250)[2] == 100

    payload = b"A" * 2500
    pkts = encode_v2_key_packets(7, payload)
    assert len(pkts) == 3
    assert all(len(p) == 1024 for p in pkts)
    # Check headers: page 0 (not last), page 1 (not last), page 2 (last)
    h0 = struct.unpack("<BBBBHH", pkts[0][:8])
    h2 = struct.unpack("<BBBBHH", pkts[2][:8])
    assert h0 == (0x02, 0x07, 7, 0, 1016, 0)
    assert h2 == (0x02, 0x07, 7, 1, 2500 - 2032, 2)


def test_wallpaper_slicing_and_controller_settings_and_brightness(tmp_path: Path) -> None:
    Image = pytest.importorskip("PIL.Image")
    wp = tmp_path / "wall.png"
    Image.new("RGB", (800, 480), (40, 120, 200)).save(wp, format="PNG")
    tiles = slice_wallpaper_to_keys(wp)
    assert len(tiles) == KEY_COUNT
    assert all(t.startswith(b"\xff\xd8") for t in tiles)  # JPEG SOI marker

    actions_called: list[str] = []
    ctrl = NativeStreamDeckController(
        state_provider=lambda: {
            "droid_awake": False,
            "quiet_hours": False,
            "deck_wallpaper_visible": True,
            "estop_latched": False,
        },
        action_handler=lambda act, _args: (actions_called.append(act), {"ok": True})[1],
        settings_path=tmp_path / "streamdeck.json",
        default_wallpaper=wp,
    )
    assert DEFAULT_KEY_LAYOUT[7] == "droid.wake_ritual"
    # Idle wallpaper daytime brightness vs quiet DND brightness vs awake brightness
    assert ctrl._target_brightness({"droid_awake": False, "deck_wallpaper_visible": True}) == 55
    assert ctrl._target_brightness({"droid_awake": False, "deck_wallpaper_visible": False}) == 8
    assert ctrl._target_brightness({"droid_awake": True, "deck_wallpaper_visible": False}) == 90

    # Idle daytime tile 0 uses wallpaper slice; key 7 renders center WAKE iris
    t0 = ctrl._render_tile_for_key(0, {"droid_awake": False, "deck_wallpaper_visible": True}, 1)
    assert t0 == tiles[0]
    t7 = ctrl._render_tile_for_key(7, {"droid_awake": False, "deck_wallpaper_visible": True}, 1)
    assert t7 != tiles[7] and t7.startswith(b"\xff\xd8")

    # Quiet DND hours renders pure black tile on non-wake keys
    t0_quiet = ctrl._render_tile_for_key(0, {"droid_awake": False, "deck_wallpaper_visible": False, "quiet_hours": True}, 1)
    assert t0_quiet != tiles[0]

    # Persist custom brightness settings
    st = ctrl.update_settings(awake_brightness=100, quiet_brightness=0)
    assert st["settings"]["awake_brightness"] == 100
    assert st["settings"]["quiet_brightness"] == 0
    assert (tmp_path / "streamdeck.json").is_file()


def test_droid_cockpit_tiles_slideshow_and_custom_key_layout(tmp_path: Path) -> None:
    Image = pytest.importorskip("PIL.Image")
    wp1 = tmp_path / "photo1.png"
    wp2 = tmp_path / "photo2.png"
    Image.new("RGB", (600, 360), (20, 90, 180)).save(wp1, format="PNG")
    Image.new("RGB", (600, 360), (200, 110, 30)).save(wp2, format="PNG")

    actions_called: list[str] = []
    ctrl = NativeStreamDeckController(
        state_provider=lambda: {"droid_awake": True},
        action_handler=lambda act, _args: (actions_called.append(act), {"ok": True})[1],
        settings_path=tmp_path / "deck_cockpit.json",
        default_wallpaper=wp1,
    )

    # Verify 3-row default Droid Cockpit includes autonomy, approvals, combined eyes, screen, audio_out
    assert DEFAULT_KEY_LAYOUT[1] == "autonomy.cycle"
    assert DEFAULT_KEY_LAYOUT[2] == "approvals.approve_next"
    assert DEFAULT_KEY_LAYOUT[6] == "droid.eyes_cycle"
    assert DEFAULT_KEY_LAYOUT[7] == "droid.wake_ritual"
    assert DEFAULT_KEY_LAYOUT[9] == "screen.toggle"
    assert DEFAULT_KEY_LAYOUT[12] == "audio.output_toggle"

    awake_state = {
        "droid_awake": True,
        "preset": "droid",
        "camera_awake": True,
        "tracking": True,
        "screen_input_enabled": True,
        "autonomy": {"score": 72, "level": 3, "label": "COPILOT"},
        "approvals": {"pending_count": 2},
        "audio_output": {"short_label": "LG DISP", "is_internal": False},
        "inputs": {"screen": {"live": True}},
        "resources": {"ram_used_gb": 14.2, "ram_pct": 44, "gpu_pct": 12, "pressure_level": "nominal"},
    }
    for k in range(KEY_COUNT):
        jpg = ctrl._render_tile_for_key(k, awake_state, frame=3)
        assert jpg.startswith(b"\xff\xd8")

    # Stealth black mode keeps non-wake keys black even when deck_wallpaper_visible is True
    ctrl.update_settings(standby_mode="black")
    assert ctrl._target_brightness({"droid_awake": False, "deck_wallpaper_visible": True}) == 8
    t0_black = ctrl._render_tile_for_key(0, {"droid_awake": False, "deck_wallpaper_visible": True}, frame=1)
    assert t0_black == ctrl._get_black_jpeg()

    # Slideshow mode + custom key_layout persist across reloads
    custom_layout = list(DEFAULT_KEY_LAYOUT)
    custom_layout[0] = "daily.brief"
    custom_layout[14] = "none"
    ctrl.update_settings(
        standby_mode="slideshow",
        slideshow_interval_s=30,
        wallpaper_gallery=[str(wp1), str(wp2)],
        key_layout=custom_layout,
    )
    ctrl2 = NativeStreamDeckController(
        state_provider=lambda: {"droid_awake": False},
        action_handler=lambda act, _args: {"ok": True},
        settings_path=tmp_path / "deck_cockpit.json",
        default_wallpaper=wp1,
    )
    st2 = ctrl2.status()["settings"]
    assert st2["standby_mode"] == "slideshow"
    assert st2["slideshow_interval_s"] == 30
    assert st2["key_layout"][0] == "daily.brief"
    assert st2["key_layout"][14] == "none"
    assert len(st2["wallpaper_gallery"]) == 2


def test_denied_exclusive_open_does_not_fall_back_to_shared(monkeypatch):
    from unittest.mock import MagicMock
    from jaeger_hardware.streamdeck_hid import MacIOKitStreamDeckV2

    hid = MacIOKitStreamDeckV2()
    hid._cf = MagicMock()
    hid._iokit = MagicMock()
    hid._cf.CFSetGetCount.return_value = 1
    hid._cf.CFSetGetValues.side_effect = lambda _, arr: arr.__setitem__(0, 42)
    hid._iokit.IOHIDManagerOpen.return_value = 0
    hid._iokit.IOHIDDeviceOpen.side_effect = lambda dev, flags: -1 if flags else 0
    monkeypatch.setattr(hid, "_load_frameworks", lambda: None)
    monkeypatch.setattr(hid, "_start_reader", lambda: None)
    assert not hid.open()
    assert hid._iokit.IOHIDDeviceOpen.called
    assert all(call.args[1] == 1 for call in hid._iokit.IOHIDDeviceOpen.call_args_list)
    assert not hid.connected
