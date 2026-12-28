# jaeger-mcp

## What it owns

Synthesized MCP runtime primitives: fail-closed policy/redaction, disk tool-schema cache, Seatbelt stdio sandboxing, prompts/roots, and read-only auto-recovery.

## Key entrypoints

- `src/jaeger_mcp/__init__.py`: package exports.
- `src/jaeger_mcp/client.py`
- `src/jaeger_mcp/server.py`
- `src/jaeger_mcp/policy.py`
- `src/jaeger_mcp/schema_cache.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_mcp` (`__all__`, 67 names): `JaegerMCPServer`, `LiveMCPManager`, `MCPApprovalPolicy`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`, `jaeger-tools`.
- Declared external packages: none.
- Sibling packages imported in source: `jaeger-contracts`, `jaeger-tools`.
- Imported but not declared in `pyproject.toml`: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
