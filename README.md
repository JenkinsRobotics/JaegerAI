# Jaeger AI

**Your AI workspace, running on your infrastructure.**

Jaeger AI is a local-first AI platform and engineering workspace that runs on your own machine—combining personal AI assistance, multi-provider model orchestration, persistent memory and procedural skills, autonomous task execution, local device integration, and a unified browser-accessible workbench (**Nexus**).

**Jaeger AI** is the platform. **Jaeger** is the default primary AI agent.

> **Release status (`0.0.9`):** Production-quality preview of `0.1.0`, built for daily use on Apple Silicon macOS hosts (including headless Mac Studio → MacBook browser workflows) and portable Python Core environments. See [Capability Classification](#capability-classification) and [KNOWN-LIMITATIONS.md](KNOWN-LIMITATIONS.md) for the exact boundary between verified runtime behavior, CI-verified features, experimental add-ons, and `0.1.0` work.

---

## Why Jaeger AI Exists

Most AI tools force a trade-off between cloud lock-in, fragile chat wrappers, and heavy server stacks:

- **Your Gateway is the source of truth.** Sessions, approvals, permissions, memory, task queues, and tool execution live in an embedded SQLite WAL + in-process `asyncio` Gateway on your hardware—zero Redis, Postgres, RabbitMQ, or Docker daemons required.
- **Bring your own intelligence.** Route across local Apple Silicon MLX/oMLX models and your existing cloud subscriptions (ChatGPT/Codex OAuth, xAI/Grok, Google Antigravity, Claude, and optional adapters) with live quota visibility and zero silent fallback to paid API keys.
- **Built for real engineering, not just chat.** Recursive split-pane Workbench (`Chat`, `Files`, `Review`, `Terminal`, `Browser`, `Overview`), persistent LSP diagnostics, atomic fail-closed edits, structured context compaction, and durable background task ownership.
- **Fail-closed safety by default.** Fresh installs default to safe approval policies and sandboxing; external side effects and hardware actuation obey explicit approval boundaries and a hardware/software Emergency Stop (`E-Stop`) latch.
- **Interoperable, not siloed.** Ships with an isolated Hermes compatibility adapter (`jaeger_gateway.compat.hermes`) supporting Group Chats, RoomLink v2, peer links, and mobile clients without turning Jaeger into a Hermes fork.

---

## Quick Start (Install from Source)

### 1. Install on your host (macOS Apple Silicon or Linux/Windows Core)

```bash
git clone https://github.com/JenkinsRobotics/JaegerAI.git
cd JaegerAI
bash ./install.sh --profile full
```

All Python environments live outside the repository at `~/.jaeger/venv`, and Nexus UI production builds live under `~/.cache/jaeger/web`.

### 2. Configure sign-in and start the Gateway

```bash
./jaeger web-password    # Set your local portal login (or reuse an existing configured portal login)
./jaeger start           # Start the Gateway on 127.0.0.1:33418 and serve Nexus WebUI
./jaeger doctor          # Verify packages, WebUI artifact, and live Gateway health
./jaeger open            # Open Nexus in your browser (or launch ~/Applications/JaegerAI.app on macOS)
```

### 3. Connect from a MacBook or second device (Private Network Only)

**Never expose port `33418` directly to the public internet.** Use private Tailscale Serve (tailnet-only HTTPS) on the host:

```bash
tailscale serve --https=8445 http://127.0.0.1:33418
```

Then open `https://<your-host>.<your-tailnet>.ts.net:8445` in Safari or Chrome on your MacBook, sign in with your portal credentials, and use the full Nexus WebUI without remote desktop.

### 4. Configure a model and complete your first task

1. Open **Settings → Models** (or the model selector inside Chat) and pick a connected subscription (`codex:*`, `grok:*`, `agy-*`) or a running local `oMLX` model.
2. Open a new chat, attach or point Jaeger at an isolated project workspace, and ask Jaeger to inspect a file, make a small change, and run tests.
3. Watch live tool execution, review diffs in the Workbench, and reload the browser—your session and history persist in SQLite WAL on the Gateway.

See [docs/getting-started.md](docs/getting-started.md) for full installation, headless Mac Studio setup/recovery, model provider configuration, security architecture, and troubleshooting.

---

## Capability Classification (`0.0.9`)

We separate claims strictly by evidence level:

| Capability | Status | Evidence & Scope |
|---|---|---|
| **Local Gateway, SQLite WAL state & Portal Auth** | **Installed-runtime verified** *(Apple Silicon macOS)* · **CI verified** *(Linux / Windows / macOS)* | Authenticated `/health`, `/v1/system/provenance`, `/web/login`, fail-closed unauthenticated 401, restart persistence. |
| **Nexus WebUI & Recursive Workbench** | **Installed-runtime verified** *(Chromium + WebKit/Safari)* · **CI verified** | Dark/Light themes, 200px/64px sidebar, ConversationRail, LayoutsDrawer (5 built-in + custom save/rename/delete), split-pane keyboard/drag controls, responsive `390–1440px`. |
| **Multi-Provider Routing & Prompt Caching** | **Installed-runtime verified** *(Codex OAuth, Grok, Antigravity, oMLX)* · **CI verified** | Warm model catalog switching, live quota display where exposed, normalized token/cache accounting, no hardcoded default local model. |
| **Engineering Loop, Compaction & Autonomous Ownership** | **Installed-runtime verified** *(isolated worktrees & benchmarks)* · **CI verified** | Structured compaction retention, controlled mid-run interruption & autonomous recovery, fail-closed negative canary enforcement, LSP diagnostics & atomic edit guards. |
| **Hermes Compatibility, GroupChat & RoomLink v2** | **CI & loopback-verified** · **Physical iPhone daily-driver trial open** | Isolated `compat/hermes` adapter, 663/803 API doors behavior/recovery-verified, hardened RoomLink E-Stop/cross-room/idempotency/SSRF guards, `bot_relay.*`, peer hop-loop guards. |
| **Worldview 3D Extension** | **Fixture & browser-verified** | Modular Three.js renderer behind swappable `GlobeRenderer`, offline sourced fixtures with honest provenance/staleness disclosure, Gateway-owned event/command round-trip. |
| **Optional Providers (Nous Portal, Google AI Ultra) & Messaging Channels** | **Source implemented & unit-tested** | Modular opt-in adapters that remain unwired when credentials are absent. |
| **Local Media, Live Camera/Voice, Avatar & Droid Hardware** | **Experimental (default OFF)** | Opt-in via `ModuleManager` (`~/.jaeger/modules.json`); E-Stop latched fail-closed; never blocks Chat startup when hardware is absent. |
| **Signed/Notarized Mac Installer, Headless Cold-Boot Proof & Native iOS Shell** | **Planned for `0.1.0`** | Current Mac app uses an ad hoc signature; full Gatekeeper notarization, unattended FileVault cold-boot verification, and unified native iOS app remain for `0.1.0`. |

---

## Privacy, Permissions & Safety

- **Local authority:** The Gateway owns sessions, tool approvals, workspace sandboxes, and secrets.
- **Safe fresh defaults:** Fresh installs ship with safe approval defaults and macOS Seatbelt / workspace sandboxing enabled (never `yolo` / `unconfined` by default).
- **Cloud transparency:** Cloud models receive only the text, context, and tool results in active sessions routed to them. Local `oMLX` inference keeps prompts on-device.
- **E-Stop & hardware gating:** Camera, microphone, and hardware actuation default OFF; an engaged E-Stop (`~/.jaeger/droid/estop.lock` or `ResourceGovernor`) blocks external RoomLink turns and actuation fail-closed.
- **32 GB Apple Silicon discipline:** `ResourceGovernor` prioritizes `OWNER_WORK > AWARENESS_SAFETY > IDLE_LIFE` and limits heavy local model residency.

---

## Documentation Map

- **[Quick Start, Headless Studio & Troubleshooting](docs/getting-started.md)** — Setup, private MacBook access, provider config, security, and recovery.
- **[Release Notes (`0.0.9`)](RELEASE-NOTES.md)** — What is new in `0.0.9`, verified highlights, and upgrade/rollback steps.
- **[Known Limitations](KNOWN-LIMITATIONS.md)** — Transparent list of open items, experimental boundaries, and `0.1.0` roadmap items.
- **[Design Contract](DESIGN.md)** — Nexus two-layer visual architecture, Liquid Glass tokens, CSS cascade layers, and motion/accessibility rules.
- **[Architecture & Package Layering](AGENTS.md)** — Modular `packages/jaeger-*` boundaries and Golden Rules.
- **[Roadmap (`0.0.9 → 0.1.0`)](docs/ROADMAP.md)** · **[API Compatibility Registry](docs/api/README.md)** · **[Install & Rollback Guide](docs/release-0.0.9/INSTALL_AND_ROLLBACK.md)** · **[Mac Signing](docs/macos-signing.md)**

---

## Developer Verification

```bash
./jaeger verify                 # Backend, evals, architecture fitness, layering, lint, contracts
./jaeger verify frontend        # Nexus tests, TypeScript check, boundary check, production build
./jaeger status                 # Live Gateway health, memory, active model, subsystems
./jaeger doctor                 # Full environment & runtime diagnostic
```

---

## License & Third-Party Notices

Jaeger AI is licensed under [LICENSE](LICENSE). See [NOTICE](NOTICE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for full attribution (including MIT-licensed interface patterns adapted from Nous Research's Hermes Agent, Apache-2.0 AetherStudio components credited to Jonathan Jenkins and Jenkins Robotics, and Worldview provenance).
