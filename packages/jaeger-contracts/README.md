# jaeger-contracts

## What it owns

Zero-dependency pure wire envelopes and local Python SPI protocols for JaegerAI.

## Key entrypoints

- `src/jaeger_contracts/__init__.py`: package exports.
- `src/jaeger_contracts/ports.py`
- `src/jaeger_contracts/wire.py`
- `src/jaeger_contracts/types.py`
- `src/jaeger_contracts/completion.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_contracts` (`__all__`, 102 names): `ModelPort`, `ToolPort`, `StateMemoryPort`, `EventBusPort`, `PolicyPort`, `SandboxPort`, `EmbodimentPort`, `ModuleStatusPort`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
