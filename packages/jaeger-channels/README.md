# jaeger-channels

## What it owns

Standalone multi-channel notification & messaging relay (SQLite WAL outbox with secret redaction).

## Key entrypoints

- `src/jaeger_channels/__init__.py`: package exports.
- `src/jaeger_channels/relay.py`
- `src/jaeger_channels/pairing.py`
- `src/jaeger_channels/adapters.py`
- `src/jaeger_channels/webhook.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_channels` (`__all__`, 33 names): `ChannelHub`, `ChannelPairingStore`, `SUPPORTED_CHANNELS`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-authority`.
- Declared external packages: none.
- Sibling packages imported in source: `jaeger-authority`.
- Imported but not declared in `pyproject.toml`: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
