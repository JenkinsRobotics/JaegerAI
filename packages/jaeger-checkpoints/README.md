# jaeger-checkpoints

## What it owns

Shadow-Git workspace checkpoints, diffs, and instant 1-step rollback without touching user .git.

## Key entrypoints

- `src/jaeger_checkpoints/__init__.py`: package exports.
- `src/jaeger_checkpoints/shadow_manager.py`
- `src/jaeger_checkpoints/store.py`
- `src/jaeger_checkpoints/turn_diff.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_checkpoints` (`__all__`, 10 names): `CheckpointManager`, `ShadowCheckpointStore`, `TurnDiffTracker`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
