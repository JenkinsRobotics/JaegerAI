"""Unit tests for packages/jaeger-satellite (Opus/PCM framing, CRC serial/WS, stall guard, E-Stop)."""

from __future__ import annotations

import pytest

from jaeger_satellite import (
    AudioFramePacket,
    SatelliteControlFrame,
    SatelliteRegistry,
    ServoTelemetry,
)


def test_audio_and_control_frame_crc_roundtrip_and_corruption_rejection() -> None:
    pkt = AudioFramePacket(codec="opus", sample_rate=16000, frame_ms=20, seq=42, payload=b"\x01\x02\x03\x04")
    wire = pkt.encode()
    decoded = AudioFramePacket.decode(wire)
    assert decoded == pkt

    # Bit flip must fail CRC check
    bad_wire = wire[:-1] + bytes([wire[-1] ^ 0xFF])
    with pytest.raises(ValueError, match="CRC mismatch"):
        AudioFramePacket.decode(bad_wire)

    ctrl = SatelliteControlFrame(kind="actuator_cmd", node_id="esp32-bust-01", seq=7, payload={"pan": 12.5})
    line = ctrl.encode_line()
    parsed = SatelliteControlFrame.decode_line(line)
    assert parsed.kind == "actuator_cmd" and parsed.node_id == "esp32-bust-01" and parsed.payload["pan"] == 12.5

    # Truncated JSON or bad CRC must be rejected before driving actuators
    with pytest.raises(ValueError):
        SatelliteControlFrame.decode_line(line[:20])


def test_satellite_registry_auth_estop_and_closed_loop_stall_trip() -> None:
    now = {"t": 1000.0}
    estop = {"active": False}
    sent: list[SatelliteControlFrame] = []
    trips: list[str] = []

    reg = SatelliteRegistry(
        shared_tokens={"puck-living-room": "secret-token-1"},
        heartbeat_timeout_s=5.0,
        estop_check=lambda: estop["active"],
        on_estop_trip=lambda reason: (estop.__setitem__("active", True), trips.append(reason)),
        clock=lambda: now["t"],
    )

    with pytest.raises(PermissionError):
        reg.register_connection(node_id="puck-living-room", token="wrong-token")

    reg.register_connection(
        node_id="puck-living-room",
        token="secret-token-1",
        kind="bust_mcu",
        capabilities=("mic", "speaker", "servos"),
        sender=sent.append,
    )
    ok_cmd = reg.dispatch_command("puck-living-room", "actuator_cmd", {"pan_deg": 10.0})
    assert ok_cmd["ok"] is True and ok_cmd["dispatched"] is True

    # Over-current telemetry immediately trips E-Stop and broadcasts estop frame to satellite
    healthy, reason = reg.ingest_servo_telemetry(
        "puck-living-room",
        ServoTelemetry(servo_id="head_pan", requested_deg=10.0, confirmed_deg=2.0, current_ma=1400.0),
    )
    assert healthy is False and "over_current" in reason
    assert estop["active"] is True
    assert sent[-1].kind == "estop"

    # Subsequent actuator commands blocked fail-closed under E-Stop
    blocked = reg.dispatch_command("puck-living-room", "actuator_cmd", {"pan_deg": 0.0})
    assert blocked["ok"] is False and blocked["error"] == "estop_latched"

    # Stale heartbeat marks node offline
    estop["active"] = False
    now["t"] = 1010.0
    offline = reg.dispatch_command("puck-living-room", "tts_chunk", {"text": "hi"})
    assert offline["ok"] is False and "satellite_offline" in offline["error"]
