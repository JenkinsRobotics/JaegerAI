"""Concrete Serial Transport Port, CRC-16 frame codec, dry-run & optional pyserial transports.

Safety & layering invariants:
- Zero automatic hardware activation on import or instantiation (ports stay closed until ``open()``).
- E-Stop fail-closed enforcement runs BEFORE every write unless explicitly marked
  ``allow_during_estop=True`` (reserved for emergency halt / dim-lock frames).
- ``PySerialTransport`` gracefully reports unavailable if ``pyserial`` or the serial device
  path is missing instead of crashing hardware-free CI or desktop hosts.
- Every transmit attempt emits an immutable structured ``SerialTxReceipt``.
"""

from __future__ import annotations

import json
import logging
import os
import struct
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, runtime_checkable

from .safety import EStopLatch

logger = logging.getLogger(__name__)

CRC_SOF = b"\xaa\x55"
CRC_HEADER_FMT = ">2sBBH"  # SOF (2B), opcode (1B), seq (1B), payload_len (2B)
CRC_HEADER_SIZE = struct.calcsize(CRC_HEADER_FMT)
CRC_TRAILER_SIZE = 2  # CRC-16/CCITT-FALSE big-endian
MAX_CRC_PAYLOAD_BYTES = 4096


def crc16_ccitt(data: bytes, *, init: int = 0xFFFF) -> int:
    """Compute CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF, no reflection, xorout 0x0000)."""
    crc = init & 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


@dataclass(frozen=True)
class DecodedCRCFrame:
    """Validated binary frame decoded by :class:`CRCFrameCodec`."""

    opcode: int
    seq: int
    payload: bytes
    crc16: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "opcode": self.opcode,
            "seq": self.seq,
            "payload_len": len(self.payload),
            "payload_hex": self.payload.hex(),
            "crc16": f"0x{self.crc16:04x}",
        }


class CRCFrameCodec:
    """Deterministic CRC-16/CCITT-FALSE binary frame encoder and streaming decoder.

    Wire format:
        ``[0xAA, 0x55] [opcode: u8] [seq: u8] [length: u16be] [payload: N bytes] [crc16: u16be]``
    where ``crc16`` covers ``opcode + seq + length + payload``.
    """

    def __init__(self, *, max_payload_bytes: int = MAX_CRC_PAYLOAD_BYTES) -> None:
        self._max_payload_bytes = max(1, min(65535, int(max_payload_bytes)))
        self._rx_buf = bytearray()

    def encode(self, payload: bytes, *, opcode: int = 0x01, seq: int = 0) -> bytes:
        if not isinstance(payload, (bytes, bytearray)):
            raise TypeError(f"CRCFrameCodec payload must be bytes, got {type(payload).__name__}")
        raw_payload = bytes(payload)
        if len(raw_payload) > self._max_payload_bytes:
            raise ValueError(
                f"payload length {len(raw_payload)} exceeds max_payload_bytes={self._max_payload_bytes}"
            )
        op_byte = int(opcode) & 0xFF
        seq_byte = int(seq) & 0xFF
        header = struct.pack(CRC_HEADER_FMT, CRC_SOF, op_byte, seq_byte, len(raw_payload))
        body = header[2:] + raw_payload
        checksum = crc16_ccitt(body)
        return header + raw_payload + struct.pack(">H", checksum)

    def decode(self, frame: bytes) -> DecodedCRCFrame:
        raw = bytes(frame)
        min_len = CRC_HEADER_SIZE + CRC_TRAILER_SIZE
        if len(raw) < min_len:
            raise ValueError(f"truncated CRC frame: need at least {min_len} bytes, got {len(raw)}")
        sof, opcode, seq, payload_len = struct.unpack(CRC_HEADER_FMT, raw[:CRC_HEADER_SIZE])
        if sof != CRC_SOF:
            raise ValueError(f"invalid CRC frame SOF: expected {CRC_SOF.hex()}, got {sof.hex()}")
        if payload_len > self._max_payload_bytes:
            raise ValueError(f"declared payload length {payload_len} exceeds limit {self._max_payload_bytes}")
        expected_total = CRC_HEADER_SIZE + payload_len + CRC_TRAILER_SIZE
        if len(raw) != expected_total:
            raise ValueError(f"frame length mismatch: expected {expected_total} bytes, got {len(raw)}")
        payload = raw[CRC_HEADER_SIZE : CRC_HEADER_SIZE + payload_len]
        rx_crc = struct.unpack(">H", raw[-CRC_TRAILER_SIZE:])[0]
        calc_crc = crc16_ccitt(raw[2:-CRC_TRAILER_SIZE])
        if rx_crc != calc_crc:
            raise ValueError(f"CRC-16 checksum mismatch: expected 0x{calc_crc:04x}, got 0x{rx_crc:04x}")
        return DecodedCRCFrame(opcode=opcode, seq=seq, payload=payload, crc16=rx_crc)

    def feed(self, chunk: bytes) -> list[DecodedCRCFrame]:
        """Feed arbitrary UART chunks and extract every valid framed packet."""
        if chunk:
            self._rx_buf.extend(chunk)
        frames: list[DecodedCRCFrame] = []
        min_len = CRC_HEADER_SIZE + CRC_TRAILER_SIZE
        while len(self._rx_buf) >= min_len:
            sof_idx = self._rx_buf.find(CRC_SOF)
            if sof_idx < 0:
                # Retain last byte in case it is 0xAA split across reads
                if self._rx_buf[-1:] == CRC_SOF[:1]:
                    del self._rx_buf[:-1]
                else:
                    self._rx_buf.clear()
                break
            if sof_idx > 0:
                del self._rx_buf[:sof_idx]
            if len(self._rx_buf) < min_len:
                break
            _sof, _op, _seq, payload_len = struct.unpack(CRC_HEADER_FMT, self._rx_buf[:CRC_HEADER_SIZE])
            if payload_len > self._max_payload_bytes:
                # Corrupt header length: advance past SOF and resync
                del self._rx_buf[:2]
                continue
            total_len = CRC_HEADER_SIZE + payload_len + CRC_TRAILER_SIZE
            if len(self._rx_buf) < total_len:
                break
            candidate = bytes(self._rx_buf[:total_len])
            try:
                frames.append(self.decode(candidate))
                del self._rx_buf[:total_len]
            except ValueError:
                # Bad CRC: resync after this SOF
                del self._rx_buf[:2]
        return frames

    def reset(self) -> None:
        self._rx_buf.clear()


