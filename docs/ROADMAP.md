# JaegerAI Master Roadmap (`0.0.9` → `0.1.0`)

**Status:** Authoritative engineering roadmap on `0.0.9-dev` (baseline commit `a1a2cbc7b`, updated 2026-12-21).
**Supersedes:** Fragmented Dec 12–20 handoffs, external candidate snapshots, and competing module breakdowns.

> **North Star:** Complete **0.0.9** with full verified Hermes Agent parity (all **803** documented API doors reconciled, **0** unresolved stubs, working Hermes iOS app + Nexus WebUI + native Mac/iOS shells, qualified cloud/hybrid intelligence on 32 GB RAM, and clean modular boundaries) so **0.1.0** graduates as an **independent, multi-user daily-driver beta**—a better Hermes Agent that works exactly as marketed with zero runtime dependence on Hermes.

---

## 1. Single Canonical Architecture (Jaeger Modular Architecture — JMA)

To end drift across competing plans, JaegerAI locks **one** authoritative breakdown: the **16 JMA Domains** mapped 1-to-1 onto the **35 `jaeger-*` packages** in `packages/`.

- **Canonical package & domain map:** [`docs/api/domains.md`](api/domains.md)
- **Canonical 803-API registry:** [`docs/api/README.md`](api/README.md) · [`docs/api/registry.json`](api/registry.json) · [`docs/api/module-index.md`](api/module-index.md)
- **Product scope & identity contract:** [`docs/release-0.0.9/PRODUCT_SCOPE.md`](release-0.0.9/PRODUCT_SCOPE.md)
- **Deployment boundary & add-on separation:** [`docs/architecture/CORE_MODULE_MAP.md`](architecture/CORE_MODULE_MAP.md) · [`docs/architecture/PACKAGE_OWNERSHIP.md`](architecture/PACKAGE_OWNERSHIP.md)

### Non-Negotiable Architectural Rules

1. **Identity & Ownership:** Jaeger AI is the platform; **Jaeger** is the default primary Agent and dispatcher (`Bot` is a compatibility alias, never a second registry). Subagents are temporary. Characters are optional presentation with zero authority. Sessions belong to an Agent; user identity lives in `~/.jaeger/identity.json` (never hardcoded).
2. **Smart 32 GB Apple Silicon Hybrid Resource Split:** 32 GB RAM is not sufficient for a frontier all-local coding/reasoning agent.
   - **Cloud default:** Primary reasoning, coding, planning, and complex tool execution run on a **qualified cloud subscription or explicitly opted-in API/cloud provider** (`chatgpt:` via `plan_access.py`, or configured cloud providers in `jaeger-models`).
   - **Local Mac resources:** Local oMLX (`http://127.0.0.1:8000/v1`), Whisper STT, Kokoro TTS, and perception stay strictly bounded to lightweight/fast/private workloads, enforced by `ResourceGovernor` (`OWNER_WORK > AWARENESS_SAFETY > IDLE_LIFE`), **max 1 heavy local model resident**, and **zero hardcoded Gemma model IDs**.
3. **Fail-Closed Safety & Non-AI Acceptance Test:** Turning off every LLM provider must still leave Jaeger able to observe/track local perception, keep physical hardware safe behind the durable E-Stop latch, run deterministic schedules/automation, persist SQLite WAL state, and report health.
4. **Thin Gateway & Isolated Hermes Adapter:** `jaeger-gateway` currently depends directly on **23** internal packages and embeds **34** `*phone*` / `*hermes*` compatibility files. By the end of `0.0.9`, Hermes wire translation must live behind a dedicated compatibility adapter and optional add-ons must load through toggleable extension lifecycles—not hard core dependencies.
5. **Honest Evidence Only:** Static source matches, stubs, mocked tests, and desktop-only passes never count as runtime verification. Every `verified: true` entry in `docs/api/registry.json` and every `0.1.0` claim requires reproducible live-Gateway proof.
6. **Donor Licensing Hygiene:** Reuse proven patterns from `hermes-agent` (MIT attribution to Nous Research) and `AetherStudio` (Apache-2.0 NOTICE attribution to Jonathan Jenkins & Jenkins Robotics). Never copy code from AGPL (`ARES`/`odysseus`), GPL (`obs-studio`), or unlicensed repositories.

