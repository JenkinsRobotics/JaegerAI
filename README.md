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
  <img src="https://img.shields.io/badge/react-19%20%2B%20Three.js%20VRM-61DAFB?style=for-the-badge&logo=react&logoColor=black" alt="React 19 + VRM">
</p>

---

## Version 1.0.8

Jaeger AI 1.0.8 delivers the unified **Codex-Grade React 19 App**, **Apple iOS 26–28 Liquid Glass Multi-Device Adaptive UI** (Mac, iPad, iPhone, foldable iPhone Duo), **Droid OS** (Stages 0–3), full-duplex voice, 60-case behavioral consistency evals, ACI `DomainToolsetRouter` (`<= 24` schemas/turn), modular `< 500 LOC` Strangler-Fig Gateway & UI architecture, native macOS window tiling, and the universal SwiftUI `apple-shell` + upgraded `macos-shell`: durable disk-persisted E-Stop + out-of-band
`SafetySupervisorDaemon` (250 ms dead-man watchdog, `boot_id`/`arm_epoch`
fencing), `ChassisProfile` + `DeviceRegistry`, single-owner `SharedCameraHub`
and governed `LiveVisionReasoner`, Gateway-owned `HeadlessVoiceService`,
honest `PowerManager` load shedding, Reachy-inspired `LayeredMotionBlender` +
`SoundDoATracker` + `AnimatronicBustDriver`, REP-103 `SpatialWorldStore`,
sub-20 ms reflexive `MobilityController`, optional `ROS2ZenohBridge`,
multi-node `HiveMeshNode`, native authenticated `/v1/ws`, and `./jaeger droid sim`.
See the [Studio architecture & launch notes](jaeger_ai/interfaces/studio/README.md),
[CHANGELOG](CHANGELOG.md), and [autonomy roadmap](docs/autonomy-roadmap.md).

## What is JaegerAI?

Most AI tools are just a blank chat box in a browser tab that forgets you the moment you close it. **JaegerAI** is a full desktop AI workspace that runs right on your own machine:

- **One place for your work, ideas, and tools:** Chat naturally, organize long-term projects and tasks, follow your favorite channels without algorithmic noise, and coordinate creative work from one clean 6-tab interface.
- **A companion you can actually talk to:** Hear replies in a natural **24 kHz neural voice** (Kokoro) and pick the visual presence you prefer — a clean animated face, custom 2D portraits, or a crisp 3D VRM avatar — or hide the avatar whenever you want pure focus.
- **Your data stays yours:** Everything runs locally on your Mac, Linux, or Windows computer with **no mandatory cloud account, no Docker, and no external database servers**. Use local models (Ollama, llama.cpp, MLX), cloud models, or mix both.
- **Real action, safely gated:** Jaeger can read files, open websites in a built-in sidebar browser or Safari, run research, and help build software — while keeping risky or external actions locked behind **explicit your-eyes-first approval** and a one-click **E-Stop**.

---

## Inside the 6-Tab Workspace

Everything in JaegerAI is organized into six focused spaces plus a unified **Settings** hub:

| Tab | What you do here |
|---|---|
| **Chat** | One continuous, searchable conversation with streamed replies, neural Read Aloud, live tool activity, and a built-in right-hand Browser pane. |
| **Work** | Turn goals into structured action using PARA organization, a local Kanban board, multi-day goals, and automatic reminders. |
| **Office** | See the floor plan and a selected agent together in 3D, Pixel, Sprite Floor (2D), or Illustrated. Browse the [Office assets and agent roles](docs/office-assets.md). |
| **Feed** | Your calm, chronological, algorithm-free feed (YouTube channels without Shorts clutter, Substack, Reddit, RSS/Atom) with 1-click sidebar playback and Research Briefs. |
| **Creator** | Plan and track multi-platform content projects linked to your Work goals, hand off timelines (`.otio`) to external editors, and keep publishing fail-closed behind your approval. |
| **This Mac** | Live zero-sudo Apple Silicon system monitor (GPU, CPU, RAM, swap, thermals + 1-click memory relief), Droid / embodiment controls, and live Activity & Stack management. |

---

## Quick Start

Choose the track that fits you best:

### Option 1 — Try It Fast on macOS, Linux, or Windows (**Jaeger Core**)

