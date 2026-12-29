# jaeger-realtime

## What it owns

24/7 voice presence, ambient <ignore>/<reply> speech gate, and barge-in cascade.

## Key entrypoints

- `src/jaeger_realtime/__init__.py`: package exports.
- `src/jaeger_realtime/voice_loop.py`
- `src/jaeger_realtime/presence.py`
- `src/jaeger_realtime/speech_prep.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_realtime` (`__all__`, 56 names): `RealtimeVoiceSession`, `AmbientSpeechGate`, `FullDuplexVoiceBridge`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
