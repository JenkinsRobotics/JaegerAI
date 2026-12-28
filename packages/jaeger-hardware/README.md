# jaeger-hardware

## What it owns

JP01 robotics hardware protocol, L2 E-Stop latch, and physical droid EmbodimentPort.

## Key entrypoints

- `src/jaeger_hardware/__init__.py`: package exports.
- `src/jaeger_hardware/safety.py`
- `src/jaeger_hardware/registry.py`
- `src/jaeger_hardware/jp01.py`
- `src/jaeger_hardware/safety_supervisor.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_hardware` (`__all__`, 63 names): `EStopLatch`, `DeviceRegistry`, `SafetySupervisorDaemon`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`.
- Declared external packages: `Pillow`.
- Sibling packages imported in source: `jaeger-contracts`.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
