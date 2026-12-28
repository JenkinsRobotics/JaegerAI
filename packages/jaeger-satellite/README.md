# jaeger-satellite

## What it owns

Edge MCU / ESP32-S3 voice & actuator satellite bridge (Opus/PCM framing, CRC-checked serial/WS control, closed-loop stall guard).

## Key entrypoints

- `src/jaeger_satellite/__init__.py`: package exports.
- `src/jaeger_satellite/protocol.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_satellite` (`__all__`, 6 names): `SatelliteRegistry`, `SatelliteControlFrame`, `ClosedLoopStallGuard`, `AudioFramePacket`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
