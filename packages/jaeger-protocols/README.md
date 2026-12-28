# jaeger-protocols

## What it owns

AG-UI, A2UI, and ACP protocol adapters for external editors and surfaces.

## Key entrypoints

- `src/jaeger_protocols/__init__.py`: package exports.
- `src/jaeger_protocols/interop.py`
- `src/jaeger_protocols/hive.py`
- `src/jaeger_protocols/ros2_bridge.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_protocols` (`__all__`, 13 names): `HiveMeshNode`, `HiveLease`, `ROS2ZenohBridge`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`.
- Declared external packages: none.
- Sibling packages imported in source: `jaeger-contracts`.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
