# jaeger-vision

## What it owns

24/7 camera awareness with hard rolling-frame RAM pruning for 32 GB systems.

## Key entrypoints

- `src/jaeger_vision/__init__.py`: package exports.
- `src/jaeger_vision/camera.py`
- `src/jaeger_vision/camera_hub.py`
- `src/jaeger_vision/live.py`
- `src/jaeger_vision/sentry.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_vision` (`__all__`, 13 names): `SharedCameraHub`, `RollingFrameBuffer`, `LiveVisionReasoner`, `PresenceSentry`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
