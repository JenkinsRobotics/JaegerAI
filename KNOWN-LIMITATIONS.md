# Known Limitations (`0.0.9`)

This file records verified boundaries, experimental opt-in features, and remaining items planned for `0.1.0`.

- **Distribution & Code Signing (open for `0.1.0` — requires Apple Developer signing & notarization credentials):**
  The macOS app (`~/Applications/JaegerAI.app`) currently builds with an ad hoc signature and serves the same cached Nexus WebUI build as the local Gateway (`~/.cache/jaeger/web/current`). Public downloadable DMG/ZIP distribution, Gatekeeper clearance without manual override, and clean-Mac Finder installation trials require an Apple Developer ID Application certificate and notarization credentials. Current builds target Apple Silicon (`arm64`).

- **Headless Cold-Boot Recovery (distinguished from service restart):**
  Gateway service restarts and authenticated browser reconnections over private Tailscale HTTPS work without an attached monitor, keyboard, or mouse once macOS is booted and unlocked. Full unattended cold-boot recovery across FileVault pre-boot unlock and macOS user-session login has **not** been claimed; if FileVault is enabled, macOS requires OS unlock before user LaunchAgents start.

- **Subscriptions & Optional Providers (partially verified; multi-day customer trial open):**
  Direct ChatGPT/Codex OAuth (`codex:*`), Grok (`grok:*` / `xai-oauth:*`), Antigravity (`agy-gemini:*` / `agy-claude:*` / `agy-acp:*`), and dynamic local `oMLX`/MLX discovery work with zero silent fallback to paid API keys. Optional adapters (including Nous Portal `nous:*` and Google AI Ultra `google-ai-ultra:*`) are source-implemented and remain unwired when credentials or client IDs are absent. Multi-day customer quota/billing trials across all providers remain open for `0.1.0`.

- **Physical iPhone Client Verification (API & loopback verified; physical App Store trial open):**
  The Hermes compatibility adapter (`jaeger_gateway.compat.hermes`) has 663/803 API doors behavior- or recovery-verified (with 126 policy/auth-gated doors verified fail-closed and 14 Hermes-cloud-only doors absent), plus hardened GroupChat, RoomLink v2, `bot_relay.*`, and S256 PKCE test coverage. End-to-end daily-driver verification on a physical unmodified App Store Hermes iOS client across Wi-Fi ↔ cellular switches and unifying the native Jaeger iOS shell remain open for `0.1.0`.

- **Local Media, Perception, Avatar & Hardware (experimental & default OFF for camera/hardware):**
  Local MLX/oMLX inference resolves dynamically from whatever `oMLX` is serving (no hardcoded default model). The Avatar Home slate is the default Home experience and requires no camera (works with camera, live-vision, and people-recognition modules OFF). Live webcam capture, people identification, video processing, and Droid hardware controls remain experimental and default OFF via `ModuleManager` (`~/.jaeger/modules.json`). Full-duplex streaming audio activates only when both `voice_duplex` is enabled in `~/.jaeger/modules.json` (a persisted setting such as the privacy preset always wins) and a passing acoustic hardware certification receipt exists at `~/.jaeger/voice_duplex_hardware_cert.json`; otherwise Jaeger runs in half-duplex mode. Missing hardware never prevents Chat or Workbench startup.

- **Worldview Extension (fixture-backed vertical slice):**
  Worldview renders behind the approved Three.js `GlobeRenderer` interface using deterministic offline fixtures with explicit provenance, timestamps, and staleness disclosure. Live external geospatial feeds and CesiumJS integration are intentionally deferred beyond `0.0.9`.

- **Planned Nexus Menu & Workspace Items (`0.1.0`):**
  Non-backed actions in the Agent Context Menu (`New project`, `Export agent…`, `Move to section`, `Open Screen`, `Auto-open Screen`) are explicitly disabled with tooltips until their backing Gateway APIs land in `0.1.0`.

- **Extended Endurance & Workday Soak (`0.1.0`):**
  Bounded autonomous ownership, controlled mid-run interruption recovery, fail-closed negative canaries, automatic multi-turn compaction, and 20-execution counterbalanced benchmarks have passed. A full 27-task live customer battery and multi-day unattended workday soak remain open for `0.1.0`.
