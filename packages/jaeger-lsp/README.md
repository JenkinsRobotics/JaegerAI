# jaeger-lsp

## What it owns

Fast post-edit syntax, type, and lint diagnostics for Python, JSON, JS/TS, and Swift.

## Key entrypoints

- `src/jaeger_lsp/__init__.py`: package exports.
- `src/jaeger_lsp/diagnostics.py`
- `src/jaeger_lsp/manager.py`
- `src/jaeger_lsp/client.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_lsp` (`__all__`, 25 names): `LSPManager`, `Diagnostic`, `DiagnosticReport`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
