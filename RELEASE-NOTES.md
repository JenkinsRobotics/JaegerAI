# Jaeger AI 0.0.9 Release Notes

**Release type:** Production-quality preview of `0.1.0` (source-installed macOS Apple Silicon host + portable Python Core).

---

## Highlights Verified in 0.0.9

### Core Gateway, Security & Provenance
- **Build-provenance receipts (`GET /v1/system/provenance` & `~/.jaeger/build-provenance.json`):** Cryptographically links live Gateway PID, exact 40-character Git commit SHA, clean/dirty working-tree state, cached WebUI artifact hash, lockfile hashes, and installed macOS app binary hash.
- **Unified Portal Sign-In & Safe Fresh Defaults:** Browser `/web/login` authenticates cleanly via scrypt portal credentials (with fail-closed 401 on unauthenticated API routes), while fresh installs default to safe approval policies and workspace sandboxing.
- **Clean Cached-UI Deployments:** `./jaeger update` builds Nexus into immutable `~/.cache/jaeger/web/<artifact-id>` snapshots, removes any in-repo `frontend/nexus/dist` before restarting the LaunchAgent, and verifies `/health` automatically.
- **32 GB Apple Silicon Discipline & Non-AI Operation:** `ResourceGovernor` enforces heavy-model residency limits; core Gateway health, state, routines, local tools, and E-Stop safety operate cleanly even with all cloud LLM providers offline.

### Nexus WebUI & Recursive Workbench
- **Layered Design System (`DESIGN.md`):** Strict CSS cascade (`vendor → tokens → base → legacy → shell → workbench → components`) with Deep-Navy Obsidian Dark and Frosted Alabaster Light themes, WCAG AA contrast, solid `68ch` reading/code surfaces, restrained Liquid Glass floating overlays, and `prefers-reduced-motion` / `prefers-reduced-transparency` fallbacks.
- **Recursive Split Workbench & Custom Layouts:** Supports Simple and Advanced modes, 5 built-in templates (`Default`, `Basic`, `Focus`, `Terminal deck`, `Quad`), custom layout save/rename/delete, keyboard-accessible tab close and splitter `Home`/`End` (`15%`/`85%`) controls, and `200px` expanded / `64px` collapsed desktop sidebar.
- **Honest Conversation Rail & Responsive Drawers:** Genuine live running-session indicators (no fake spinners on idle sessions), mobile chat-list drawer verified visible at `390px`, portaled Agent Context Menu with working Pin/Reorder/Hide+Restore actions and honestly disabled planned items.
- **Workspace Intelligence & Worldview Extension:** Structured session workspace context/command protocol (`PUT /v1/sessions/{id}/workspace-context`, `POST /v1/sessions/{id}/workspace-command`) and modular Three.js Worldview extension pane with offline sourced fixtures and explicit provenance disclosure.

### Agent Intelligence & Autonomous Engineering
- **Prompt-Cache Stability & Token Efficiency:** Stabilized prompt prefixes and warm session reuse cut total input tokens by 36.8% and uncached tokens per successful pass by 46.3% across counterbalanced `AB/BA` pressure trials (`gpt-6-sol` / `medium`).
- **Context Compaction & Engineering Quality Loop:** Live-verified multi-turn automatic context compaction retention, persistent LSP diagnostics with owner isolation, atomic fail-closed edits, and automated code-quality self-review.
- **Unattended Autonomous Ownership:** Live-verified isolated worktree execution with controlled mid-run interruption (`status: interrupted`), zero-hint autonomous recovery, failing-first regression tests, and fail-closed negative canary enforcement.

### Hermes Compatibility, GroupChat & RoomLink v2 Hardening
- **Isolated Compatibility Boundary (`jaeger_gateway.compat.hermes`):** Preserves 663/803 behavior/recovery-verified API doors while keeping Jaeger Core decoupled.
- **Security & Protocol Hardening:** Fixed RoomLink auth passthrough route scoping, cross-room run isolation (`403`), payload-fingerprinted idempotency conflict detection (`409 idempotency_key_conflict`), renewal horizon capping, `groups.peer.revoke` token revocation by `invite_id`, SSRF URL validation on `groups.peer.register`, fail-closed `droid/estop.lock` + `ResourceGovernor` enforcement, non-internal `sess_relay_*` sessions in `bot_relay.deliver`, WS allowlist routing for `bot_relay.settle`/`cancel`, and fail-closed hop-count loop guards on peer links.

---

## Upgrade & Rollback

### Upgrade an existing source installation
```bash
git pull origin master
./jaeger update        # Rebuilds Nexus into ~/.cache/jaeger/web, restarts Gateway, verifies /health
./jaeger doctor
```

### Rollback to a prior known-good revision
1. Back up active SQLite databases before changing revisions (all runtime data lives outside the repo in `~/.jaeger/`).
2. Switch to the prior known-good commit (`git checkout <previous-sha>` or `git revert <commit>`).
3. Run `./jaeger update` (previous cached WebUI generations are preserved under `~/.cache/jaeger/web/`).
4. Verify with `./jaeger doctor && ./jaeger status`.

---

## Open Items & Planned for 0.1.0

See [KNOWN-LIMITATIONS.md](KNOWN-LIMITATIONS.md) for full details—key items remaining for `0.1.0` include Apple Developer ID signing & notarization for public Mac downloads, physical App Store iPhone daily-driver validation over Wi-Fi/cellular, unattended headless FileVault cold-boot proof, and full multi-day customer subscription trials.

---

## Commit Summary Since v0.0.8 (Local Git Log)

- **Base tag:** v0.0.8 -> current 0.0.9-dev (f7162e27c, 780 commits)
- **Generated locally via:** scripts/prepare_release.py (no tags pushed, no GitHub release published)
- **Community & compliance scaffolding:** LICENSE (Apache-2.0 across all 39 Python packages and workspace npm packages), NOTICE, THIRD_PARTY_NOTICES.md, CONTRIBUTING.md, SECURITY.md, CODE_OF_CONDUCT.md (Contributor Covenant 2.1), and offline CI license/hygiene/coverage/flake gates.
