# jaeger-travel

## What it owns

Personal travel SQLite WAL itinerary store, timezone-aware timeline builder, conflict detector, and customizable packing checklist (advisory, fail-closed).

## Key entrypoints

- `src/jaeger_travel/__init__.py`: package exports.
- `src/jaeger_travel/planner.py`
- `src/jaeger_travel/store.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_travel` (`__all__`, 9 names): `TravelPlanner`, `TravelStore`, `Trip`, `AutoBookingForbiddenError`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
