# jaeger-youtube

## What it owns

Flagship YouTube Channel Studio & 32GB Single-Heavy-Model Phased Research Pack.

## Key entrypoints

- `src/jaeger_youtube/__init__.py`: package exports.
- `src/jaeger_youtube/playlist_kb.py`
- `src/jaeger_youtube/studio.py`
- `src/jaeger_youtube/research.py`
- `src/jaeger_youtube/feed.py`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_youtube` (`__all__`, 41 names): `YouTubeReferenceLibrary`, `YouTubeStudioStore`, `FeedStore`, `MediaArchiveStore`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
