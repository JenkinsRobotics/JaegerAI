# jaeger-reliability

## What it owns

Error classification, credential pool failover, zero-event retries, schema argument repair, and stuck-loop watchdog.

## Key entrypoints

- `src/jaeger_reliability/__init__.py`: package exports.
- `src/jaeger_reliability/engine.py`
- `src/jaeger_reliability/errors.py`
- `src/jaeger_reliability/tool_repair.py`
- `src/jaeger_reliability/storage_guard.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_reliability` (`__all__`, 30 names): `ReliabilityEngine`, `ClassifiedError`, `classify_error`, `CredentialPool`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
