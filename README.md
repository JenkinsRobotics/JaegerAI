<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/jaeger-hero-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/brand/jaeger-hero-light.svg">
    <img alt="Jaeger AI — Meet your personal AI. Built by Jenkins Robotics." src="docs/brand/jaeger-hero-dark.svg" width="100%">
  </picture>
</p>

<p align="center">
  <a href="https://github.com/JenkinsRobotics/JaegerAI/actions/workflows/ci.yml"><img alt="JaegerAI CI" src="https://img.shields.io/github/actions/workflow/status/JenkinsRobotics/JaegerAI/ci.yml?branch=0.0.9-dev&style=flat-square&label=CI&color=168BFF"></a>
  <a href="LICENSE"><img alt="License" src="https://img.shields.io/badge/license-see%20LICENSE-080F1C?style=flat-square&labelColor=17202D"></a>
  <img alt="Runtime" src="https://img.shields.io/badge/runtime-SQLite%20WAL%20%2B%20asyncio-080F1C?style=flat-square&labelColor=168BFF">
  <img alt="Platform" src="https://img.shields.io/badge/Apple%20Silicon-32%20GB%20Budget-080F1C?style=flat-square&labelColor=FF7133">
  <a href="https://github.com/JenkinsRobotics/JaegerAI/releases"><img alt="Releases" src="https://img.shields.io/badge/releases-0.0.9%20preview-42E8FF?style=flat-square&labelColor=080F1C"></a>
</p>

<p align="center">
  <strong>Jaeger AI</strong> is the platform · <strong>Jaeger</strong> is your persistent personal AI agent · Built by <strong>Jenkins Robotics</strong>.
</p>

<p align="center">
  <a href="#meet-jaeger">Meet Jaeger</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="docs/EXTENSION_GUIDE.md">Workspace Extensions</a> ·
  <a href="#developer-install">Developer Install</a> ·
  <a href="#verified-benchmarks">Benchmarks</a> ·
  <a href="docs/release-0.0.9/HANDOFF_SIGN_OFF.md">0.0.9 Handoff</a> ·
  <a href="docs/website/index.html">Web Preview</a> ·
  <a href="https://github.com/JenkinsRobotics/JaegerAI/releases">Releases</a>
</p>

---

## Meet Jaeger

Most AI tools scatter your work across disposable browser tabs, lock your memory inside one cloud vendor, or require heavy Docker/Redis/Postgres stacks just to run locally.

**Jaeger AI** flips that architecture:

- **Everyday personal assistance, on your own hardware.** Plan work, synthesize research, write and verify code in isolated worktrees, and run durable background routines from one local-first Gateway (`SQLite WAL` + in-process `asyncio`—zero external infrastructure daemons).
- **Persistent identity & memory.** One continuous **Jaeger** identity across sessions, restarts, and devices. Memory, procedural skills, and history stay anchored to your local Gateway; optional Characters customize presentation without forking history or escalating authority.
- **Model independence & continuity.** Switch seamlessly across local Apple Silicon `oMLX` models and your connected cloud subscriptions (`Codex / ChatGPT OAuth`, `xAI / Grok`, `Antigravity Gemini & Claude`, plus modular optional adapters) with transparent quota visibility and zero silent fallback to metered API keys.
- **Real task execution with fail-closed safety.** Recursive split-pane **Nexus** Workbench (`Chat`, `Files`, `Review`, `Terminal`, `Browser`, `Worldview`), persistent LSP diagnostics, atomic guarded edits, safe fresh approval defaults, macOS Seatbelt sandboxing, and a hardware/software Emergency Stop (`E-Stop`) latch.
- **Optional Jenkins Robotics embodiment.** Hardware adapters (JP01 LED matrix head, Stream Deck, local perception, avatar stage) are strictly opt-in and default OFF—models and hardware extend the platform; they never hold your workspace hostage.

---

## Architecture

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/jaeger-architecture-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="docs/brand/jaeger-architecture-light.svg">
    <img alt="Jaeger AI 9-Subsystem Modular Architecture" src="docs/brand/jaeger-architecture-dark.svg" width="100%">
  </picture>
</p>

Standalone packages under `packages/jaeger-*` obey strict architectural layering enforced in CI (`dev/tests/test_package_layering.py`): core subsystems never import `jaeger_ai`, `jaeger_agent`, or `jaeger_os`, and Hermes mobile/group interoperability lives isolated under `jaeger_gateway.compat.hermes`.