@dataclass(frozen=True)
class SerialTxReceipt:
    """Structured immutable receipt emitted for every serial write attempt."""

    ok: bool
    tx_id: str
    port: str
    opcode: int
    seq: int
    payload_bytes: int
    wire_bytes: int
    crc16: int
    dry_run: bool
    blocked_by_estop: bool = False
    error: str = ""
    timestamp_s: float = field(default_factory=time.time)
    response: Mapping[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "tx_id": self.tx_id,
            "port": self.port,
            "opcode": self.opcode,
            "seq": self.seq,
            "payload_bytes": self.payload_bytes,
            "wire_bytes": self.wire_bytes,
            "crc16": f"0x{self.crc16:04x}",
            "dry_run": self.dry_run,
            "blocked_by_estop": self.blocked_by_estop,
            "error": self.error,
            "timestamp_s": self.timestamp_s,
            "response": dict(self.response) if self.response is not None else None,
        }


@runtime_checkable
class SerialTransportPort(Protocol):
    """Pluggable concrete serial transport contract for MCU, servo, bust & LED controllers."""

    @property
    def port_name(self) -> str: ...

    @property
    def available(self) -> bool: ...

    @property
    def is_open(self) -> bool: ...

    def open(self) -> bool: ...

    def close(self) -> None: ...

    def write_frame(
        self,
        payload: bytes,
        *,
        opcode: int = 0x01,
        allow_during_estop: bool = False,
    ) -> SerialTxReceipt: ...

    def read_frames(self, *, max_bytes: int = 4096) -> list[DecodedCRCFrame]: ...

    def send_frame(self, frame: Mapping[str, Any]) -> Mapping[str, Any]: ...

    def read_telemetry(self) -> Mapping[str, Any]: ...

    def status(self) -> Mapping[str, Any]: ...


