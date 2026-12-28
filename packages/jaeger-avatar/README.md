# jaeger-avatar

## What it owns

Standalone 2D/3D VR Avatar backend: VRM 0.x/1.0, GLB, Rive & 2D asset inspection, Character Card v3, live emotion/state, and Kokoro phoneme-to-viseme lip-sync.

## Key entrypoints

- `src/jaeger_avatar/__init__.py`: package exports.
- `src/jaeger_avatar/store.py`
- `src/jaeger_avatar/performer.py`
- `src/jaeger_avatar/expression.py`
- `src/jaeger_avatar/packs.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_avatar` (`__all__`, 36 names): `AvatarStore`, `VirtualPerformer`, `AvatarLink`, `build_viseme_timeline`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
