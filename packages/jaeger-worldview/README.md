# jaeger-worldview

## What it owns

JaegerAI modular Worldview geospatial extension (Gateway-owned typed events, offline fixtures, per-session state).

## Key entrypoints

- `src/jaeger_worldview/__init__.py`: package exports.
- `src/jaeger_worldview/service.py`
- `src/jaeger_worldview/providers.py`
- `src/jaeger_worldview/schema.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_worldview` (`__all__`, 26 names): `WorldviewService`, `WorldviewEvent`, `LiveUSGSSeismicProvider`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
