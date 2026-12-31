# jaeger-models

## What it owns

Standalone ModelProfile catalog, local-first + auxiliary router, sticky fallback, and ReplayModel.

## Key entrypoints

- `src/jaeger_models/__init__.py`: package exports.
- `src/jaeger_models/router.py`
- `src/jaeger_models/providers.py`
- `src/jaeger_models/catalog.py`
- `src/jaeger_models/preflight.py`
- `src/jaeger_models/fallback_chain.py`
- `src/jaeger_models/provider_schema.py`
- `src/jaeger_models/provider_health.py`
- `src/jaeger_models/mlx_discovery.py`
- `src/jaeger_models/provider_usage.py`
- `src/jaeger_models/provider_telemetry.py`
- `src/jaeger_models/provider_telemetry_store.py`
- `src/jaeger_models/provider_telemetry_summary.py`
- `src/jaeger_models/task_router.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_models` (`__all__`, 236 names): `PreflightGate`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`, `jaeger-reliability`.
- Declared external packages: `httpx`.
- Sibling packages imported in source: `jaeger-contracts`, `jaeger-reliability`.
- Imported but not declared in `pyproject.toml`: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
