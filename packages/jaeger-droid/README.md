# jaeger-droid

## What it owns

Droid Mode: connected host gimbal camera (Insta360 Link / UVC PTZ), mic & speakers implementing EmbodimentPort.

## Key entrypoints

- `src/jaeger_droid/__init__.py`: package exports.
- `src/jaeger_droid/host_droid.py`
- `src/jaeger_droid/voice_service.py`
- `src/jaeger_droid/reflex.py`
- `src/jaeger_droid/supervisor.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_droid` (`__all__`, 53 names): `HostDroidEmbodiment`, `DroidReflexController`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`, `jaeger-wake`.
- Declared optional sibling packages (`pyproject.toml`): `voice`: `jaeger-kokoro-tts`.
- Declared external packages: `opencv-python-headless`.
- Sibling packages imported in source: `jaeger-contracts`, `jaeger-kokoro-tts`, `jaeger-wake`.
- Imported but not declared in `pyproject.toml`: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
