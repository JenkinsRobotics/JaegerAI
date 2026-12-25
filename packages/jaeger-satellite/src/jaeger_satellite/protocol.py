"""Edge MCU / ESP32-S3 voice & actuator satellite protocol and registry.

Clean-room architecture inspired by:
- xiaozhi-esp32 & py-xiaozhi (MIT): lightweight Opus/PCM WebSocket voice + MCP peripheral satellites.
- protoR2 (MIT): resilient USB/serial JSON control link that keeps answering when Wi-Fi drops.
- stack-chan (Apache-2.0): compact peripheral face/pan-tilt companion nodes.

Zero external runtime dependencies; every control packet supports CRC32 validation so truncated
USB/serial frames never drive physical actuators.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
import hmac
import json
import math
import struct
import threading
import time
from typing import Any
import zlib
import logging

logger = logging.getLogger(__name__)

AUDIO_MAGIC = b"JG"
CODEC_PCM16 = 1
CODEC_OPUS = 2
_AUDIO_HEADER_FMT = ">2sBBHII"  # magic(2), version(1), codec(1), frame_ms(2), sample_rate(4), seq(4)
_AUDIO_HEADER_SIZE = struct.calcsize(_AUDIO_HEADER_FMT)
_AUDIO_CRC_FMT = ">I"


@dataclass(frozen=True)
class AudioFramePacket:
    codec: str  # "opus" | "pcm16"
    sample_rate: int
    frame_ms: int
    seq: int
    payload: bytes

    def encode(self) -> bytes:
        codec_id = CODEC_OPUS if self.codec == "opus" else CODEC_PCM16
        header = struct.pack(
            _AUDIO_HEADER_FMT,
            AUDIO_MAGIC,
            1,
            codec_id,
            max(1, int(self.frame_ms)),
            max(8000, int(self.sample_rate)),
            int(self.seq) & 0xFFFFFFFF,
        )
        body = header + self.payload
        crc = zlib.crc32(body) & 0xFFFFFFFF
        return body + struct.pack(_AUDIO_CRC_FMT, crc)

    @classmethod
    def decode(cls, raw: bytes) -> AudioFramePacket:
        if len(raw) < _AUDIO_HEADER_SIZE + 4:
            raise ValueError("Truncated satellite audio frame")
        body, crc_raw = raw[:-4], raw[-4:]
        expected_crc = struct.unpack(_AUDIO_CRC_FMT, crc_raw)[0]
        actual_crc = zlib.crc32(body) & 0xFFFFFFFF
        if actual_crc != expected_crc:
            raise ValueError(f"Satellite audio CRC mismatch ({actual_crc:#x} != {expected_crc:#x})")
        magic, version, codec_id, frame_ms, sample_rate, seq = struct.unpack(
            _AUDIO_HEADER_FMT, body[:_AUDIO_HEADER_SIZE]
        )
        if magic != AUDIO_MAGIC or version != 1:
            raise ValueError("Invalid satellite audio header")
        codec = "opus" if codec_id == CODEC_OPUS else "pcm16"
        return cls(
            codec=codec,
            sample_rate=int(sample_rate),
            frame_ms=int(frame_ms),
            seq=int(seq),
            payload=body[_AUDIO_HEADER_SIZE:],
        )


@dataclass(frozen=True)
class SatelliteControlFrame:
    kind: str
    node_id: str
    seq: int = 0
    payload: dict[str, Any] = field(default_factory=dict)
    ts: float = 0.0

    def encode_line(self) -> str:
        body = json.dumps(
            {
                "kind": self.kind,
                "node_id": self.node_id,
                "seq": int(self.seq),
                "ts": round(self.ts or time.time(), 3),
                "payload": self.payload,
            },
            separators=(",", ":"),
            sort_keys=True,
        )
        crc = zlib.crc32(body.encode("utf-8")) & 0xFFFFFFFF
        return f"{body}*{crc:08x}\n"

    @classmethod
    def decode_line(cls, line: str, *, require_crc: bool = True) -> SatelliteControlFrame:
        cleaned = (line or "").strip()
        if not cleaned:
            raise ValueError("Empty satellite control frame")
        if "*" in cleaned:
            body, hex_crc = cleaned.rsplit("*", 1)
            try:
                expected = int(hex_crc, 16)
            except ValueError as exc:
                raise ValueError("Malformed satellite frame CRC") from exc
            actual = zlib.crc32(body.encode("utf-8")) & 0xFFFFFFFF
            if actual != expected:
                raise ValueError(f"Satellite frame CRC mismatch ({actual:08x} != {expected:08x})")
        elif require_crc:
            raise ValueError("Missing satellite frame CRC32")
        else:
            body = cleaned
        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Truncated or invalid satellite JSON: {exc}") from exc
        if not isinstance(data, dict) or not data.get("kind") or not data.get("node_id"):
            raise ValueError("Satellite frame missing kind or node_id")
        return cls(
            kind=str(data["kind"]),
            node_id=str(data["node_id"]),
            seq=int(data.get("seq") or 0),
            payload=dict(data.get("payload") or {}),
            ts=float(data.get("ts") or 0.0),
        )


@dataclass(frozen=True)
class ServoTelemetry:
    servo_id: str
    requested_deg: float
    confirmed_deg: float
    current_ma: float = 0.0
    temp_c: float = 25.0
    ts: float = 0.0


class ClosedLoopStallGuard:
    """Monitors closed-loop MCU actuator readback and trips fail-closed on stall/over-current."""

    def __init__(
        self,
        *,
        max_current_ma: float = 950.0,
        max_temp_c: float = 68.0,
        max_tracking_error_deg: float = 15.0,
        consecutive_faults_to_trip: int = 3,
    ) -> None:
        self.max_current_ma = float(max_current_ma)
        self.max_temp_c = float(max_temp_c)
        self.max_tracking_error_deg = float(max_tracking_error_deg)
        self.consecutive_faults_to_trip = max(1, int(consecutive_faults_to_trip))
        self._fault_streaks: dict[str, int] = {}
        self.tripped_reason = ""

    def inspect(self, sample: ServoTelemetry) -> tuple[bool, str]:
        """Return ``(healthy, reason)``. Trips immediately on over-current/over-temp or sustained stall."""
        if self.tripped_reason:
            return False, self.tripped_reason
        if not all(
            math.isfinite(v)
            for v in (sample.current_ma, sample.temp_c, sample.requested_deg, sample.confirmed_deg)
        ):
            self.tripped_reason = f"non_finite_telemetry:{sample.servo_id}"
            return False, self.tripped_reason
        if sample.current_ma > self.max_current_ma:
            self.tripped_reason = f"over_current:{sample.servo_id}:{sample.current_ma:.0f}mA"
            return False, self.tripped_reason
        if sample.temp_c > self.max_temp_c:
            self.tripped_reason = f"over_temp:{sample.servo_id}:{sample.temp_c:.1f}C"
            return False, self.tripped_reason
        err = abs(sample.requested_deg - sample.confirmed_deg)
        if err > self.max_tracking_error_deg:
            streak = self._fault_streaks.get(sample.servo_id, 0) + 1
            self._fault_streaks[sample.servo_id] = streak
            if streak >= self.consecutive_faults_to_trip:
                self.tripped_reason = f"tracking_stall:{sample.servo_id}:err={err:.1f}deg"
                return False, self.tripped_reason
        else:
            self._fault_streaks[sample.servo_id] = 0
        return True, "ok"

    def reset(self) -> None:
        self._fault_streaks.clear()
        self.tripped_reason = ""


@dataclass
class SatelliteNodeRecord:
    node_id: str
    kind: str = "voice_puck"  # "voice_puck" | "bust_mcu" | "desk_buddy"
    transport: str = "websocket"  # "websocket" | "serial"
    capabilities: tuple[str, ...] = ("mic", "speaker")
    mcp_tools: tuple[str, ...] = ()
    firmware_version: str = ""
    last_seen: float = 0.0
    online: bool = True
    seq_out: int = 0
    last_telemetry: dict[str, Any] = field(default_factory=dict)


class SatelliteRegistry:
    """Thread-safe registry & fail-closed command router for paired ESP32-S3 / MCU satellites."""

    def __init__(
        self,
        *,
        shared_tokens: Mapping[str, str] | None = None,
        heartbeat_timeout_s: float = 10.0,
        estop_check: Callable[[], bool] | None = None,
        on_estop_trip: Callable[[str], None] | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._lock = threading.RLock()
        self._tokens: dict[str, str] = dict(shared_tokens or {})
        self._heartbeat_timeout_s = max(2.0, float(heartbeat_timeout_s))
        self._estop_check = estop_check
        self._on_estop_trip = on_estop_trip
        self._clock = clock
        self._nodes: dict[str, SatelliteNodeRecord] = {}
        self._senders: dict[str, Callable[[SatelliteControlFrame], None]] = {}
        self._stall_guards: dict[str, ClosedLoopStallGuard] = {}

    def pair_node(self, node_id: str, token: str) -> None:
        with self._lock:
            self._tokens[str(node_id).strip()] = str(token)

    def revoke_node(self, node_id: str) -> bool:
        with self._lock:
            removed = self._tokens.pop(node_id, None) is not None
            self._nodes.pop(node_id, None)
            self._senders.pop(node_id, None)
            self._stall_guards.pop(node_id, None)
            return removed

    def authenticate(self, node_id: str, token: str) -> bool:
        with self._lock:
            expected = self._tokens.get(node_id)
            if not expected:
                return False
            return hmac.compare_digest(expected, str(token or ""))

    def register_connection(
        self,
        *,
        node_id: str,
        token: str,
        kind: str = "voice_puck",
        transport: str = "websocket",
        capabilities: tuple[str, ...] = ("mic", "speaker"),
        mcp_tools: tuple[str, ...] = (),
        firmware_version: str = "",
        sender: Callable[[SatelliteControlFrame], None] | None = None,
    ) -> SatelliteNodeRecord:
        if not self.authenticate(node_id, token):
            raise PermissionError(f"Unpaired or unauthorized satellite node: {node_id}")
        now = self._clock()
        rec = SatelliteNodeRecord(
            node_id=node_id,
            kind=kind,
            transport=transport,
            capabilities=tuple(capabilities),
            mcp_tools=tuple(mcp_tools),
            firmware_version=firmware_version,
            last_seen=now,
            online=True,
        )
        with self._lock:
            self._nodes[node_id] = rec
            if sender is not None:
                self._senders[node_id] = sender
            self._stall_guards.setdefault(node_id, ClosedLoopStallGuard())
        return rec

    def record_heartbeat(self, node_id: str, telemetry: Mapping[str, Any] | None = None) -> bool:
        now = self._clock()
        with self._lock:
            rec = self._nodes.get(node_id)
            if rec is None:
                return False
            rec.last_seen = now
            rec.online = True
            if telemetry:
                rec.last_telemetry = dict(telemetry)
            return True

    def ingest_servo_telemetry(self, node_id: str, sample: ServoTelemetry) -> tuple[bool, str]:
        with self._lock:
            guard = self._stall_guards.setdefault(node_id, ClosedLoopStallGuard())
            healthy, reason = guard.inspect(sample)
        if not healthy:
            self.broadcast_estop(reason=reason)
            if self._on_estop_trip is not None:
                try:
                    self._on_estop_trip(reason)
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
        return healthy, reason

    _ESTOP_SAFE_KINDS: frozenset[str] = frozenset({"estop", "ping", "status", "heartbeat"})

    def dispatch_command(
        self,
        node_id: str,
        kind: str,
        payload: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        kind_norm = str(kind or "").strip().lower()
        with self._lock:
            if (
                kind_norm not in self._ESTOP_SAFE_KINDS
                and self._estop_check is not None
                and self._estop_check()
            ):
                return {"ok": False, "error": "estop_latched", "dispatched": False}
            rec = self._nodes.get(node_id)
            sender = self._senders.get(node_id)
            if rec is None:
                return {"ok": False, "error": f"unknown_satellite:{node_id}", "dispatched": False}
            if (self._clock() - rec.last_seen) > self._heartbeat_timeout_s:
                rec.online = False
                return {"ok": False, "error": f"satellite_offline:{node_id}", "dispatched": False}
            rec.seq_out += 1
            frame = SatelliteControlFrame(kind=kind, node_id=node_id, seq=rec.seq_out, payload=dict(payload or {}))
        if sender is not None:
            sender(frame)
        return {"ok": True, "dispatched": True, "seq": frame.seq, "frame": frame.encode_line()}

    def broadcast_estop(self, *, reason: str = "operator") -> int:
        frames_to_send: list[tuple[SatelliteControlFrame, Callable[[SatelliteControlFrame], None] | None]] = []
        with self._lock:
            for nid in list(self._nodes.keys()):
                rec = self._nodes[nid]
                rec.seq_out += 1
                frame = SatelliteControlFrame(kind="estop", node_id=nid, seq=rec.seq_out, payload={"reason": reason})
                frames_to_send.append((frame, self._senders.get(nid)))
        sent = 0
        for frame, sender in frames_to_send:
            if sender is not None:
                try:
                    sender(frame)
                except Exception:  # noqa: BLE001
                    logger.debug("Suppressed exception", exc_info=True)
            sent += 1
        return sent

    def snapshot(self) -> dict[str, Any]:
        now = self._clock()
        with self._lock:
            nodes = []
            for rec in self._nodes.values():
                online = (now - rec.last_seen) <= self._heartbeat_timeout_s
                rec.online = online
                nodes.append(
                    {
                        "node_id": rec.node_id,
                        "kind": rec.kind,
                        "transport": rec.transport,
                        "online": online,
                        "capabilities": list(rec.capabilities),
                        "mcp_tools": list(rec.mcp_tools),
                        "firmware_version": rec.firmware_version,
                        "age_s": round(max(0.0, now - rec.last_seen), 2),
                    }
                )
            return {
                "paired_count": len(self._tokens),
                "connected_count": sum(1 for n in nodes if n["online"]),
                "nodes": nodes,
            }


__all__ = [
    "AudioFramePacket",
    "ClosedLoopStallGuard",
    "SatelliteControlFrame",
    "SatelliteNodeRecord",
    "SatelliteRegistry",
    "ServoTelemetry",
]
