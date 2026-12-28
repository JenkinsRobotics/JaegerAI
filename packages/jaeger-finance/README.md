# jaeger-finance

## What it owns

Personal finance SQLite WAL ledger, budgets, recurring subscription detection, bill alerts, and spend anomaly analysis (advisory & fail-closed).

## Key entrypoints

- `src/jaeger_finance/__init__.py`: package exports.
- `src/jaeger_finance/store.py`
- `src/jaeger_finance/analyzer.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_finance` (`__all__`, 14 names): `FinanceAnalyzer`, `Budget`, `ApprovalRequiredError`, `AutoSpendForbiddenError`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
