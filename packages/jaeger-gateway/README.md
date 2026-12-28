# jaeger-gateway

## What it owns

Standalone single-fiber Gateway server, zombie-fenced SSE streams, WAL session/approval store & fail-closed WS/HTTP auth.

## Key entrypoints

- `src/jaeger_gateway/__init__.py`: package exports.
- `src/jaeger_gateway/server.py`
- `src/jaeger_gateway/runtime.py`
- `src/jaeger_gateway/routes_canonical_ws.py`
- `src/jaeger_gateway/runtime_modules/runtime_bootstrap.py`
- `src/jaeger_gateway/compat/`
- `src/jaeger_gateway/contracts/`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_gateway` (`__all__`, 30 names): `ModularGatewayRuntime`, `create_gateway_app`, `serve_modular_gateway`, `GatewayStore`, `GatewayAuthPolicy`, `RunCoordinator`.
## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-acp`, `jaeger-authority`, `jaeger-channels`, `jaeger-checkpoints`, `jaeger-cognition`, `jaeger-contracts`, `jaeger-events`, `jaeger-loop`, `jaeger-macos`, `jaeger-mcp`, `jaeger-memory`, `jaeger-models`, `jaeger-orchestration`, `jaeger-protocols`, `jaeger-realtime`, `jaeger-reliability`, `jaeger-skills`, `jaeger-status`, `jaeger-tools`.
- Declared external packages: `aiohttp`, `PyJWT`, `pydantic`.
- Optional extras: `business`, `minecraft`, `addons`, `full`.
- Sibling packages imported in source: `jaeger-acp`, `jaeger-authority`, `jaeger-avatar`, `jaeger-business`, `jaeger-channels`, `jaeger-checkpoints`, `jaeger-cognition`, `jaeger-contracts`, `jaeger-droid`, `jaeger-embodiment-minecraft`, `jaeger-events`, `jaeger-finance`, `jaeger-hardware`, `jaeger-loop`, `jaeger-lsp`, `jaeger-macos`, `jaeger-mcp`, `jaeger-memory`, `jaeger-models`, `jaeger-orchestration`, `jaeger-protocols`, `jaeger-realtime`, `jaeger-reliability`, `jaeger-shopping`, `jaeger-skills`, `jaeger-status`, `jaeger-tools`, `jaeger-travel`, `jaeger-vision`, `jaeger-whisper-stt`, `jaeger-worldview`, `jaeger-youtube`.
- Imported but not declared in `pyproject.toml`: `jaeger-finance`, `jaeger-lsp`, `jaeger-shopping`, `jaeger-travel`, `jaeger-whisper-stt`.
- Top layer: the Gateway composes the standalone packages. Other packages must not import `jaeger_gateway`.
- Package map and edit rules: root `ARCHITECTURE.md`.
