"""Tests for concrete SerialTransportPort, CRCFrameCodec, DryRunSerialTransport & PySerialTransport."""

from __future__ import annotations

from typing import Any

import pytest

from jaeger_hardware import (
    CRCFrameCodec,
    DryRunSerialTransport,
    EStopLatch,
    PySerialTransport,
    SerialTransportPort,
    SerialTxReceipt,
    crc16_ccitt,
)


def test_crc16_known_vector_and_frame_codec_roundtrip_and_streaming() -> None:
    # Standard CRC-16/CCITT-FALSE check value for ASCII "123456789" is 0x29B1
    assert crc16_ccitt(b"123456789") == 0x29B1

    codec = CRCFrameCodec()
    wire = codec.encode(b"JP01_PING", opcode=0x07, seq=19)
    decoded = codec.decode(wire)
    assert decoded.opcode == 0x07
    assert decoded.seq == 19
    assert decoded.payload == b"JP01_PING"

    # Corrupted payload byte rejected
    bad_payload = bytearray(wire)
    bad_payload[7] ^= 0x01
    with pytest.raises(ValueError, match="CRC-16 checksum mismatch"):
        codec.decode(bytes(bad_payload))

    # Corrupted CRC byte rejected
    bad_crc = wire[:-1] + bytes([wire[-1] ^ 0xFF])
    with pytest.raises(ValueError, match="CRC-16 checksum mismatch"):
        codec.decode(bad_crc)

    # Bad SOF and truncated frame rejected
    with pytest.raises(ValueError, match="invalid CRC frame SOF"):
        codec.decode(b"\x00\x00" + wire[2:])
    with pytest.raises(ValueError, match="truncated CRC frame"):
        codec.decode(b"\xaa\x55\x01")

    # Streaming reassembly with leading noise + split across reads
    wire2 = codec.encode(b"ACK_OK", opcode=0x02, seq=20)
    stream = b"\xde\xad\xbe" + wire + b"\x00" + wire2
    got = []
    for idx in range(0, len(stream), 3):
        got.extend(codec.feed(stream[idx : idx + 3]))
    assert [(f.opcode, f.seq, f.payload) for f in got] == [
        (0x07, 19, b"JP01_PING"),
        (0x02, 20, b"ACK_OK"),
    ]


def test_dry_run_serial_transport_receipts_rx_and_estop_enforcement() -> None:
    latch = EStopLatch()
    tx = DryRunSerialTransport(port="dry-run://mcu0", estop_latch=latch)
    assert isinstance(tx, SerialTransportPort)
    assert tx.available is True and tx.is_open is True

    # Normal write emits structured SerialTxReceipt with valid CRC wire frame
    rec = tx.write_frame(b"HEAD_90", opcode=0x11)
    assert isinstance(rec, SerialTxReceipt)
    assert rec.ok is True
    assert rec.dry_run is True
    assert rec.blocked_by_estop is False
    assert rec.payload_bytes == 7
    assert rec.wire_bytes == 6 + 7 + 2
    assert rec.seq == 0
    assert len(tx.sent_wire_frames()) == 1

    # Receive path reassembles CRC-framed packets
    tx.inject_rx_frame(b"TELEM_OK", opcode=0x30, seq=5)
    rx_frames = tx.read_frames()
    assert len(rx_frames) == 1 and rx_frames[0].payload == b"TELEM_OK"

    # Engage E-Stop: normal writes MUST be refused BEFORE touching wire log!
    latch.engage("overcurrent_fault", source="operator")
    blocked = tx.write_frame(b"MOVE_FAST", opcode=0x11)
    assert blocked.ok is False
    assert blocked.blocked_by_estop is True
    assert blocked.wire_bytes == 0
    assert "e-stop latched" in blocked.error
    assert len(tx.sent_wire_frames()) == 1  # unchanged!

    # Explicit emergency halt write with allow_during_estop=True is allowed
    halt_rec = tx.write_frame(b"HALT", opcode=0xFF, allow_during_estop=True)
    assert halt_rec.ok is True
    assert len(tx.sent_wire_frames()) == 2

    # Mapping-based send_frame also enforces E-Stop on non-halt ops
    denied_map = tx.send_frame({"op": "pose", "axes": {"head_pan": 20.0}})
    assert denied_map["ok"] is False and denied_map["blocked_by_estop"] is True
    halt_map = tx.send_frame({"op": "halt", "reason": "estop"})
    assert halt_map["ok"] is True

    # Closed transport refuses write cleanly
    latch.release(source="operator")
    tx.close()
    closed_rec = tx.write_frame(b"AFTER_CLOSE")
    assert closed_rec.ok is False and closed_rec.error == "serial_transport_not_open"


