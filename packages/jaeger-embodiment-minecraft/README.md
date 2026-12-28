# jaeger-embodiment-minecraft

## What it owns

Headless Mineflayer Minecraft embodiment for 24/7 idle persistence (implements EmbodimentPort).

## Key entrypoints

- `src/jaeger_embodiment_minecraft/__init__.py`: package exports.
- `src/jaeger_embodiment_minecraft/embodiment.py`
- `src/jaeger_embodiment_minecraft/skill_library.py`
- `src/jaeger_embodiment_minecraft/control_primitives/`
- `src/jaeger_embodiment_minecraft/mineflayer/`
- `tests/`: package unit tests.
- `pyproject.toml`: package metadata and declared dependencies.

## Public API

Exported from `jaeger_embodiment_minecraft` (`__all__`, 6 names): `MinecraftEmbodiment`, `MinecraftSkillLibrary`, `MinecraftSkill`.

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): none.
- Declared external packages: none.
- Sibling packages imported in source: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in.
- Package map and edit rules: root `ARCHITECTURE.md`.
