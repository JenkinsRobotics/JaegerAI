# jaeger-tools

## What it owns

Standalone ToolRegistry with progressive discovery, swappable EditEngines (SearchReplace + ApplyPatch), RepoMap, and sandboxed shell.

## Key entrypoints

- `src/jaeger_tools/__init__.py`: package exports.
- `src/jaeger_tools/tool_registry.py`
- `src/jaeger_tools/registry.py`
- `src/jaeger_tools/editors.py`
- `src/jaeger_tools/worktree_pool.py`
- `src/jaeger_tools/queries/`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_tools` (`__all__`, 92 names): `ToolRegistry`, `WorktreePool`, `ApplyPatchEditor`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`, `jaeger-authority`, `jaeger-lsp`, `jaeger-macos`.
- Declared external packages: none.
- Sibling packages imported in source: `jaeger-authority`, `jaeger-contracts`, `jaeger-lsp`, `jaeger-macos`.
- Imported but not declared in `pyproject.toml`: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