def test_pyserial_transport_graceful_unavailable_and_mocked_estop_enforcement() -> None:
    # 1. Missing port reports unavailable cleanly without crashing
    missing = PySerialTransport(port="/dev/tty.nonexistent_jaeger_test_port_9999")
    assert isinstance(missing, SerialTransportPort)
    assert missing.available is False
    assert missing.open() is False
    assert "serial_port_missing" in missing.last_error
    miss_rec = missing.write_frame(b"PING")
    assert miss_rec.ok is False and "serial_port_missing" in miss_rec.error

    # 2. Missing pyserial module reports unavailable cleanly
    no_pkg = PySerialTransport(
        port="/dev/ttyUSB0",
        serial_module=object(),  # lacks .Serial
        port_exists_check=lambda _p: True,
    )
    assert no_pkg.available is False
    assert no_pkg.open() is False
    assert "pyserial_unavailable" in no_pkg.last_error

    # 3. Mocked serial backend verifies real framing + E-Stop guard before any write!
    written_chunks: list[bytes] = []
    rx_data = bytearray()

    class _FakeSerial:
        def __init__(self, port: str, *, baudrate: int, timeout: float) -> None:
            self.port = port
            self.baudrate = baudrate
            self.timeout = timeout
            self.is_open = True

        def write(self, data: bytes) -> int:
            written_chunks.append(bytes(data))
            return len(data)

        def flush(self) -> None:
            return None

        def read(self, n: int) -> bytes:
            out = bytes(rx_data[:n])
            del rx_data[:n]
            return out

        def close(self) -> None:
            self.is_open = False

    class _FakeSerialModule:
        Serial = _FakeSerial

    latch = EStopLatch()
    codec = CRCFrameCodec()
    ser_tx = PySerialTransport(
        port="/dev/ttyUSB0",
        baudrate=115200,
        estop_latch=latch,
        codec=codec,
        serial_module=_FakeSerialModule(),
        port_exists_check=lambda _p: True,
    )
    assert ser_tx.available is True
    assert ser_tx.is_open is False  # Never auto-opens on init!
    assert ser_tx.open() is True
    assert ser_tx.is_open is True

    ok_rec = ser_tx.write_frame(b"SERVO_HOME", opcode=0x05)
    assert ok_rec.ok is True and ok_rec.dry_run is False
    assert len(written_chunks) == 1
    assert codec.decode(written_chunks[0]).payload == b"SERVO_HOME"

    # E-Stop blocks write BEFORE _FakeSerial.write() is ever invoked
    latch.engage("operator_estop", source="operator")
    estop_rec = ser_tx.write_frame(b"SERVO_MOVE", opcode=0x05)
    assert estop_rec.ok is False and estop_rec.blocked_by_estop is True
    assert len(written_chunks) == 1  # zero bytes sent to hardware!

    # Read framed response
    rx_data.extend(codec.encode(b"OK_HALTED", opcode=0x06, seq=1))
    rx = ser_tx.read_frames()
    assert len(rx) == 1 and rx[0].payload == b"OK_HALTED"

    ser_tx.close()
    assert ser_tx.is_open is False
