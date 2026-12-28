# jaeger-evals

## What it owns

SpanTree agentic trajectory evaluators (pydantic-ai) and compaction verifier (AG2).

## Key entrypoints

- `src/jaeger_evals/__init__.py`: package exports.
- `src/jaeger_evals/agent_benchmark.py`
- `src/jaeger_evals/creative_benchmark.py`
- `src/jaeger_evals/pressure_benchmark.py`
- `src/jaeger_evals/maintenance_suite.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_evals` (`__all__`, 97 names): `AgentBenchmarkReport`, `CreativeBenchmarkReport`, `AgentSessionRunner`, `SpanTree`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Sibling packages imported in source: `jaeger-tools`.
- Imported but not declared in `pyproject.toml`: `jaeger-tools`.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
