# jaeger-shopping

## What it owns

Personal shopping SQLite WAL price watchlist, history snapshots, price-drop alerts, and order warranty/return ledger (strictly advisory, fail-closed).

## Key entrypoints

- `src/jaeger_shopping/__init__.py`: package exports.
- `src/jaeger_shopping/store.py`
- `src/jaeger_shopping/monitor.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_shopping` (`__all__`, 11 names): `ShoppingMonitor`, `PriceAlert`, `AutoPurchaseForbiddenError`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