def _is_estop_active(
    estop_latch: EStopLatch | None,
    estop_check: Callable[[], bool] | None,
) -> tuple[bool, str]:
    if estop_latch is not None and estop_latch.engaged:
        return True, estop_latch.refusal()
    if estop_check is not None:
        try:
            if bool(estop_check()):
                return True, "estop_latched"
        except Exception as exc:  # noqa: BLE001
            # Fail closed if safety probe errors!
            logger.debug("[jaeger-hardware] serial estop_check raised; failing closed: %s", exc, exc_info=True)
            return True, f"estop_check_error:{exc}"
    return False, ""


class DryRunSerialTransport:
    """Hardware-free deterministic serial transport enforcing CRC framing and E-Stop checks."""

    def __init__(
        self,
        port: str = "dry-run://serial0",
        *,
        estop_latch: EStopLatch | None = None,
        estop_check: Callable[[], bool] | None = None,
        codec: CRCFrameCodec | None = None,
        auto_open: bool = True,
    ) -> None:
        self._lock = threading.RLock()
        self._port = str(port or "dry-run://serial0")
        self._estop_latch = estop_latch
        self._estop_check = estop_check
        self._codec = codec or CRCFrameCodec()
        self._open = bool(auto_open)
        self._seq = 0
        self._receipts: list[SerialTxReceipt] = []
        self._wire_frames: list[bytes] = []
        self._rx_queue: bytearray = bytearray()
        self._json_frames: list[dict[str, Any]] = []
        self._last_error = ""

    @property
    def port_name(self) -> str:
        return self._port

    @property
    def available(self) -> bool:
        return True

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._open

    def open(self) -> bool:
        with self._lock:
            self._open = True
            self._last_error = ""
            return True

    def close(self) -> None:
        with self._lock:
            self._open = False

    def inject_rx_bytes(self, raw: bytes) -> None:
        """Inject raw wire bytes into the receive buffer for deterministic testing."""
        with self._lock:
            self._rx_queue.extend(raw)

    def inject_rx_frame(self, payload: bytes, *, opcode: int = 0x01, seq: int = 0) -> bytes:
        wire = self._codec.encode(payload, opcode=opcode, seq=seq)
        self.inject_rx_bytes(wire)
        return wire

    def sent_receipts(self) -> list[SerialTxReceipt]:
        with self._lock:
            return list(self._receipts)

    def sent_wire_frames(self) -> list[bytes]:
        with self._lock:
            return list(self._wire_frames)

    def write_frame(
        self,
        payload: bytes,
        *,
        opcode: int = 0x01,
        allow_during_estop: bool = False,
    ) -> SerialTxReceipt:
        raw_payload = bytes(payload)
        tx_id = f"tx_{uuid.uuid4().hex[:10]}"
        with self._lock:
            estop_on, estop_reason = _is_estop_active(self._estop_latch, self._estop_check)
            if estop_on and not allow_during_estop:
                rec = SerialTxReceipt(
                    ok=False,
                    tx_id=tx_id,
                    port=self._port,
                    opcode=int(opcode) & 0xFF,
                    seq=self._seq,
                    payload_bytes=len(raw_payload),
                    wire_bytes=0,
                    crc16=0,
                    dry_run=True,
                    blocked_by_estop=True,
                    error=estop_reason or "estop_latched",
                )
                self._last_error = rec.error
                self._receipts.append(rec)
                return rec
            if not self._open:
                rec = SerialTxReceipt(
                    ok=False,
                    tx_id=tx_id,
                    port=self._port,
                    opcode=int(opcode) & 0xFF,
                    seq=self._seq,
                    payload_bytes=len(raw_payload),
                    wire_bytes=0,
                    crc16=0,
                    dry_run=True,
                    blocked_by_estop=False,
                    error="serial_transport_not_open",
                )
                self._last_error = rec.error
                self._receipts.append(rec)
                return rec

            seq = self._seq
            self._seq = (self._seq + 1) & 0xFF
            wire = self._codec.encode(raw_payload, opcode=opcode, seq=seq)
            crc_val = struct.unpack(">H", wire[-CRC_TRAILER_SIZE:])[0]
            self._wire_frames.append(wire)
            rec = SerialTxReceipt(
                ok=True,
                tx_id=tx_id,
                port=self._port,
                opcode=int(opcode) & 0xFF,
                seq=seq,
                payload_bytes=len(raw_payload),
                wire_bytes=len(wire),
                crc16=crc_val,
                dry_run=True,
                blocked_by_estop=False,
                error="",
            )
            self._last_error = ""
            self._receipts.append(rec)
            return rec

    def read_frames(self, *, max_bytes: int = 4096) -> list[DecodedCRCFrame]:
        with self._lock:
            if not self._open or not self._rx_queue:
                return []
            take = min(len(self._rx_queue), max(1, int(max_bytes)))
            chunk = bytes(self._rx_queue[:take])
            del self._rx_queue[:take]
            return self._codec.feed(chunk)

    def send_frame(self, frame: Mapping[str, Any]) -> Mapping[str, Any]:
        """Mapping-oriented compatibility bridge for bust/actuator drivers."""
        payload_dict = dict(frame)
        allow_estop = str(payload_dict.get("op") or "").lower() in ("halt", "stop", "estop")
        encoded = json.dumps(payload_dict, separators=(",", ":"), sort_keys=True).encode("utf-8")
        rec = self.write_frame(encoded, opcode=0x10, allow_during_estop=allow_estop)
        if rec.ok:
            with self._lock:
                self._json_frames.append(payload_dict)
        return {
            "ok": rec.ok,
            "confirmed": False,
            "dry_run": True,
            "blocked_by_estop": rec.blocked_by_estop,
            "error": rec.error,
            "receipt": rec.to_dict(),
            "pose": None,
            "currents_ma": {},
        }

    def read_telemetry(self) -> Mapping[str, Any]:
        with self._lock:
            return {
                "connected": self._open,
                "available": True,
                "dry_run": True,
                "has_feedback": False,
                "tx_count": len(self._receipts),
                "last_error": self._last_error,
                "pose": None,
                "currents_ma": {},
            }

    def status(self) -> dict[str, Any]:
        with self._lock:
            estop_on, _ = _is_estop_active(self._estop_latch, self._estop_check)
            return {
                "port": self._port,
                "driver": "dry_run_serial",
                "available": True,
                "is_open": self._open,
                "dry_run": True,
                "estop_engaged": estop_on,
                "tx_count": len(self._receipts),
                "last_error": self._last_error,
            }


