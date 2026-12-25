# Salvaged Legacy Extensions

Modular, pure-Python-stdlib JaegerAI extensions extracted from legacy Jenkins Robotics repositories audited in [`docs/architecture/LEGACY_REPOS_SALVAGE_AUDIT.md`](../../docs/architecture/LEGACY_REPOS_SALVAGE_AUDIT.md).

## Extensions

| Extension ID | Slot Type | Tools | Legacy Source Repo |
| --- | --- | --- | --- |
| `mscript-choreography` | `orchestrator` | `parse_mscript`, `step_mscript_timeline` | `jaeger-module-animation` (`jaeger_animation/procedural/mscript_engine.py`, `jaeger_animation/docs/MSCRIPT.md`) |
| `gguf-model-inspector` | `engine` | `inspect_gguf_file`, `estimate_gguf_memory` | `jaeger-module-omni` (`jaeger_omni_v2/gguf_read.py`) |
| `cad-svg-sketcher` | `connector` | `generate_cad_sketch`, `list_cad_templates` | `sketch-of-the-day` (`sketch_of_the_day.py`) |

## Contract & Safety Guarantees

- **100% pure Python stdlib** — zero third-party or native runtime dependencies.
- **Hardware-safe & offline-safe** — zero network calls, zero hardware bus side effects, zero hardcoded personal paths or secrets.
- **Full `PluginRuntime` + `ExtensionSlotRegistry` parity** — every extension implements `register(ctx)` (registering typed tools and a typed slot via `ctx.register_slot(...)`) and `teardown()`.
- **Bounded file size** — every file stays under 500 LOC.

## Verification

```bash
PYTHONDONTWRITEBYTECODE=1 ~/.jaeger/venv/bin/python -m pytest --import-mode=importlib -q tests/test_salvaged_extensions.py extensions/salvaged/*/test_extension.py
```
