"""Tests for dedicated 24-LED circular ring driver (JP01 dual side rings & E-Stop dim/lock)."""

from __future__ import annotations

import struct

import pytest

from jaeger_hardware import (
    CRCFrameCodec,
    DEFAULT_LED_COUNT,
    DEFAULT_RING_IDS,
    ESTOP_MAX_BRIGHTNESS,
    VALID_LED_STATES,
    DryRunLEDTransport,
    DryRunSerialTransport,
    EStopLatch,
    LEDRingDriver,
    LEDTransportPort,
    SerialLEDTransport,
    encode_led_ring_serial_frame,
    generate_led_ring_pixels,
)


def test_deterministic_24_led_frame_generators_for_all_states() -> None:
    seen_frames: dict[str, tuple[tuple[int, int, int], ...]] = {}
    for state in VALID_LED_STATES:
        f1 = generate_led_ring_pixels(state, tick=3, led_count=DEFAULT_LED_COUNT, brightness=0.8)
        f2 = generate_led_ring_pixels(state, tick=3, led_count=DEFAULT_LED_COUNT, brightness=0.8)
        assert f1 == f2, f"state {state!r} must be deterministic"
        assert len(f1) == 24
        for r, g, b in f1:
            assert 0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255
        seen_frames[state] = f1

    # Every cognitive/voice state produces a distinct pattern
    assert len(set(seen_frames.values())) == len(VALID_LED_STATES)

    # Speaking responds to amplitude
    quiet = generate_led_ring_pixels("speaking", tick=2, amplitude=0.0, brightness=1.0)
    loud = generate_led_ring_pixels("speaking", tick=2, amplitude=1.0, brightness=1.0)
    assert sum(sum(px) for px in loud) > sum(sum(px) for px in quiet)

    # E-Stop frame is strictly dim red (zero green & blue channels)
    estop_px = generate_led_ring_pixels("estop", tick=0, brightness=1.0)
    assert all(g == 0 and b == 0 for _r, g, b in estop_px)
    assert max(r for r, _g, _b in estop_px) <= round(255 * ESTOP_MAX_BRIGHTNESS)

    with pytest.raises(ValueError, match="Unsupported LED ring state"):
        generate_led_ring_pixels("disco_mode")


def test_serial_frame_encoder_binary_and_ascii() -> None:
    pixels = generate_led_ring_pixels("listening", tick=1, led_count=24, brightness=0.5)

    bin_frame = encode_led_ring_serial_frame(pixels, ring_index=1, brightness=0.5, protocol="binary")
    assert len(bin_frame) == 3 + 24 * 3
    ring_idx, count, b_u8 = struct.unpack(">BBB", bin_frame[:3])
    assert ring_idx == 1 and count == 24 and 126 <= b_u8 <= 129
    assert tuple(bin_frame[3:6]) == pixels[0]

    ascii_frame = encode_led_ring_serial_frame(pixels, ring_index=0, brightness=0.5, protocol="ascii")
    text = ascii_frame.decode("ascii")
    assert text.startswith("LR[0,24,") and text.endswith("]\n")
    hex_body = text[len("LR[0,24,") : -2]
    assert len(hex_body) == 24 * 3 * 2

    with pytest.raises(ValueError, match="Unsupported LED serial protocol"):
        encode_led_ring_serial_frame(pixels, protocol="xml")


def test_dual_24_led_driver_dry_run_and_estop_fail_closed_override() -> None:
    latch = EStopLatch()
    transport = DryRunLEDTransport()
    assert isinstance(transport, LEDTransportPort)

    driver = LEDRingDriver(
        led_count=24,
        ring_ids=DEFAULT_RING_IDS,
        transport=transport,
        estop_latch=latch,
        brightness=0.9,
    )
    assert driver.led_count == 24
    assert driver.ring_ids == ("left", "right")

    # Normal dual-ring update
    res = driver.apply_state("thinking", tick=4)
    assert len(res) == 2
    assert [r["frame"]["ring_id"] for r in res] == ["left", "right"]
    assert all(r["frame"]["state"] == "thinking" and r["frame"]["estop_override"] is False for r in res)
    assert all(r["transport"]["ok"] is True and r["transport"]["dry_run"] is True for r in res)
    assert len(transport.sent_frames()) == 2

    # Engaging EStopLatch IMMEDIATELY triggers L1 stop hook -> dimmed red lock on both rings!
    latch.engage("bench_safety_stop", source="operator")
    assert driver.estop_active is True
    assert len(transport.sent_frames()) == 4
    estop_emitted = transport.sent_frames()[-2:]
    assert all(fr.state == "estop" and fr.estop_override is True for fr in estop_emitted)
    assert all(fr.brightness <= ESTOP_MAX_BRIGHTNESS for fr in estop_emitted)

    # Attempting to set bright "happy" while E-Stop is latched is overridden fail-closed!
    blocked = driver.apply_state("happy", tick=5, brightness=1.0)
    assert all(r["frame"]["requested_state"] == "happy" for r in blocked)
    assert all(r["frame"]["state"] == "estop" and r["frame"]["estop_override"] is True for r in blocked)
    assert all(r["frame"]["brightness"] <= ESTOP_MAX_BRIGHTNESS for r in blocked)
    last_frame = transport.sent_frames()[-1]
    assert all(g == 0 and b == 0 for _r, g, b in last_frame.pixels)

    # Clear (all zeros) remains permitted during E-Stop
    cleared = driver.clear()
    assert all(r["transport"]["ok"] is True for r in cleared)
    assert all(px == (0, 0, 0) for px in transport.sent_frames()[-1].pixels)

    # Operator release restores bright cognitive states
    latch.release(source="operator")
    restored = driver.apply_state("happy", tick=6, brightness=0.85)
    assert all(r["frame"]["state"] == "happy" and r["frame"]["estop_override"] is False for r in restored)
    assert restored[0]["frame"]["brightness"] == 0.85

    # Local estop lock refuses non-operator release
    driver.engage_estop_lock()
    assert driver.estop_active is True
    with pytest.raises(PermissionError):
        driver.release_estop_lock(source="agent")
    driver.release_estop_lock(source="operator")
    assert driver.estop_active is False


def test_led_ring_serial_transport_integration_and_fail_closed_probe() -> None:
    latch = EStopLatch()
    codec = CRCFrameCodec()
    serial_tx = DryRunSerialTransport(port="dry-run://jp01-leds", estop_latch=latch, codec=codec)
    led_tx = SerialLEDTransport(serial_tx)
    driver = LEDRingDriver(
        led_count=24,
        ring_ids=("left",),
        transport=led_tx,
        estop_latch=latch,
        serial_protocol="binary",
    )

    out = driver.apply_state("speaking", tick=2, amplitude=0.7)
    assert out[0]["transport"]["ok"] is True
    wire = serial_tx.sent_wire_frames()[-1]
    decoded = codec.decode(wire)
    assert decoded.opcode == 0x20
    assert len(decoded.payload) == 3 + 24 * 3

    # Under E-Stop, dimmed lock frame is still allowed through SerialLEDTransport so operator sees red lock
    latch.engage("fault", source="operator")
    assert serial_tx.sent_receipts()[-1].ok is True
    assert driver.status()["current_state"] == "estop"

    # Faulty estop_check callable fails CLOSED
    def broken_check() -> bool:
        raise RuntimeError("sensor_bus_dead")

    safe_driver = LEDRingDriver(estop_check=broken_check)
    frame = safe_driver.render_frame("listening", brightness=1.0)
    assert frame.estop_override is True
    assert frame.state == "estop"
    assert frame.brightness <= ESTOP_MAX_BRIGHTNESS
