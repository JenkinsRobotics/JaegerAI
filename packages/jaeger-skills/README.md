# jaeger-skills

## What it owns

Standalone skill frontmatter parser, validator, versioned history store, and keyword ranker.

## Key entrypoints

- `src/jaeger_skills/__init__.py`: package exports.
- `src/jaeger_skills/store.py`
- `src/jaeger_skills/index.py`
- `src/jaeger_skills/retrieval.py`
- `src/jaeger_skills/skills_guard.py`
- `src/jaeger_skills/unified_index.py`
- `src/jaeger_skills/progressive_loader.py`
- `src/jaeger_skills/plugin_catalog.py`
- `src/jaeger_skills/plugin_lifecycle.py`
- `src/jaeger_skills/catalog/`: curated, pinned, reviewed plugin catalog YAML entries and `removed.yaml` kill list.
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_skills` (`__all__`, 93 names): `WorkspaceSkillStore`, `SkillIndexEntry`, `SkillRetrievalResult`, `UnifiedSkillIndex`, `ProgressiveSkillLoader`, `PluginCatalogGate`, `PluginLifecycleManager`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-contracts`.
- Declared external packages: `pyyaml`.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
