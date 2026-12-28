# jaeger-events

## What it owns

Replay-safe typed EventBus, frame-aligned StreamingDeltaBatcher, and non-blocking OTLP TelemetryEmitter.

## Key entrypoints

- `src/jaeger_events/__init__.py`: package exports.
- `src/jaeger_events/bus.py`
- `src/jaeger_events/batcher.py`
- `src/jaeger_events/telemetry.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_events` (`__all__`, 15 names): `EventBus`, `StreamingDeltaBatcher`, `TelemetryEmitter`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`.
- Declared external packages: `opentelemetry-api`, `opentelemetry-sdk`.
- Sibling packages imported in source: `jaeger-contracts`.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
