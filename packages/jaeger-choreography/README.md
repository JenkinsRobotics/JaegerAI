# jaeger-choreography

## What it owns

Chassis-agnostic keyframe timeline engine, BPM beat sequencer, and Rehearsal static safety validator.

## Key entrypoints

- `src/jaeger_choreography/__init__.py`: package exports.
- `src/jaeger_choreography/timeline.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_choreography` (`__all__`, 12 names): `TimelineClip`, `TimelinePlayer`, `TimelineLibrary`, `rehearse_clip`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
