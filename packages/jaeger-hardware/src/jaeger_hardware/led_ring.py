"""Dedicated 24-LED circular ring driver (JP01 dual 24-LED side rings).

Design & safety guarantees:
- Supports 24-LED circular rings (matching JP01's left + right 24-LED rings) with purely
  deterministic frame generators for cognitive/voice states:
  ``idle``, ``listening``, ``thinking``, ``speaking``, ``happy``, ``alert``, ``estop``.
- E-Stop fail-closed dim/lock override: whenever E-Stop is engaged via ``EStopLatch``,
  ``estop_check``, or explicit ``engage_estop()``, every frame emission is overridden to
  a low-brightness dimmed red lock pattern (<= ``estop_max_brightness``) so power draw
  stays minimal and the latched state is unmistakably visible.
- Default transport is ``DryRunLEDTransport`` (zero physical hardware activation).
- Includes deterministic binary/ASCII serial frame encoding and a ``SerialLEDTransport``
  bridge onto ``SerialTransportPort``.
"""

from __future__ import annotations

import logging
import math
import struct
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol, Sequence, runtime_checkable

from .safety import EStopLatch
from .serial_transport import SerialTransportPort

logger = logging.getLogger(__name__)

RGBColor = tuple[int, int, int]

DEFAULT_LED_COUNT = 24
DEFAULT_RING_IDS: tuple[str, ...] = ("left", "right")
ESTOP_MAX_BRIGHTNESS = 0.25
LED_SERIAL_OPCODE = 0x20

VALID_LED_STATES: tuple[str, ...] = (
    "idle",
    "listening",
    "thinking",
    "speaking",
    "happy",
    "alert",
    "estop",
)


def _clamp_u8(value: float) -> int:
    return max(0, min(255, int(round(value))))


def _scale_rgb(color: tuple[float, float, float], brightness: float) -> RGBColor:
    b = max(0.0, min(1.0, float(brightness)))
    return (_clamp_u8(color[0] * b), _clamp_u8(color[1] * b), _clamp_u8(color[2] * b))


def _ring_distance(idx: int, center: float, count: int) -> float:
    """Shortest angular distance in LED steps around a circular ring."""
    delta = abs((idx - center) % count)
    return min(delta, count - delta)


def _pixels_idle(n: int, t: int, b: float, _amp: float) -> tuple[RGBColor, ...]:
    breath = 0.28 + 0.22 * (0.5 + 0.5 * math.sin(t * 0.25))
    return tuple(
        _scale_rgb(
            (
                20.0 * breath * (0.90 + 0.10 * math.cos((2.0 * math.pi * i / n) + t * 0.1)),
                130.0 * breath * (0.90 + 0.10 * math.cos((2.0 * math.pi * i / n) + t * 0.1)),
                165.0 * breath * (0.90 + 0.10 * math.cos((2.0 * math.pi * i / n) + t * 0.1)),
            ),
            b,
        )
        for i in range(n)
    )


def _pixels_listening(n: int, t: int, b: float, _amp: float) -> tuple[RGBColor, ...]:
    head = (t * 1.5) % n
    out: list[RGBColor] = []
    for i in range(n):
        dist = _ring_distance(i, head, n)
        arc = max(0.12, math.exp(-(dist * dist) / 7.5))
        out.append(_scale_rgb((15.0 * arc, 215.0 * arc, 255.0 * arc), b))
    return tuple(out)


def _pixels_thinking(n: int, t: int, b: float, _amp: float) -> tuple[RGBColor, ...]:
    head_a = (t * 1.0) % n
    head_b = (-t * 1.0 + n / 2.0) % n
    out: list[RGBColor] = []
    for i in range(n):
        da = _ring_distance(i, head_a, n)
        db = _ring_distance(i, head_b, n)
        wa = math.exp(-(da * da) / 5.0)
        wb = math.exp(-(db * db) / 5.0)
        r = min(255.0, 150.0 * wa + 235.0 * wb + 12.0)
        g = min(255.0, 55.0 * wa + 150.0 * wb + 8.0)
        bl = min(255.0, 245.0 * wa + 30.0 * wb + 24.0)
        out.append(_scale_rgb((r, g, bl), b))
    return tuple(out)


