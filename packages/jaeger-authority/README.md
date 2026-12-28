# jaeger-authority

## What it owns

Standalone composable fail-closed PolicyEngine and OS/container SandboxPort backends for JaegerAI.

## Key entrypoints

- `src/jaeger_authority/__init__.py`: package exports.
- `src/jaeger_authority/engine.py`
- `src/jaeger_authority/sandbox.py`
- `src/jaeger_authority/inspectors.py`
- `src/jaeger_authority/safety_floor.py`
- `src/jaeger_authority/detectors/`
- `src/jaeger_authority/profiles/`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_authority` (`__all__`, 88 names): `PolicyEngine`, `HardwareSafetyInspector`, `MacOsSeatbeltSandbox`, `PermissionRules`.
## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`, `jaeger-events`.
- Declared external packages: none.
- Sibling packages imported in source: `jaeger-contracts`, `jaeger-events`.
- Imported but not declared in `pyproject.toml`: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
