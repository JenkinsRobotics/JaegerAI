# jaeger-orchestration

## What it owns

Subagent orchestration with spawn permission intersection, eviction-safe SQLite mailboxes, HubArbiter, and CronScheduler.

## Key entrypoints

- `src/jaeger_orchestration/__init__.py`: package exports.
- `src/jaeger_orchestration/orchestrator.py`
- `src/jaeger_orchestration/assignment_runtime.py`
- `src/jaeger_orchestration/task_board.py`
- `src/jaeger_orchestration/routines.py`
- `src/jaeger_orchestration/governor.py`
- `src/jaeger_orchestration/live_work.py`
- `src/jaeger_orchestration/plan_artifacts.py`
- `src/jaeger_orchestration/plan_supervision.py`
- `src/jaeger_orchestration/delegation.py`
- `src/jaeger_orchestration/step_run_links.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_orchestration` (`__all__`, 159 names): `SubagentOrchestrator`, `AssignmentRuntime`, `TaskBoard`, `RoutineStore`, `ResourceGovernor`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`, `jaeger-events`, `jaeger-loop`, `jaeger-models`.
- Declared external packages: none.
- Sibling packages imported in source: `jaeger-contracts`, `jaeger-models`.
- Imported but not declared in `pyproject.toml`: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
