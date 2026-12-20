# JaegerAI — Personal AI Agent for Mac & iPhone

**Bring your own intelligence. JaegerAI handles the rest.**

Connect your existing AI subscription and get a personal agent that can plan, research, create, and get real work done across your Mac and iPhone.

JaegerAI manages models, context, tools, memory, approvals, and usage limits for you — with local Apple Silicon processing for supported audio, camera, and lightweight perception tasks.

> **[Download JaegerAI 0.0.9 Beta for Mac (Apple Silicon)](https://github.com/JenkinsRobotics/JaegerAI/releases/tag/v0.0.9)** · [Release Notes](RELEASE-NOTES.md) · [Known Limitations](KNOWN-LIMITATIONS.md) · [Installation & Rollback Guide](docs/release-0.0.9/INSTALL_AND_ROLLBACK.md)

---

## Install on Mac (No Terminal Required)

1. Download **`JaegerAI-0.0.9-macOS-AppleSilicon.zip`** from the [Releases](https://github.com/JenkinsRobotics/JaegerAI/releases) page and unzip it.
2. Double-click **`Install Jaeger AI.command`**.
   - Checks macOS version, Apple Silicon architecture, memory, and disk space.
   - Automatically backs up any existing `0.0.8` configuration before upgrading.
   - Installs JaegerAI, the native **`JaegerAI.app`** (in `~/Applications`), and starts the local Gateway.
3. Open **Jaeger AI**, connect one supported AI subscription in **Settings → Intelligence**, and try one of the 6 built-in guided workflows.

### System Requirements & Transparent Costs

- **Mac:** Apple Silicon (M1/M2/M3/M4), macOS 14+, 16 GB+ unified memory recommended (32 GB+ for optional local heavy models).
- **AI Intelligence:** Bring your own supported subscription (**ChatGPT**, **Grok**, **Gemini**, or **Claude**). One verified subscription is sufficient.
- **Optional Metered API Keys:** Disabled by default. JaegerAI will **never** auto-convert subscription traffic into paid metered API charges unless you explicitly enable metered spending and set daily foreground/autonomous budgets.
- **Local Models (Free):** Hardware-qualified local models run via **oMLX** on Apple Silicon for audio, perception, transcription, and lightweight processing.

---

## Supported Intelligence & Feature Matrix

| Capability | Default Execution | Notes |
|---|---|---|
| General conversation, planning & decisions | Connected cloud subscription | Provider-neutral automatic selection + manual overrides |
| Coding & multi-file repository work | Best qualified connected coding model | Isolated Git worktree pool + diff/checkpoint review |
| Research & document creation | Connected cloud subscription | Sourced research + workspace artifact generation |
| Usage & allowance protection | Shared atomic SQLite ledger | Suspends exhausted accounts; fails over across subscriptions only |
| Speech transcription, lightweight audio/video | Local Apple Silicon (`oMLX`) | Raw microphone/camera feeds stay local by default |
| Watch Along, continuous perception, speaker ID, duplex voice | Local (`oMLX`) — **Experimental** | Disabled by default; independent camera/mic toggles |
| iPhone access (Home Wi-Fi & away from home) | Official [Hermes Agent iPhone app](https://apps.apple.com/us/app/hermes-agent-by-nous-research/id6807440627) | Built-in Hermes protocol bridge + guided [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) |

---

## Connect Your iPhone

JaegerAI includes a built-in compatibility bridge for the official **Hermes Agent** iPhone app so you can continue the exact same Mac conversations on the go — with zero public port forwarding:

- **At home (Wi-Fi):** Connect directly to your Mac's local address on port `33418`.
- **Away from home (Cellular / Anywhere):** Install [Tailscale](https://tailscale.com/) on your Mac and iPhone, run `tailscale serve --bg http://127.0.0.1:33418`, and enter your private `https://<your-mac>.ts.net` URL in the Hermes Agent iPhone app.

---

## Privacy & Safety Controls

- **Single-Owner Gateway:** One local Gateway owns all conversations, memory, schedules, approvals, and tool execution.
- **Scoped Approvals:** Approve once, for the session, always, or deny with a reason.
- **Local-First Media:** Camera and microphone processing are off by default, independently toggleable, and bounded in memory. Recognized voices or faces never authorize sensitive actions.
- **Automatic SQLite Backups:** Online snapshots, integrity verification, and confirmed restore from Settings.

---

## Upgrading & Rollback

Upgrading from `0.0.8` preserves your identity, conversations, model routing, skills, and project settings, and saves a timestamped pre-upgrade backup in `~/.jaeger-backups/`. See [Installation & Rollback Guide](docs/release-0.0.9/INSTALL_AND_ROLLBACK.md) for full restore and uninstall steps.

---

## Developer Documentation

Want to run from source, inspect the modular `packages/jaeger-*` architecture, or contribute?

```bash
git clone https://github.com/JenkinsRobotics/JaegerAI.git
cd JaegerAI
bash ./install.sh --profile full
./jaeger start
./jaeger doctor
```

### Verification Commands

```bash
python3 -B scripts/audit-guard.py
./jaeger verify
./jaeger verify frontend
bash scripts/verify.sh voice
bash scripts/verify.sh full
```

See [DESIGN.md](DESIGN.md), [CONTRIBUTING.md](CONTRIBUTING.md), [RELEASE-PLAN-0.0.9.md](RELEASE-PLAN-0.0.9.md), and [docs/architecture/MAIN_READINESS.md](docs/architecture/MAIN_READINESS.md).

---

## License & Third-Party Notices

JaegerAI is licensed under [LICENSE](LICENSE). See [NOTICE](NOTICE) and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for full third-party attribution (including MIT-licensed interface components adapted from Nous Research's Hermes Agent and Paperclip-inspired adapter patterns).
