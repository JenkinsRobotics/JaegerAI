# JaegerAI 0.0.9 Public Beta — Release Notes

**Bring your own intelligence. JaegerAI handles the rest.**

## Highlights

- **Unified Master + Dev Architecture:** Reconciles all `master` reliability systems (online SQLite backups & restore, scoped approvals, resumable subagents with output contracts, unified Git worktree pool, delivery ledger, runtime lock, supervised Chromium browser) with all `dev` capabilities (Hermes-style 4-pane Nexus UI, native macOS app, oMLX local runtime, Paperclip adapter layer, mobile bridge).
- **Intelligence Management (`/v1/intelligence/*` & `/v1/models/routing/check`):**
  - Provider-neutral subscription registry (ChatGPT, Grok, Gemini, Claude) clearly separated from optional metered API keys and hardware-qualified local oMLX models.
  - Shared atomic SQLite usage & reservation ledger preventing exhausted-allowance retry loops and blocking silent conversion from subscription usage to metered API spend.
  - Workload-aware routing explainability and right-sized context budgeting across greetings, camera events, conversations, research, and coding.
- **4-Pane Nexus Desktop Experience & Native Mac App:**
  - Stock 7-tab Hermes-style navigation (`Chats`, `Agents`, `Connections`, `Jaeger Market`, `Library`, `Routines`, `Inbox`) with Jaeger modules available as toggleable add-ons in Jaeger Market.
  - Bottom status bar (`workspace`, `approvals`, `version`, collapse toggle), unified inline composer, `Group chats` rail, and docked right-hand `Overview` inspector with live routine toggles.
  - Rebuilt `JaegerAI.app` with vector multi-resolution `AppIcon.icns`, Foreground Dock identity, native macOS menu bar (`Jaeger AI / File / Edit / View / Window`), and full traffic-light resizing, dragging, and Sequoia window snapping/tiling.
- **Hermes iPhone App Compatibility Bridge:**
  - Built-in HTTP, SSE, and WebSocket (`/api/ws`) bridge plus standalone scrypt fallback so the official Hermes Agent iPhone app connects over home Wi-Fi or private Tailscale Serve (`https://<mac>.ts.net`).
  - Device-specific token expiration, revocation, and guided Wi-Fi / Tailscale setup.
- **Local Perception Privacy & Guided Mac Installer:**
  - Independent camera/microphone switches (off by default), local-only raw media default, bounded rolling buffers, hard biometric-auth prohibition, and `max_heavy_resident: 1` enforcement on 32 GB Macs.
  - Upgraded double-click `Install Jaeger AI.command` with hardware pre-flight, automatic pre-upgrade backup, and 6 built-in guided onboarding lessons.

## Release Artifacts

- `JaegerAI-0.0.9-macOS-AppleSilicon.zip` — Guided Mac installer + native `JaegerAI.app`
- `jaeger-core-0.0.9.zip` — Cross-platform portable Core wheel bundle
- `SHA256SUMS` — Cryptographic checksums for every artifact
- `KNOWN-LIMITATIONS.md` — Transparent beta scope and experimental labels