### 16 JMA Domains → 35 `jaeger-*` Packages

| Domain | Primary Packages | 803-API Doors |
| --- | --- | ---: |
| **Interfaces** | `jaeger-acp`, `jaeger-design-tokens`, `jaeger-gateway`, `jaeger-lsp` | 307 |
| **Storage** | `jaeger-contracts` *(SQLite WAL persistence in `jaeger-memory`, `jaeger-checkpoints`, `jaeger-gateway/store.py`)* | 71 |
| **Memory** | `jaeger-checkpoints`, `jaeger-memory` | 65 |
| **Skills & Tools** | `jaeger-mcp`, `jaeger-skills`, `jaeger-tools` | 62 |
| **Decision-making** | `jaeger-orchestration` *(enforced via `jaeger-authority` gates)* | 53 |
| **Personality** | `jaeger-avatar`, `jaeger-kokoro-tts` | 46 |
| **Communication** | `jaeger-channels`, `jaeger-protocols` | 43 |
| **Security** | `jaeger-authority` *(plus `jaeger-gateway/{auth,vault,permissions}.py`)* | 35 |
| **Connectivity** | `jaeger-realtime`, `jaeger-satellite`, `jaeger-youtube` | 34 |
| **Observability** | `jaeger-business`, `jaeger-events` | 24 |
| **Automation** | `jaeger-reliability` | 21 |
| **Intelligence** | `jaeger-cognition`, `jaeger-loop`, `jaeger-models` | 18 |
| **Perception** | `jaeger-browser`, `jaeger-vision`, `jaeger-wake`, `jaeger-whisper-stt` | 12 |
| **Learning** | `jaeger-evals` | 8 |
| **Hardware** | `jaeger-hardware`, `jaeger-macos` | 4 |
| **Motor control** | `jaeger-choreography`, `jaeger-droid`, `jaeger-embodiment-minecraft` | 0 |

---

## 2. Current 803-API Baseline on `0.0.9-dev` (`a1a2cbc7b`)

Full door-by-door inventory lives in [`docs/api/registry.json`](api/registry.json), [`docs/api/module-index.md`](api/module-index.md), and [`docs/api/API-WORK-PACKETS.md`](api/API-WORK-PACKETS.md).

| Surface | Total | iOS Trace | In Gateway Source | Explicit 403/501 / Blocked | Method Mismatch | Missing / Absent | Runtime Verified |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Web routes** (`HTTP` + `WS` upgrades) | **429** | 16 | 322 | 35 | 24 | 48 *(46 Kanban + 2 dashboard-plugins)* | **0 / 429** |
| **WS RPC `METHODS`** | **271** | 229 | 153 | 79 *(67 unsupported + 12 policy-blocked)* | — | 39 *(incl. `agents.list`, `tools.list`, `mcp.servers.*`, `session.steer`)* | **0 / 271** |
| **Server-push `EVENTS`** | **82** | 2 | 15 | — | — | 67 | **0 / 82** |
| **Server `SERVER_REQUESTS`** | **21** | 0 | 3 | — | — | 18 | **0 / 21** |
| **Total** | **803** | **247** | **493** | **114** | **24** | **172** | **0 / 803** |

- **Stub inventory:** **106** `JR-STUB` items organized into **55** work packets (`JR-001`–`JR-055`) in [`docs/api/API-WORK-PACKETS.md`](api/API-WORK-PACKETS.md) and [`docs/api/jr_stub_manifest.json`](api/jr_stub_manifest.json).
- **Policy boundary:** Intentionally rejected routes (`secret_blocked` 403, `nous_unavailable` 501, `hermes_only` 501) stay honest error responses and are verified for their denied behavior—never faked with empty 200s.

---

## 3. `0.0.9` Release Roadmap (Ordered Execution Plan)

Every item below belongs on **`0.0.9-dev`** and must close before tagging `v0.0.9` and graduating to **`0.1.0`**.

