"""Unit tests for native Stream Deck V2 USB HID packet encoding, wallpaper slicing, and controller."""

from __future__ import annotations

import struct
from pathlib import Path

from PIL import Image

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
