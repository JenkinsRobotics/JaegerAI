# jaeger-wake

## What it owns

Pre-STT offline wake-word engine and room-standby conversation gate (Sherpa-ONNX / OpenWakeWord / pluggable backends).

## Key entrypoints

- `src/jaeger_wake/__init__.py`: package exports.
- `src/jaeger_wake/engine.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_wake` (`__all__`, 12 names): `WakeWordGate`, `WakeWordBackend`, `build_default_backend`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Optional extras: `sherpa`, `oww`.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