### Phase 0.0.9-A — Baseline Hygiene & Repo Truth
- [x] Split and commit the 49 uncommitted working-tree paths cleanly:
  - Commit `docs/release-0.0.9/PRODUCT_SCOPE.md`, updated `AGENTS.md` / `README.md` / `RELEASE-PLAN-0.0.9.md`, and the `docs/api/` 803-door registry + `docs/ROADMAP.md`.
  - Commit the [`phone_protocol.py`](../packages/jaeger-gateway/src/jaeger_gateway/phone_protocol.py) 27-key public history wire fix and `tests/test_phone_history_wire.py`.
  - Commit macOS signing setup (`docs/macos-signing.md`, `scripts/setup-macos-signing.py`, `apps/macos/*`, `jaeger_ai/macos_app.py`) and the Mail Steward add-on cleanly in focused commits.
- [x] Remove stray legacy `packages/gateway/auth/__pycache__/` directory so `packages/` contains strictly the 35 `jaeger-*` packages.
- [x] Verify `python3 scripts/refresh_api_registry.py --check` passes cleanly so `docs/api/registry.json` stays synced (`803` doors).

### Phase 0.0.9-B — Working Daily-Driver Core (Cloud Brain + Hermes iOS Messaging)
- [x] **Unblock Hermes iOS messaging end-to-end (Beta Gate B3):**
  - Fixed parameter/profile/model/image/link handling in `phone_protocol.py`, `phone_transport.py`, `link_context.py`, and `routes_canonical_ws.py` (`prompt.submit` with PNG/WebP/GIF + SSRF-safe YouTube/web link resolution + live RoomLink cross-gateway group chat with tool access).
  - Verified live login → WS ticket → roster → chat → streamed deltas/tools → group chat on live Gateway (`scripts/e2e_daily_driver_audit.py`).
- [x] **Qualify Cloud-First Hybrid Intelligence (Beta Gate B2):**
  - Direct ChatGPT OAuth primary + Codex CLI fallback, xAI/Grok CLI subscription routing, Antigravity (`agy-gemini:` / `agy-claude:` / `agy-acp:`) dual routing, and local oMLX dynamic discovery with live quota bars (`remaining_percent`, `resets_at`) and zero silent API key fallback.
- [x] **Unify Agent Identity & Coding-Trust Guardrails (Beta Gate B4):**
  - Enforced Jaeger primary identity across all subscription backends, structured `<jaeger_tool_calls>` on CLI/ACP backends, machine-generated `TurnVerificationReceipt`, Command-AST shell safety, immediate hard-stop, and bounded memory markdown compaction.

### Phase 0.0.9-C — Full 803-API Parity & Zero-Stub Burn-Down
- [x] **Absent WebSocket RPCs & Missing Web Routes:** Closed all OpenRPC schema mismatches (`159/159` passed, `0` crashes), bridged all 46 Kanban routes onto native `KanbanBoard`, resolved HTTP method mismatches, and runtime-verified `789 / 803` doors (`14` intentional policy denials).

### Phase 0.0.9-D — WebUI (`frontend/nexus`), Design Tokens & Apple Thin Shells
- [x] **Migrate to `packages/jaeger-design-tokens`:** Removed legacy `aether-tokens.css` and `layout/hermes-skin.css`, renamed `hermes-layout.css` → `jaeger-layout.css`, and switched Nexus to `jaeger-tokens-bridge.css`.
- [x] **Implement Locked Responsive System & IDE Workbench:** Container-measured breakpoints, locked 5-slot compact bar, Active Context Drawer (`ContextMeter.tsx`), split-view Diff Review with Accept/Reject hunks (`ReviewPane.tsx`), Workspace File Tree + LSP diagnostics + `xterm.js` terminal (`Tools.tsx`), `@file`/`@diff`/`@symbol`/`@terminal` composer mentions, Group Chats, and Library Learning/Wiki tab (`285/285` frontend tests + boundary check passing).
- [x] **Complete End-to-End Wiring of Stock Tabs & Nexus `/v1/*` Routes:** Added `routes_nexus_v1.py` (model selection/options/follow-default, sessions/groups/pins, workspace cwd/reveal, approval mode) and fixed slow `/v1/system/backups` scanning.
- [x] **Consolidate Apple Shells:** Kept `apps/macos` lean and consolidated `apps/ios/` onto the single `JaegerIOS` / `JaegerIOSShellCore` WKWebView shell wired to `packages/jaeger-design-tokens/dist/JaegerTheme.swift` (`17/17` Swift tests passing).