**Jaeger Core** is the lightweight, portable edition. It gives you the full Gateway, chat, memory, model manager, and WebUI with **no Node.js, MLX, or native Mac tooling required** (only Python 3.11 or 3.12).

1. Download **`jaeger-core-1.0.8.zip`** from [GitHub Releases](https://github.com/JenkinsRobotics/JaegerAI/releases/latest) and extract it.
2. Run the one-line installer for your system:

| Platform | Install Command |
|---|---|
| **macOS (Apple Silicon & Intel)** | `python3 install-core.py` |
| **Linux (x64 / arm64)** | `python3 install-core.py` |
| **Windows (x64 PowerShell)** | `py -3.12 install-core.py` |

3. Run the Gateway command printed at the end of installation, then run the printed `jaeger_ai open` command for the new Studio UI. Its first launch installs the isolated desktop dependencies. The previous browser UI remains available at **http://127.0.0.1:8790**. Select your local (Ollama / llama.cpp) or cloud model in Models.

> **Privacy by design:** Every Core install starts fresh with a neutral profile and isolated local storage in `~/.jaeger/core`. Set `JAEGER_WORKSPACE` to point Jaeger at any folder you want it to work in.

---

### Option 2 — Full macOS Experience (**Apple Silicon Source Checkout**)

Includes the native macOS desktop shell & Menu Bar app (**Nexus**), neural 24 kHz Kokoro voice, Whisper speech-to-text, 2x Retina 3D VRM avatars, Apple Mail / Calendar / Reminders / Notes integrations, Droid Mode, and the live System Monitor.

```bash
git clone https://github.com/JenkinsRobotics/JaegerAI.git
cd JaegerAI

# One-command reproducible install (profiles: core | business | companion | droid | full)
./install.sh --profile full

# Verify packages, binaries, WebUI & live Gateway
./jaeger doctor

# Start the local Gateway (:33418) + WebUI (:8790) and open Nexus (:8798)
./jaeger start
./jaeger open

# Or chat straight from your terminal
./jaeger                  # Interactive streaming TUI
./jaeger ask "status?"    # Single-turn prompt
```

Need more detail? See [docs/getting-started.md](docs/getting-started.md).

---

## For Developers & Engineers

Under the hood, JaegerAI is engineered as a **100% modular, zero-daemon cognitive platform**:

- **Zero external infrastructure:** Pure embedded **SQLite WAL** + in-process **`asyncio`** + static **React 19 / Vite** bundles. No Redis, Postgres, RabbitMQ, Docker, or Electron required.
- **30 standalone Python packages + 6 React 19 UI packages:** Every domain lives under `packages/jaeger-*` with strict AST-enforced layering (`dev/tests/test_package_layering.py`) so standalone packages never depend on the top-level product shell.
- **Zero in-repo runtime clutter:** Virtualenvs live outside the repo (`~/.jaeger/venv`), UI builds output to `~/.cache/jaeger/`, and bytecode caching stays disabled (`PYTHONDONTWRITEBYTECODE=1`).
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
| **Avatar, Office & UI** | `jaeger-avatar`, `@jaeger/ui-protocol`, `@jaeger/ui-sdk`, `@jaeger/ui-kit`, `@jaeger/ui-avatar`, `@jaeger/ui-office`, `@jaeger/ui-features` | Canonical `avatar/v1` pack discovery, 2D portrait & 2x Retina 3D VRM 0.x/1.0 stage, interactive 2D Virtual Office, streaming Markdown, Context X-Ray, `Cmd+K` palette |
| **Tools, macOS & Gateway** | `jaeger-evals`, `jaeger-protocols`, `jaeger-tools`, `jaeger-browser`, `jaeger-lsp`, `jaeger-macos`, `jaeger-gateway` | Trajectory evals, retained evidence paging, domain-guarded browser & host/sidebar navigation, native Apple Mail / Calendar / Reminders / Notes, standalone `aiohttp` Gateway with OpenAI-compatible `/v1/chat/completions` & SSE event spine |

</details>

### Building & Verifying Locally

```bash
# Run full backend + AST package layering + hygiene + frontend Vitest + TypeScript + Vite build verification
./jaeger verify

# Build the portable Jaeger Core release ZIP from source
python3 scripts/build-core.py --output dist-core
```

---

## License & Attributions

JaegerAI is open source under the **Apache License 2.0**. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for attributions to all permissively licensed open-source projects used across our packages.
