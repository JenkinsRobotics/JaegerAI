# jaeger-memory

## What it owns

SQLite checkpoints & memory, disk tool-output offloading, pure context assembly, tiered compaction, and isolated git snapshots.

## Key entrypoints

- `src/jaeger_memory/__init__.py`: package exports.
- `src/jaeger_memory/store.py`
- `src/jaeger_memory/learning.py`
- `src/jaeger_memory/compactor.py`
- `src/jaeger_memory/unified_knowledge.py`
- `src/jaeger_memory/intake/`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_memory` (`__all__`, 84 names): `SqliteStateMemory`, `SpecialistMemoryStore`, `UnifiedKnowledgeFacade`, `LocalWikiStore`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`, `jaeger-authority`, `jaeger-macos`.
- Declared external packages: none.
- Sibling packages imported in source: `jaeger-authority`, `jaeger-contracts`, `jaeger-macos`.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
