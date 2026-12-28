# jaeger-loop

## What it owns

Clean onion-middleware AgentLoop with phase verdicts, RW-lock parallel tool execution, and full port wiring.

## Key entrypoints

- `src/jaeger_loop/__init__.py`: package exports.
- `src/jaeger_loop/loop.py`
- `src/jaeger_loop/turn.py`
- `src/jaeger_loop/primitives.py`
- `src/jaeger_loop/verification_receipt.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_loop` (`__all__`, 83 names): `AgentLoop`, `LoopMiddleware`, `TurnContext`, `TurnVerdict`, `CancelScope`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`, `jaeger-events`, `jaeger-lsp`, `jaeger-models`, `jaeger-tools`, `jaeger-memory`, `jaeger-reliability`.
- Declared external packages: none.
- Sibling packages imported in source: `jaeger-contracts`, `jaeger-events`, `jaeger-lsp`, `jaeger-memory`, `jaeger-models`, `jaeger-reliability`, `jaeger-tools`.
- Imported but not declared in `pyproject.toml`: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