---

## Developer Install (`0.0.9` Preview)

> **Honest status:** `0.0.9` is a developer preview installed from source on Apple Silicon macOS and portable Python Core hosts. A signed, notarized macOS installer is planned for `0.1.0`—watch [GitHub Releases](https://github.com/JenkinsRobotics/JaegerAI/releases) for official release notifications.

### 1. Install from source (zero in-repo runtime junk)

```bash
git clone https://github.com/JenkinsRobotics/JaegerAI.git
cd JaegerAI
bash ./install.sh --profile full
```

Python virtual environments live outside the repo at `~/.jaeger/venv`, and Nexus WebUI builds live under `~/.cache/jaeger/web`.

### 2. Configure portal login and start the local Gateway

```bash
./jaeger web-password    # Configure your local portal credentials
./jaeger start           # Start the Gateway on 127.0.0.1:33418 and serve Nexus WebUI
./jaeger doctor          # Verify packages, WebUI artifact, and live Gateway health
./jaeger open            # Open Nexus in your browser (or launch ~/Applications/JaegerAI.app)
```

### 3. Private remote access (Tailnet only — never expose port `33418` publicly)

```bash
tailscale serve --https=8445 http://127.0.0.1:33418
```

Open `https://<your-host>.<your-tailnet>.ts.net:8445` on your MacBook or second device and sign in with your portal credentials. Full setup, recovery, and security guidance lives in [docs/getting-started.md](docs/getting-started.md).

---

## Verified Benchmarks

Every number below is tied to a recorded, reproducible evaluation run (unmodified failures preserved alongside wins):

### Creative Engineering Benchmark (`packages/jaeger-evals` · `codex:gpt-6.3-astra`, Included Subscription, `$0.00` Metered)

Evaluated across 11 objective/browser axes (`1440px`/`1024px`/`390px` zero overflow, live Playwright FPS, WCAG 2.2 AA basics, `Full | Reduced | Off` Visual Effects toggle, `prefers-reduced-motion`, simulated WebGL-null static fallback, license audit, privacy hygiene):

| Suite | Skill State | Revision | Automated Pass (`9/9`) | Highlights & Honest Findings |
|---|---|---|---:|---|
| **Core 12-Task Pre-Upgrade Baseline** (`baseline-v1`) | `jaeger-ui-craft v1.0.0` (uninstalled) | `99f06e343` | **9 / 12 (75.0%)** | `01–07`, `09`, `12` passed at `43.8–62.9 FPS`, `0/0px` overflow. Task `10` missed `:root` CSS tokens; Tasks `08` & `11` hit `210s` timeout. |
| **Core 12-Task Post-Upgrade** (`post-upgrade-v2`) | `jaeger-ui-craft v2.0.0` | `2d988a69a` | **7 / 12 (58.3%)** | Task `10` improved (`FAIL 8/9` → **`PASS 9/9`** at `60.6 FPS`). Exposed two real gaps: single-turn prompts did not auto-inject `jaeger-ui-craft`, and 4 complex tasks hit the `210s` cap. |
| **Unseen 6-Task Holdout Suite** (`holdout-v2`) | `jaeger-ui-craft v2.0.0` | `2d988a69a` | **4 / 6 (66.7%)** | Never-seen tasks `H01` (Voice Orb), `H04` (Diff Replay), `H05` (Sensor HUD), and `H06` (Personal Assistant Grid) passed `9/9` at `60.1–61.6 FPS`, `0/0px` overflow on first attempt. |

### Built with Jaeger

All **14 passing creative benchmark artifacts** (`01–07`, `09`, `10`, `12`, `H01`, `H04`, `H05`, `H06`) are exported via `export_evidence_exchange_bundle()` into a privacy-sanitized, SHA-256-verified **`jaeger-evidence-bundle/v1`** consumed by the standalone product website repository (`JenkinsRobotics/JaegerAI-Website`) to power `</> Built with Jaeger` build-story drawers and the **Made with Jaeger** gallery—without ever depending on a live Gateway or private local files.

---

## Capability Classification (`0.0.9`)

We classify platform capabilities strictly by observed evidence (see [KNOWN-LIMITATIONS.md](KNOWN-LIMITATIONS.md) and [docs/vision-recovery/DASHBOARD.md](docs/vision-recovery/DASHBOARD.md) for active `0.1.0` readiness tracking):

| Capability | Evidence Level | Scope & Boundaries |
|---|---|---|
| **Local Gateway, SQLite WAL & Portal Auth** | **Installed-runtime & CI verified** | Authenticated `/health`, `/v1/system/provenance`, fail-closed 401, restart persistence, safe fresh approval defaults. |
| **Nexus WebUI & Recursive Workbench** | **Installed-runtime & CI verified** | Dark/Light WCAG AA, responsive `390–1440px`, ConversationRail, LayoutsDrawer, split-pane Workbench, floating Liquid Glass composer. |
| **Multi-Provider Routing & Subscription Guard** | **Installed-runtime & CI verified** | Codex/ChatGPT OAuth, Grok/xAI, Antigravity (collapsed base slugs + effort selector), local `oMLX` (no hardcoded default), zero silent metered spillover. |
| **Engineering Loop, Compaction & Autonomy** | **Isolated worktree & CI verified** | Structured compaction retention, mid-run interruption recovery, persistent LSP + atomic edit guards, coding-trust & creative eval suites. |
| **Hermes Compatibility & Mobile Bridge** | **CI & loopback verified** *(physical iPhone daily-driver trial open)* | Isolated `compat/hermes` adapter, 663/803 verified API doors, RoomLink v2 & E-Stop guards, unified approval/autonomy truth. |
| **Worldview 3D Extension** | **Fixture & browser verified** | Modular Three.js `GlobeRenderer`, offline sourced fixtures with honest provenance/staleness disclosure, Gateway command round-trip. |
| **Local Media, Live Camera/Voice, Avatar & Droid Hardware** | **Experimental (default OFF)** | Opt-in via `ModuleManager` (`~/.jaeger/modules.json`); E-Stop latched fail-closed; physical hardware bench qualification tracked separately from software readiness. |
| **Signed/Notarized Mac Installer & Native iOS App** | **Planned for `0.1.0`** | Current Mac app uses ad hoc signing; full Gatekeeper notarization and unified native iOS app remain for `0.1.0`. |

---

## Privacy, Permissions & Safety

- **Local authority:** Your Gateway owns sessions, approvals, sandboxes, and secrets.
- **Safe fresh defaults:** Fresh installs ship with safe approval defaults (`smart` / `workspace_sandbox`) and macOS Seatbelt sandboxing enabled—never `yolo` / `unconfined` by default.
- **Cloud transparency:** Cloud models receive only the active session context and tool results routed to them. Local `oMLX` inference keeps prompts on-device.
- **Fail-closed hardware & side effects:** Camera, microphone, and robotics actuation default OFF; an engaged E-Stop (`~/.jaeger/droid/estop.lock` or `ResourceGovernor`) blocks external actuation fail-closed.
- **32 GB Apple Silicon discipline:** `ResourceGovernor` prioritizes `OWNER_WORK > AWARENESS_SAFETY > IDLE_LIFE` and limits heavy local model residency to 1 slot.

---

## Documentation & Developer Verification

```bash
./jaeger verify                 # Backend, evals, architecture fitness, layering, lint, contracts
./jaeger verify frontend        # Nexus tests, TypeScript check, boundary check, production build
./jaeger status                 # Live Gateway health, memory, active model, subsystems
./jaeger doctor                 # Full environment & runtime diagnostic
```

- **[Getting Started & Private Tailscale Access](docs/getting-started.md)** · **[Known Limitations](KNOWN-LIMITATIONS.md)** · **[Release Notes (`0.0.9`)](RELEASE-NOTES.md)**
- **[Design Contract (`DESIGN.md`)](DESIGN.md)** · **[Operating Guide (`AGENTS.md`)](AGENTS.md)** · **[Vision Recovery Dashboard](docs/vision-recovery/DASHBOARD.md)**
- **[Roadmap (`0.0.9 → 0.1.0`)](docs/ROADMAP.md)** · **[API Compatibility Registry](docs/api/README.md)** · **[Install & Rollback Guide](docs/release-0.0.9/INSTALL_AND_ROLLBACK.md)**

---

## License & Third-Party Notices

Jaeger AI is licensed under [LICENSE](LICENSE). See [NOTICE](NOTICE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for full attribution (including MIT-licensed interface patterns adapted from Nous Research's Hermes Agent, Apache-2.0 AetherStudio components credited to Jonathan Jenkins and Jenkins Robotics, and Worldview provenance).
