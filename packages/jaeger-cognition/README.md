# jaeger-cognition

## What it owns

Persistent, asynchronous, event-driven cognitive architecture: evolving SQLite WAL world model, temporal awareness, and 24/7 proactive life loop independent of chat.

## Key entrypoints

- `src/jaeger_cognition/__init__.py`: package exports.
- `src/jaeger_cognition/life_loop.py`
- `src/jaeger_cognition/world_model.py`
- `src/jaeger_cognition/identity.py`
- `src/jaeger_cognition/autodream.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_cognition` (`__all__`, 70 names): `CognitiveLifeLoop`, `CognitiveGraphEngine`, `InitiativeEngine`, `AutoDreamEngine`, `IdentityStore`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`, `jaeger-memory`, `jaeger-orchestration`.
- Declared external packages: none.
- Sibling packages imported in source: `jaeger-contracts`, `jaeger-memory`, `jaeger-orchestration`.
- Imported but not declared in `pyproject.toml`: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