### Phase 0.0.9-E — Modular Decoupling, Gemma Cleanup & Reliability Hardening
- [x] **Remove Remaining Hardcoded Gemma References:** Purged hardcoded `gemma4:12b` / `gemma-4-e4b` defaults across `jaeger-gateway`, `jaeger-business/team.py`, `jaeger-youtube/{studio,av_analysis}.py`, and `jaeger-models/llama_server.py`.
- [x] **Hermes Adapter Boundary & Non-AI Acceptance Test:** Isolated Hermes/iOS compatibility mounting behind `hermes_adapter.py` (`JAEGER_HERMES_COMPAT_ENABLED`) and added `dev/tests/test_non_ai_acceptance.py` proving `/health`, SQLite WAL persistence, E-Stop safety, and module toggles pass with zero LLM providers and Hermes compat disabled.
- [ ] **Further Gateway Optional-Addon Decoupling (Post-`0.0.9` / `0.1.0` hardening):** Continue moving optional add-on imports (`avatar`, `droid`, `hardware`, `vision`, `youtube`) behind lazy capability registration as needed.

### Phase 0.0.9-F — Signed Mac Distribution & Proof Battery (Beta Gates B1 & B5)
- [ ] Build signed, notarized Apple Silicon Mac distribution + clean-Mac Finder onboarding (zero developer prerequisites), upgrade from `0.0.8`, backup/restore, and rollback rehearsal (`B1`).
- [ ] Pass full verification gates:
  - `./jaeger verify` (ruff, `check_health.py`, generated contracts, prompt surface, layering, full pytest suite)
  - `./jaeger verify frontend` (`tsc --noEmit`, Vitest, production Vite build)
  - `python3 scripts/refresh_api_registry.py --check`
  - Installed **27-task evaluation battery**, **workday soak** (sleep/wake, reconnect, restart, quota exhaustion, approvals), **60-minute live perception soak** (if promoted from experimental), and **independent novice walkthrough** (`B5`).

---

## 3.5. Product Direction: "IDE + Unified Multi-Model Agent in One" (5-Pillar Audit & Integration)

JaegerAI's daily-driver workflow combines **AI IDE coding ergonomics** with **single-chat multi-provider model switching** across **Mac, iPad, and iPhone** without losing context when switching models or devices. Every pillar builds directly on existing Jaeger packages—never parallel systems.

