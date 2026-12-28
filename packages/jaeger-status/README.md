# jaeger-status

## What it owns

Authoritative module catalog, dependency graph, and evidence-backed status ledger for JaegerAI.

## Key entrypoints

- `src/jaeger_status/__init__.py`: package exports.
- `src/jaeger_status/service.py`
- `src/jaeger_status/catalog.py`
- `src/jaeger_status/graph.py`
- `src/jaeger_status/ledger.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_status` (`__all__`, 20 names): `ModuleStatusService`, `ModuleGraph`, `EvidenceLedger`, `StatusEventIngestor`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`.
- Declared external packages: none.
- Sibling packages imported in source: `jaeger-contracts`.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
