# jaeger-acp

## What it owns

Agent Client Protocol (ACP) JSON-RPC stdio adapter, login-shell PATH hydration, git worktree isolation & cross-agent fallback bridge.

## Key entrypoints

- `src/jaeger_acp/__init__.py`: package exports.
- `src/jaeger_acp/client.py`
- `src/jaeger_acp/bridge.py`
- `src/jaeger_acp/worktree.py`
- `src/jaeger_acp/registry.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_acp` (`__all__`, 13 names): `AcpSession`, `AcpAgentBridge`, `AcpWorktreeManager`, `discover_acp_agents`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Sibling packages imported in source: `jaeger-models`.
- Imported but not declared in `pyproject.toml`: `jaeger-models`.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