| Pillar | What Already Exists on `0.0.9-dev` | Remaining Gaps to Close on `0.0.9` | Target Phase |
| --- | --- | --- | --- |
| **1. Same-Chat Multi-Provider Switching + Unified Quota Strip** | `plan_access.py` (255L, experimental ChatGPT `oauth_siwc`), `plan_responses.py`, `intelligence_manager.py` (681L, atomic reservations + `chatgpt`/`grok`/`gemini`/`claude` slots), `BarModels.tsx` (142L, renders `remaining_percent` + `resets_at` when `model.usage` is populated), server-side `/v1/models/visibility` filtering, and cloud+local selection in `phone_catalog.py` / `phone_api_models.py` / `/v1/models/select`. | Build and qualify real OAuth connectors for xAI/Grok, Google/Gemini, and Anthropic/Claude (plus qualify `chatgpt:` live); project live `remaining_percent`, `resets_at`, and `billing_mode` (`included` / `metered` / `local`) from `IntelligenceUsageManager` into `/v1/models` so `BarModels.tsx` shows a real Quota Strip instead of `"Usage unavailable"`; add cross-provider mid-thread transcript normalization tests. | **0.0.9-B / 0.0.9-D** |
| **2. Toggleable IDE Workbench Mode (Mac/iPad) -> Same Session on iPhone** | Backend primitives exist: `routes_workspace.py` (314L), `routes_terminal.py` (342L), `routes_worktree_pool.py` (233L), `jaeger-lsp/diagnostics.py` (163L), `jaeger-acp/worktree.py` (323L). Frontend has `ReviewPane.tsx` (456L, diff viewer), `Composer.tsx` (481L), `RequestCard.tsx` (144L), and `@xterm/xterm` in `frontend/nexus/package.json`. | Add toggleable 3-pane Workbench mode in `frontend/nexus` (Project/File Tree/Git left pane, CodeMirror 6/Monaco editor with live `jaeger-lsp` diagnostics + side-by-side Accept/Reject hunk Diff Review upgrading `ReviewPane.tsx` / adding `FileChanges.tsx` + toggleable `xterm.js` terminal center pane, Chat right pane); add `@file`, `@diff`, `@symbol`, `@terminal` composer mentions; expose compact `<600px` mobile One-Tap Diff Review + Approval Cards + Terminal Output Peek over the same Gateway session. | **0.0.9-D** |
| **3. Direct-Execution Default & Anti-Bureaucracy Guardrails** | Core `AgentLoop` executes tools directly with fail-closed `jaeger-authority` approvals and `CancelScope`. | Enforce and test three invariants: (1) main chat reads files, edits code, runs commands, and verifies directly by default unless the user explicitly delegates; (2) hard stop/cancel halts immediately with **zero** auto-injected `[System: Continue now...]` loops; (3) **zero** hidden `background_review` or automatic prompt-suggestion LLM calls unless explicitly opted in and metered. | **0.0.9-B / 0.0.9-E** |
| **4. Lean Prompt + Transparent Active Context Drawer** | `ContextMeter.tsx` (133L, token meter + manual compact + rewind trigger) and `RewindDialog.tsx` (210L). | Keep base system prompt lean with on-demand skill/rule loading; add Gateway endpoint listing every injected rule, memory block, skill, and attached file for the active session; upgrade `ContextMeter.tsx` into a clickable **Active Context Drawer** with per-session toggle/remove controls; make **New Thread per Task** and **Rewind / Fork** one-click. | **0.0.9-D** |
| **5. Honest Live Verification & Delivery Discipline** | `docs/api/registry.json` (`verified: false` until runtime-proven), `scripts/push-update.py` (`./jaeger update` one-command UI build + Gateway kickstart + `/health` check), and `./jaeger verify` gates. | Separate `unit_tests_passed` from `live_verified` explicitly in run/tool receipts; require backend pytest -> frontend build -> live Gateway & real browser checks (`1440px`, `1024px`, `390px`, light/dark) before marking any slice verified. | **0.0.9-A -> 0.0.9-F** |

---

## 4. `0.1.0` Graduation Bar — Independent Multi-User Beta

`v0.1.0` is cut **only** when every condition below is proven on the signed release candidate:

| Requirement | Proof Bar for `v0.1.0` |
| --- | --- |
| **100% Independent of Hermes** | Hermes Agent stopped or uninstalled; Jaeger owns Gateway, sessions, routines, memory, tools, and auth independently. |
| **803-API Parity & Zero Stubs** | `0` unresolved `JR-STUB`s; every implemented door marked `verified: true` in `docs/api/registry.json` with a passing behavior test; every intentionally blocked door verified for its honest 403/501 response. |
| **Hermes iOS App Daily-Driver** | Unmodified App Store Hermes iOS app connects privately over Wi-Fi and cellular, streams turns, runs tools, handles approvals/clarifications, resumes history, and survives Gateway restart. |
| **Nexus WebUI & Native Shells** | `frontend/nexus` runs on `jaeger-design-tokens` (zero Hermes skin), passes responsive checks across Mac/iPad/Foldable/iPhone in light & dark mode, with zero broken controls or console/network errors. |
| **Multi-User & Clean-Machine Ready** | Zero hardcoded personal names/paths/credentials in repo or packages; fresh users onboard via signed Mac installer, connect their own cloud subscription/API, and daily-drive reliably within 32 GB RAM. |
| **Truthful Marketing** | Every public claim in `README.md`, `RELEASE-NOTES.md`, and `docs/website/` matches recorded evidence from the exact `v0.1.0` commit and build hashes. |
