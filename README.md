<h1 align="center">JaegerAI</h1>

<p align="center">
  <strong>Your local-first AI companion and personal command center — private by default, built to actually get work done.</strong><br>
  <em>Talk, organize your projects, follow a calm ad-free feed, and let specialized agents help across your computer — with you always in control.</em>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-1.0.8-0A84FF?style=for-the-badge" alt="Version 1.0.8">
  <img src="https://img.shields.io/badge/license-Apache--2.0-2EA44F?style=for-the-badge" alt="Apache-2.0">
  <img src="https://img.shields.io/badge/platforms-macOS%20%7C%20Linux%20%7C%20Windows-5B8DEF?style=for-the-badge" alt="macOS | Linux | Windows">
  <img src="https://img.shields.io/badge/python-3.11--3.12-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.11-3.12">
</p>

---

## JaegerAI Gateway and WebUI

This repository contains the JaegerAI Gateway, runtime, storage, tools, and the independently built [WebUI](frontend/web/README.md). The Gateway exposes HTTP APIs and the versioned JSON-RPC WebSocket at `/v1/rpc/ws`. The operator CLI includes the single-turn `ask` command.

Jaeger has one interface. Open it in a browser or use the macOS menu bar app, which loads the same Gateway page. Previous clients and the [retired classic layout](https://github.com/JenkinsRobotics/UI-Playground/tree/main/archived-jaegerai-frontend/inherited-classic) are archived in UI Playground.

## Quick Start

Choose the track that fits you best:

### Option 1 — Try It Fast on macOS, Linux, or Windows (**Jaeger Core**)

**Jaeger Core** is the lightweight, portable edition. It gives you the Gateway, chat APIs, memory, and model manager with **no Node.js, MLX, or native Mac tooling required** (only Python 3.11 or 3.12).

1. Download **`jaeger-core-1.0.8.zip`** from [GitHub Releases](https://github.com/JenkinsRobotics/JaegerAI/releases/latest) and extract it.
2. Run the one-line installer for your system:

| Platform | Install Command |
|---|---|
| **macOS (Apple Silicon & Intel)** | `python3 install-core.py` |
| **Linux (x64 / arm64)** | `python3 install-core.py` |
| **Windows (x64 PowerShell)** | `py -3.12 install-core.py` |

3. Run the Gateway command printed at the end of installation. Use `jaeger_ai ask` or connect a separate client to the Gateway API.

> **Privacy by design:** Every Core install starts fresh with a neutral profile and isolated local storage in `~/.jaeger/core`. Set `JAEGER_WORKSPACE` to point Jaeger at any folder you want it to work in.

---

### Option 2 — Source install (**Apple Silicon Source Checkout**)

The full profile installs the Gateway and builds the live WebUI into the external Jaeger cache. It requires Python 3.11 or 3.12 and Bun.

```bash
git clone https://github.com/JenkinsRobotics/JaegerAI.git
cd JaegerAI

# One-command reproducible install (profiles: core | business | companion | droid | full)
./install.sh --profile full

# Verify packages, binaries, and the Gateway
./jaeger doctor

# Start the local Gateway and WebUI (:33418)
./jaeger start
./jaeger open

# On macOS, start or reopen Jaeger through its menu bar icon
./jaeger app

# Send a single prompt
./jaeger ask "status?"
```

Need more detail? See [docs/getting-started.md](docs/getting-started.md).

`./jaeger app` starts the local Gateway if needed and builds the macOS host on first launch. The macOS host requires the Xcode command-line tools. Closing its window leaves the JaegerAI icon in the menu bar.

---

## For Developers & Engineers

Under the hood, JaegerAI is engineered as a **100% modular, zero-daemon cognitive platform**:

- **Zero external infrastructure:** Pure embedded **SQLite WAL** + in-process **`asyncio`**. No Redis, Postgres, RabbitMQ, Docker, or Electron required.
- **Standalone Python packages:** Every domain lives under `packages/jaeger-*` with strict AST-enforced layering (`dev/tests/test_package_layering.py`) so standalone packages never depend on the top-level product shell.
- **Zero in-repo runtime clutter:** Virtualenvs live outside the repo (`~/.jaeger/venv`), and bytecode caching stays disabled (`PYTHONDONTWRITEBYTECODE=1`).
- **Fail-closed safety & sandbox escalation:** Shell commands run inside a macOS Seatbelt sandbox by default (`workspace_sandbox`). Commands that legitimately need host access can request per-command `unsandboxed=True` escalation, which is gated through `PolicyEngine` owner approval — alongside immutable approval gates for publishing, spending, external messages, and hardware E-Stop.
- **24/7 32 GB Apple Silicon memory discipline:** `jaeger_orchestration.ResourceGovernor` enforces a 3-tier priority scheduler (`OWNER_WORK` > `AWARENESS_SAFETY` > `IDLE_LIFE`) with at most one heavy model (LLM or VLM) resident at a time, hard-pruned camera frame buffers, and live `sysmon` WindowServer memory pressure relief.

<details>
<summary><strong>Explore the 36 Standalone Packages (Architecture Map)</strong></summary>

| Layer | Standalone Packages | Purpose |
|---|---|---|
| **Core Spine & Models** | `jaeger-contracts`, `jaeger-events`, `jaeger-reliability`, `jaeger-models` | Zero-dep `Protocol` ports, streaming Ollama/OpenAI/Anthropic/OpenRouter providers, Hardware-Fit Cookbook (`hwfit`), blind/consensus `ModelRoundtable`, cost & rate-limit telemetry |
| **Authority & Security** | `jaeger-authority`, `jaeger-skills`, `jaeger-mcp`, `jaeger-checkpoints` | Fail-closed policy engine, macOS Seatbelt sandbox profiles, secret redaction (`redact_text`), Skills Guard AST auditor, live MCP 2.x client |
| **Cognition & Memory** | `jaeger-cognition`, `jaeger-memory`, `jaeger-loop`, `jaeger-orchestration` | 24/7 `CognitiveLifeLoop` + SQLite WAL `WorldModelStore`, dual `BUILD`/`PLAN` execution modes, durable `SqlitePregelCheckpointer`, `DeepResearchEngine`, Kanban & reminders, `ResourceGovernor`, zero-sudo `sysmon` |
| **Feed, Creator & Channels** | `jaeger-business`, `jaeger-youtube`, `jaeger-channels` | Autonomous business team with spend caps & owner approval gates; calm local BYOS Feed + Creator pipeline; Discord, Slack, Telegram & iMessage adapters |
| **Voice, Vision & Embodiment** | `jaeger-kokoro-tts`, `jaeger-whisper-stt`, `jaeger-realtime`, `jaeger-vision`, `jaeger-droid`, `jaeger-embodiment-minecraft`, `jaeger-hardware` | Apple Silicon MLX Kokoro 24 kHz TTS (with viseme lip-sync), Whisper STT, ambient speech gate & barge-in, rolling-pruned camera buffer, Droid Mode, Mineflayer co-op, hardware `EStopLatch` |
| **Avatar** | `jaeger-avatar` | Canonical `avatar/v1` pack discovery and metadata |
| **Tools, macOS & Gateway** | `jaeger-evals`, `jaeger-protocols`, `jaeger-tools`, `jaeger-browser`, `jaeger-lsp`, `jaeger-macos`, `jaeger-gateway` | Trajectory evals, retained evidence paging, domain-guarded browser & host/sidebar navigation, native Apple Mail / Calendar / Reminders / Notes, standalone `aiohttp` Gateway with OpenAI-compatible `/v1/chat/completions` & SSE event spine |

</details>

### Building & Verifying Locally

```bash
# Run backend verification, architecture and codegen checks
./jaeger verify
# Run the frontend checks and external-cache build
./jaeger verify frontend

# Build the portable Jaeger Core release ZIP from source
python3 scripts/build-core.py --output dist-core
```

---

## License & Attributions

JaegerAI is open source under the **Apache License 2.0**. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for attributions to all permissively licensed open-source projects used across our packages.