def _pixels_speaking(n: int, t: int, b: float, amp: float) -> tuple[RGBColor, ...]:
    energy = 0.30 + 0.70 * amp
    out: list[RGBColor] = []
    for i in range(n):
        angle = 2.0 * math.pi * i / n
        wave = 0.5 + 0.5 * math.sin(angle * 3.0 + t * 0.65)
        lvl = (0.25 + 0.75 * wave) * energy
        out.append(_scale_rgb((70.0 * lvl, 185.0 * lvl, 255.0 * lvl), b))
    return tuple(out)


def _pixels_happy(n: int, t: int, b: float, _amp: float) -> tuple[RGBColor, ...]:
    out: list[RGBColor] = []
    for i in range(n):
        phase = (2.0 * math.pi * i / n) - (t * 0.45)
        blend = 0.5 + 0.5 * math.sin(phase * 2.0)
        r = 40.0 + 205.0 * blend
        g = 215.0 - 25.0 * (1.0 - blend)
        bl = 95.0 * (1.0 - blend) + 25.0
        out.append(_scale_rgb((r, g, bl), b))
    return tuple(out)


def _pixels_alert(n: int, t: int, b: float, _amp: float) -> tuple[RGBColor, ...]:
    pulse = 0.45 + 0.55 * (1.0 if (t % 2 == 0) else 0.25)
    sector = max(1, n // 4)
    out: list[RGBColor] = []
    for i in range(n):
        sector_on = ((i // sector) + t) % 2 == 0
        lvl = pulse if sector_on else 0.18
        out.append(_scale_rgb((255.0 * lvl, 115.0 * lvl, 10.0 * lvl), b))
    return tuple(out)


def _pixels_estop(n: int, t: int, b: float, _amp: float) -> tuple[RGBColor, ...]:
    capped_b = min(b, ESTOP_MAX_BRIGHTNESS)
    dim_pulse = 0.70 + 0.30 * (0.5 + 0.5 * math.sin(t * 0.3))
    step = max(1, n // 4)
    out: list[RGBColor] = []
    for i in range(n):
        r = (220.0 if (i % step) == 0 else 95.0) * dim_pulse
        out.append(_scale_rgb((r, 0.0, 0.0), capped_b))
    return tuple(out)


_STATE_PIXEL_GENERATORS: dict[str, Callable[[int, int, float, float], tuple[RGBColor, ...]]] = {
    "idle": _pixels_idle,
    "listening": _pixels_listening,
    "thinking": _pixels_thinking,
    "speaking": _pixels_speaking,
    "happy": _pixels_happy,
    "alert": _pixels_alert,
    "estop": _pixels_estop,
}


def generate_led_ring_pixels(
    state: str,
    *,
    tick: int = 0,
    led_count: int = DEFAULT_LED_COUNT,
    brightness: float = 0.8,
    amplitude: float = 0.5,
) -> tuple[RGBColor, ...]:
    """Deterministically generate ``led_count`` RGB tuples for a cognitive/voice state."""
    norm_state = str(state or "").strip().lower()
    generator = _STATE_PIXEL_GENERATORS.get(norm_state)
    if generator is None:
        raise ValueError(f"Unsupported LED ring state {state!r}; expected one of {VALID_LED_STATES}")
    n = max(1, int(led_count))
    t = int(tick)
    b = max(0.0, min(1.0, float(brightness)))
    amp = max(0.0, min(1.0, float(amplitude)))
    return generator(n, t, b, amp)


def encode_led_ring_serial_frame(
    pixels: Sequence[RGBColor],
    *,
    ring_index: int = 0,
    brightness: float = 1.0,
    protocol: str = "binary",
) -> bytes:
    """Encode an RGB ring frame for MCU serial transmission (binary or JP01 ASCII bracket).

    Binary payload format:
        ``[ring_index: u8] [led_count: u8] [brightness_u8: u8] [R0, G0, B0, ..., Rn-1, Gn-1, Bn-1]``
    ASCII bracket format:
        ``LR[<ring_index>,<led_count>,<hex_rgb>]\\n``
    """
    pts = [(_clamp_u8(r), _clamp_u8(g), _clamp_u8(b)) for r, g, b in pixels]
    r_idx = int(ring_index) & 0xFF
    count = len(pts)
    if count > 255:
        raise ValueError(f"LED count {count} exceeds single-ring wire limit 255")
    b_u8 = _clamp_u8(max(0.0, min(1.0, float(brightness))) * 255.0)

    rgb_bytes = bytearray()
    for r, g, b in pts:
        rgb_bytes.extend((r, g, b))

    if protocol == "binary":
        return struct.pack(">BBB", r_idx, count, b_u8) + bytes(rgb_bytes)
    if protocol == "ascii":
        return f"LR[{r_idx},{count},{rgb_bytes.hex()}]\n".encode("ascii")
    raise ValueError(f"Unsupported LED serial protocol {protocol!r}; expected 'binary' or 'ascii'")


@dataclass(frozen=True)
class LEDRingFrame:
    """Immutable rendered frame for a single 24-LED circular ring."""

    ring_id: str
    ring_index: int
    state: str
    requested_state: str
    tick: int
    brightness: float
    estop_override: bool
    pixels: tuple[RGBColor, ...]
    encoded_bytes: bytes
    timestamp_s: float = field(default_factory=time.time)

    @property
    def led_count(self) -> int:
        return len(self.pixels)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ring_id": self.ring_id,
            "ring_index": self.ring_index,
            "state": self.state,
            "requested_state": self.requested_state,
            "tick": self.tick,
            "led_count": self.led_count,
            "brightness": round(self.brightness, 3),
            "estop_override": self.estop_override,
            "encoded_len": len(self.encoded_bytes),
            "timestamp_s": self.timestamp_s,
        }


@runtime_checkable
class LEDTransportPort(Protocol):
    """Pluggable output transport for :class:`LEDRingDriver`."""

    @property
    def is_open(self) -> bool: ...

    def open(self) -> bool: ...

    def close(self) -> None: ...

    def send_led_frame(self, frame: LEDRingFrame) -> Mapping[str, Any]: ...


class DryRunLEDTransport:
    """Default hardware-free LED ring transport recording all emitted frames in memory."""

    def __init__(self, *, auto_open: bool = True) -> None:
        self._lock = threading.RLock()
        self._open = bool(auto_open)
        self._frames: list[LEDRingFrame] = []

    @property
    def is_open(self) -> bool:
        with self._lock:
            return self._open

    def open(self) -> bool:
        with self._lock:
            self._open = True
            return True

    def close(self) -> None:
        with self._lock:
            self._open = False

    def sent_frames(self) -> list[LEDRingFrame]:
        with self._lock:
            return list(self._frames)

    def clear_history(self) -> None:
        with self._lock:
            self._frames.clear()

    def send_led_frame(self, frame: LEDRingFrame) -> Mapping[str, Any]:
        with self._lock:
            if not self._open:
                return {"ok": False, "dry_run": True, "error": "led_transport_closed"}
            self._frames.append(frame)
            return {
                "ok": True,
                "dry_run": True,
                "ring_id": frame.ring_id,
                "state": frame.state,
                "estop_override": frame.estop_override,
                "wire_bytes": len(frame.encoded_bytes),
            }


class SerialLEDTransport:
    """Adapter sending encoded LED frames over any :class:`SerialTransportPort`."""

    def __init__(
        self,
        serial_transport: SerialTransportPort,
        *,
        opcode: int = LED_SERIAL_OPCODE,
    ) -> None:
        self._serial = serial_transport
        self._opcode = int(opcode) & 0xFF

    @property
    def is_open(self) -> bool:
        return self._serial.is_open

    def open(self) -> bool:
        return self._serial.open()

    def close(self) -> None:
        self._serial.close()

    def send_led_frame(self, frame: LEDRingFrame) -> Mapping[str, Any]:
        # E-Stop dim-lock and off frames are explicitly permitted during E-Stop so the
        # operator gets immediate dimmed red visual confirmation on the ring.
        allow_estop = frame.estop_override or frame.state == "estop" or all(px == (0, 0, 0) for px in frame.pixels)
        receipt = self._serial.write_frame(
            frame.encoded_bytes,
            opcode=self._opcode,
            allow_during_estop=allow_estop,
        )
        return {
            "ok": receipt.ok,
            "dry_run": receipt.dry_run,
            "ring_id": frame.ring_id,
            "state": frame.state,
            "estop_override": frame.estop_override,
            "blocked_by_estop": receipt.blocked_by_estop,
            "error": receipt.error,
            "receipt": receipt.to_dict(),
        }


class LEDRingDriver:
    """Dedicated 24-LED circular ring driver with E-Stop fail-closed dim/lock override."""

    def __init__(
        self,
        *,
        led_count: int = DEFAULT_LED_COUNT,
        ring_ids: Sequence[str] = DEFAULT_RING_IDS,
        transport: LEDTransportPort | None = None,
        estop_latch: EStopLatch | None = None,
        estop_check: Callable[[], bool] | None = None,
        brightness: float = 0.75,
        estop_max_brightness: float = ESTOP_MAX_BRIGHTNESS,
        serial_protocol: str = "binary",
    ) -> None:
        if int(led_count) < 1 or int(led_count) > 255:
            raise ValueError(f"led_count must be in [1, 255], got {led_count}")
        clean_rings = tuple(str(r).strip() for r in ring_ids if str(r).strip())
        if not clean_rings:
            raise ValueError("ring_ids must contain at least one ring identifier")
        if serial_protocol not in ("binary", "ascii"):
            raise ValueError(f"serial_protocol must be 'binary' or 'ascii', got {serial_protocol!r}")

        self._lock = threading.RLock()
        self._led_count = int(led_count)
        self._ring_ids = clean_rings
        self._transport: LEDTransportPort = transport or DryRunLEDTransport()
        self._estop_latch = estop_latch
        self._estop_check = estop_check
        self._brightness = max(0.0, min(1.0, float(brightness)))
        self._estop_max_brightness = max(0.05, min(0.35, float(estop_max_brightness)))
        self._serial_protocol = serial_protocol
        self._local_estop_locked = False
        self._current_state = "idle"
        self._last_frames: dict[str, LEDRingFrame] = {}
        self._emit_count = 0

        if self._estop_latch is not None:
            self._estop_latch.register_stop("led_ring_estop_dim_lock", self._on_estop_engaged)

    @property
    def led_count(self) -> int:
        return self._led_count

    @property
    def ring_ids(self) -> tuple[str, ...]:
        return self._ring_ids

    @property
    def transport(self) -> LEDTransportPort:
        return self._transport

    @property
    def estop_active(self) -> bool:
        with self._lock:
            if self._local_estop_locked:
                return True
        if self._estop_latch is not None and self._estop_latch.engaged:
            return True
        if self._estop_check is not None:
            try:
                return bool(self._estop_check())
            except Exception:  # noqa: BLE001
                logger.debug("[jaeger-hardware] led_ring estop_check raised; failing closed", exc_info=True)
                return True  # fail-closed on safety check failure
        return False

    def _on_estop_engaged(self) -> None:
        """L1 stop hook fired immediately when EStopLatch engages."""
        self.apply_state("estop", tick=0)

    def engage_estop_lock(self) -> list[dict[str, Any]]:
        """Locally lock rings into fail-closed dimmed red E-Stop state."""
        with self._lock:
            self._local_estop_locked = True
        return self.apply_state("estop", tick=0)

    def release_estop_lock(self, *, source: str = "operator") -> None:
        if source != "operator":
            raise PermissionError("only source='operator' may release local LED E-Stop lock")
        with self._lock:
            self._local_estop_locked = False

    def render_frame(
        self,
        state: str,
        *,
        ring_id: str | None = None,
        tick: int = 0,
        brightness: float | None = None,
        amplitude: float = 0.5,
    ) -> LEDRingFrame:
        """Deterministically render a single ring frame, applying E-Stop fail-closed dim/lock."""
        norm_req = str(state or "").strip().lower()
        if norm_req not in VALID_LED_STATES:
            raise ValueError(f"Unsupported LED ring state {state!r}; expected one of {VALID_LED_STATES}")
        target_ring = ring_id or self._ring_ids[0]
        if target_ring not in self._ring_ids:
            raise ValueError(f"Unknown ring_id {target_ring!r}; configured rings: {self._ring_ids}")
        ring_index = self._ring_ids.index(target_ring)

        req_brightness = self._brightness if brightness is None else max(0.0, min(1.0, float(brightness)))
        estop_on = self.estop_active
        estop_override = estop_on or (norm_req == "estop")
        effective_state = "estop" if estop_override else norm_req
        effective_brightness = min(req_brightness, self._estop_max_brightness) if estop_override else req_brightness

        pixels = generate_led_ring_pixels(
            effective_state,
            tick=tick,
            led_count=self._led_count,
            brightness=effective_brightness,
            amplitude=amplitude,
        )
        encoded = encode_led_ring_serial_frame(
            pixels,
            ring_index=ring_index,
            brightness=effective_brightness,
            protocol=self._serial_protocol,
        )
        return LEDRingFrame(
            ring_id=target_ring,
            ring_index=ring_index,
            state=effective_state,
            requested_state=norm_req,
            tick=int(tick),
            brightness=effective_brightness,
            estop_override=estop_override,
            pixels=pixels,
            encoded_bytes=encoded,
        )

    def apply_state(
        self,
        state: str,
        *,
        tick: int = 0,
        brightness: float | None = None,
        amplitude: float = 0.5,
        ring_ids: Sequence[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Render and emit frames for all (or selected) rings through the configured transport."""
        targets = tuple(ring_ids) if ring_ids is not None else self._ring_ids
        results: list[dict[str, Any]] = []
        for rid in targets:
            frame = self.render_frame(
                state,
                ring_id=rid,
                tick=tick,
                brightness=brightness,
                amplitude=amplitude,
            )
            tx_res = dict(self._transport.send_led_frame(frame))
            with self._lock:
                self._current_state = frame.state
                self._last_frames[rid] = frame
                self._emit_count += 1
            results.append({"frame": frame.to_dict(), "transport": tx_res})
        return results

    def clear(self) -> list[dict[str, Any]]:
        """Turn all LEDs off (0, 0, 0) on every ring — safe even during E-Stop."""
        zero_pixels = tuple((0, 0, 0) for _ in range(self._led_count))
        results: list[dict[str, Any]] = []
        estop_on = self.estop_active
        for idx, rid in enumerate(self._ring_ids):
            encoded = encode_led_ring_serial_frame(
                zero_pixels,
                ring_index=idx,
                brightness=0.0,
                protocol=self._serial_protocol,
            )
            frame = LEDRingFrame(
                ring_id=rid,
                ring_index=idx,
                state="estop" if estop_on else "idle",
                requested_state="off",
                tick=0,
                brightness=0.0,
                estop_override=estop_on,
                pixels=zero_pixels,
                encoded_bytes=encoded,
            )
            tx_res = dict(self._transport.send_led_frame(frame))
            with self._lock:
                self._last_frames[rid] = frame
                self._emit_count += 1
            results.append({"frame": frame.to_dict(), "transport": tx_res})
        return results

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {
                "led_count": self._led_count,
                "ring_ids": list(self._ring_ids),
                "current_state": "estop" if self.estop_active else self._current_state,
                "estop_active": self.estop_active,
                "brightness": self._brightness,
                "estop_max_brightness": self._estop_max_brightness,
                "serial_protocol": self._serial_protocol,
                "transport_open": self._transport.is_open,
                "emit_count": self._emit_count,
                "last_frames": {rid: fr.to_dict() for rid, fr in self._last_frames.items()},
            }


__all__ = [
    "DEFAULT_LED_COUNT",
    "DEFAULT_RING_IDS",
    "DryRunLEDTransport",
    "ESTOP_MAX_BRIGHTNESS",
    "LED_SERIAL_OPCODE",
    "LEDRingDriver",
    "LEDRingFrame",
    "LEDTransportPort",
    "RGBColor",
    "SerialLEDTransport",
    "VALID_LED_STATES",
    "encode_led_ring_serial_frame",
    "generate_led_ring_pixels",
]