class PySerialTransport:
    """Optional real UART/USB-MCU serial transport backed by ``pyserial``.

    - Lazy-imports ``serial`` only when probed or opened.
    - Gracefully reports ``available == False`` and returns structured error receipts
      when ``pyserial`` is uninstalled or the configured serial port does not exist.
    - Enforces E-Stop fail-closed checks BEFORE every write.
    """

    def __init__(
        self,
        port: str = "",
        *,
        baudrate: int = 115200,
        timeout_s: float = 0.2,
        estop_latch: EStopLatch | None = None,
        estop_check: Callable[[], bool] | None = None,
        codec: CRCFrameCodec | None = None,
        serial_module: Any = None,
        port_exists_check: Callable[[str], bool] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._port = str(port or "").strip()
        self._baudrate = int(baudrate)
        self._timeout_s = max(0.01, float(timeout_s))
        self._estop_latch = estop_latch
        self._estop_check = estop_check
        self._codec = codec or CRCFrameCodec()
        self._serial_module = serial_module
        self._port_exists_check = port_exists_check
        self._ser: Any = None
        self._seq = 0
        self._receipts: list[SerialTxReceipt] = []
        self._last_error = ""

    @property
    def port_name(self) -> str:
        return self._port

    def _resolve_serial_module(self) -> Any | None:
        if self._serial_module is not None:
            return self._serial_module
        try:
            import serial  # type: ignore[import-not-found]

            return serial
        except ImportError as exc:
            self._last_error = f"pyserial_unavailable:{exc}"
            logger.debug("[jaeger-hardware] pyserial import unavailable: %s", exc, exc_info=True)
            return None

    def _port_exists(self) -> bool:
        if not self._port:
            self._last_error = "serial_port_not_configured"
            return False
        if self._port_exists_check is not None:
            return bool(self._port_exists_check(self._port))
        # On POSIX systems, verify device path exists so missing cables fail cleanly
        if os.name == "posix" and self._port.startswith("/"):
            if not Path(self._port).exists():
                self._last_error = f"serial_port_missing:{self._port}"
                return False
        return True

    @property
    def available(self) -> bool:
        with self._lock:
            if not self._port_exists():
                return False
            mod = self._resolve_serial_module()
            if mod is None or not hasattr(mod, "Serial"):
                if not self._last_error:
                    self._last_error = "pyserial_unavailable"
                return False
            return True

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._ser is not None and bool(getattr(self._ser, "is_open", False))

    @property
    def last_error(self) -> str:
        with self._lock:
            return self._last_error

    def sent_receipts(self) -> list[SerialTxReceipt]:
        with self._lock:
            return list(self._receipts)

    def open(self) -> bool:
        with self._lock:
            if self.is_open:
                return True
            if not self._port_exists():
                return False
            mod = self._resolve_serial_module()
            if mod is None or not hasattr(mod, "Serial"):
                self._last_error = self._last_error or "pyserial_unavailable"
                return False
            try:
                self._ser = mod.Serial(self._port, baudrate=self._baudrate, timeout=self._timeout_s)
                self._last_error = ""
                return True
            except Exception as exc:  # noqa: BLE001
                self._ser = None
                self._last_error = f"serial_open_failed:{exc}"
                logger.warning(
                    "[jaeger-hardware] serial open failed for %s: %s",
                    self._port,
                    exc,
                    exc_info=True,
                )
                return False

    def close(self) -> None:
        with self._lock:
            if self._ser is not None:
                try:
                    self._ser.close()
                except Exception:  # noqa: BLE001
                    logger.debug("serial close failed", exc_info=True)
                finally:
                    self._ser = None

    def write_frame(
        self,
        payload: bytes,
        *,
        opcode: int = 0x01,
        allow_during_estop: bool = False,
    ) -> SerialTxReceipt:
        raw_payload = bytes(payload)
        tx_id = f"tx_{uuid.uuid4().hex[:10]}"
        with self._lock:
            # 1. E-Stop check ALWAYS executes first before touching any hardware handle!
            estop_on, estop_reason = _is_estop_active(self._estop_latch, self._estop_check)
            if estop_on and not allow_during_estop:
                rec = SerialTxReceipt(
                    ok=False,
                    tx_id=tx_id,
                    port=self._port,
                    opcode=int(opcode) & 0xFF,
                    seq=self._seq,
                    payload_bytes=len(raw_payload),
                    wire_bytes=0,
                    crc16=0,
                    dry_run=False,
                    blocked_by_estop=True,
                    error=estop_reason or "estop_latched",
                )
                self._last_error = rec.error
                self._receipts.append(rec)
                return rec

            # 2. Check open / availability cleanly without unhandled crash
            if not self.is_open:
                err = self._last_error
                if not err:
                    err = "serial_transport_not_open" if self.available else (self._last_error or "pyserial_unavailable")
                rec = SerialTxReceipt(
                    ok=False,
                    tx_id=tx_id,
                    port=self._port,
                    opcode=int(opcode) & 0xFF,
                    seq=self._seq,
                    payload_bytes=len(raw_payload),
                    wire_bytes=0,
                    crc16=0,
                    dry_run=False,
                    blocked_by_estop=False,
                    error=err,
                )
                self._last_error = err
                self._receipts.append(rec)
                return rec

            seq = self._seq
            self._seq = (self._seq + 1) & 0xFF
            wire = self._codec.encode(raw_payload, opcode=opcode, seq=seq)
            crc_val = struct.unpack(">H", wire[-CRC_TRAILER_SIZE:])[0]
            try:
                written = self._ser.write(wire)
                if hasattr(self._ser, "flush"):
                    self._ser.flush()
                wire_bytes = int(written) if isinstance(written, int) else len(wire)
                rec = SerialTxReceipt(
                    ok=True,
                    tx_id=tx_id,
                    port=self._port,
                    opcode=int(opcode) & 0xFF,
                    seq=seq,
                    payload_bytes=len(raw_payload),
                    wire_bytes=wire_bytes,
                    crc16=crc_val,
                    dry_run=False,
                    blocked_by_estop=False,
                    error="",
                )
                self._last_error = ""
            except Exception as exc:  # noqa: BLE001
                rec = SerialTxReceipt(
                    ok=False,
                    tx_id=tx_id,
                    port=self._port,
                    opcode=int(opcode) & 0xFF,
                    seq=seq,
                    payload_bytes=len(raw_payload),
                    wire_bytes=0,
                    crc16=crc_val,
                    dry_run=False,
                    blocked_by_estop=False,
                    error=f"serial_write_failed:{exc}",
                )
                self._last_error = rec.error
                logger.warning(
                    "[jaeger-hardware] serial write failed for %s: %s",
                    self._port,
                    exc,
                    exc_info=True,
                )
            self._receipts.append(rec)
            return rec

    def read_frames(self, *, max_bytes: int = 4096) -> list[DecodedCRCFrame]:
        with self._lock:
            if not self.is_open:
                return []
            try:
                raw = self._ser.read(max(1, int(max_bytes)))
            except Exception as exc:  # noqa: BLE001
                self._last_error = f"serial_read_failed:{exc}"
                logger.debug(
                    "[jaeger-hardware] serial read failed for %s: %s",
                    self._port,
                    exc,
                    exc_info=True,
                )
                return []
            if not raw:
                return []
            return self._codec.feed(bytes(raw))

    def send_frame(self, frame: Mapping[str, Any]) -> Mapping[str, Any]:
        """JSON-line compatibility method for AnimatronicBustDriver with E-Stop enforcement."""
        payload_dict = dict(frame)
        allow_estop = str(payload_dict.get("op") or "").lower() in ("halt", "stop", "estop")
        with self._lock:
            estop_on, estop_reason = _is_estop_active(self._estop_latch, self._estop_check)
            if estop_on and not allow_estop:
                return {
                    "ok": False,
                    "confirmed": False,
                    "blocked_by_estop": True,
                    "error": estop_reason or "estop_latched",
                    "pose": None,
                    "currents_ma": {},
                }
            if not self.is_open:
                return {
                    "ok": False,
                    "confirmed": False,
                    "error": self._last_error or "serial_transport_not_open",
                    "pose": None,
                    "currents_ma": {},
                }
            line = (json.dumps(payload_dict, separators=(",", ":")) + "\n").encode("utf-8")
            self._ser.write(line)
            if hasattr(self._ser, "flush"):
                self._ser.flush()
            raw = b""
            if hasattr(self._ser, "readline"):
                raw = self._ser.readline() or b""
            decoded = raw.decode("utf-8", errors="replace").strip() if isinstance(raw, (bytes, bytearray)) else str(raw).strip()
            if decoded:
                try:
                    parsed = json.loads(decoded)
                    if isinstance(parsed, Mapping):
                        return parsed
                except ValueError:
                    logger.debug("[jaeger-hardware] non-JSON serial reply ignored", exc_info=True)
            return {"ok": True, "confirmed": False, "pose": None, "currents_ma": {}}

    def read_telemetry(self) -> Mapping[str, Any]:
        with self._lock:
            return {
                "connected": self.is_open,
                "available": self.available,
                "dry_run": False,
                "has_feedback": False,
                "tx_count": len(self._receipts),
                "last_error": self._last_error,
                "pose": None,
                "currents_ma": {},
            }

    def status(self) -> dict[str, Any]:
        with self._lock:
            estop_on, _ = _is_estop_active(self._estop_latch, self._estop_check)
            return {
                "port": self._port,
                "baudrate": self._baudrate,
                "driver": "pyserial",
                "available": self.available,
                "is_open": self.is_open,
                "dry_run": False,
                "estop_engaged": estop_on,
                "tx_count": len(self._receipts),
                "last_error": self._last_error,
            }


__all__ = [
    "CRCFrameCodec",
    "CRC_HEADER_FMT",
    "CRC_HEADER_SIZE",
    "CRC_SOF",
    "CRC_TRAILER_SIZE",
    "DecodedCRCFrame",
    "DryRunSerialTransport",
    "MAX_CRC_PAYLOAD_BYTES",
    "PySerialTransport",
    "SerialTransportPort",
    "SerialTxReceipt",
    "crc16_ccitt",
]
