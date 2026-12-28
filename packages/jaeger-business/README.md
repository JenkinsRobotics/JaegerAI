# jaeger-business

## What it owns

Autonomous multi-role business team, budgets, SOP playbooks, and approval gates (SQLite WAL).

## Key entrypoints

- `src/jaeger_business/__init__.py`: package exports.
- `src/jaeger_business/team.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_business` (`__all__`, 4 names): `BusinessStore`, `BusinessProject`, `TeamRole`, `DEFAULT_TEAM_ROLES`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
