# OpenJarvis Modular Extension Pack for JaegerAI

A self-contained, pure-Python-stdlib pack of 6 modular workspace extensions adapted from **OpenJarvis** (Apache-2.0) for JaegerAI. Every extension is independently installable, swappable, testable, and requires zero external infrastructure daemons, zero Docker, zero PostHog, and zero monkey-patches.

## Extension Catalog

| Plugin ID | Slot Type | Registered Tools | Hooks | Description |
| :--- | :--- | :--- | :--- | :--- |
| `injection-guardrail` | `guardrail` | `scan_prompt_injection`, `audit_data_boundary` | `on_message`, `on_tool_call` | Detects prompt injection, chat-template delimiter spoofing, shell/exfiltration directives, and jailbreaks; audits static config data boundaries without reading user content. |
| `skill-tool-translator` | `skill_importer` | `translate_skill_tools` | — | Rewrites foreign Claude Code / Hermes / OpenClaw tool names (`Bash`→`shell_exec`, `Read`→`read_file`, etc.) in skill markdown bodies and YAML `allowed-tools` headers, warning on untranslated CamelCase tools. |
| `personal-sync-rag` | `connector` | `sync_personal_folder`, `search_personal_knowledge` | — | SQLite WAL incremental sync engine with pre-fetch `sync_started_at` watermark cursors, FTS5 BM25 + metadata/recency Reciprocal Rank Fusion (`rrf_fuse`), and local Markdown/Obsidian folder sync. |
| `loop-guard-rlm` | `orchestrator` | `check_loop_thrash`, `rlm_chunk_text` | `on_tool_call` | Detects identical tool-call loops, alternating `A<->B` oscillation, and no-progress streaks with recovery hints; splits huge logs/texts into overlapping bounded RLM map-reduce chunks. |
| `browser-axtree` | `browser_grounding` | `compress_axtree` | — | Compresses verbose browser accessibility trees into compact numbered interactive reference lists (`[1] button "Submit"`), dropping decorative/empty nodes to reduce token overhead. |
| `hybrid-minions` | `orchestrator` | `plan_hybrid_minions` | — | Clean-room native Cloud-Supervisor + Local-oMLX-Worker protocol respecting Apple Silicon 32 GB RAM caps (max 1 heavy resident local model) with measured token reduction. |

## Offline Install, Swap, and Disable

Each extension directory (`extensions/openjarvis/<plugin-id>/`) is a complete Jaeger workspace extension containing `plugin.json`, `extension.py`, and `test_extension.py`.

1. **Install locally (offline):** Copy any individual extension directory into your Jaeger plugins directory (default `~/.jaeger/plugins/<plugin-id>/`):
   ```bash
   cp -R extensions/openjarvis/injection-guardrail ~/.jaeger/plugins/injection-guardrail
   ```
2. **Swap a slot implementation:** Because each extension registers into a typed slot (`guardrail`, `skill_importer`, `connector`, `orchestrator`, `browser_grounding`), you can replace any extension with another plugin providing the same `slot_type` without touching Jaeger core packages.
3. **Disable or remove:** Disable the plugin via Jaeger Gateway plugin controls (`enabled = 0`) or remove its directory from `~/.jaeger/plugins/`. Each extension implements `teardown()` to cleanly release in-memory state and SQLite handles.

## Running Verification Tests

```bash
PYTHONDONTWRITEBYTECODE=1 ~/.jaeger/venv/bin/pytest --import-mode=importlib \
  tests/test_openjarvis_extension_pack.py \
  extensions/openjarvis/*/test_extension.py
```

## License & Attribution

Licensed under **Apache-2.0**.

Adapted from **OpenJarvis** (Apache-2.0) by **OpenJarvis Contributors** (Stanford Hazy Research / Scaling Intelligence Lab). All extensions in this pack are clean-room pure-stdlib implementations tailored for JaegerAI's workspace extension runtime and 32 GB Apple Silicon budget.
