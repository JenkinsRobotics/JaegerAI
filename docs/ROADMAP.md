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
- [ ] Split and commit the 49 uncommitted working-tree paths cleanly:
  - Commit `docs/release-0.0.9/PRODUCT_SCOPE.md`, updated `AGENTS.md` / `README.md` / `RELEASE-PLAN-0.0.9.md`, and the `docs/api/` 803-door registry + `docs/ROADMAP.md`.
  - Commit the [`phone_protocol.py`](../packages/jaeger-gateway/src/jaeger_gateway/phone_protocol.py) 27-key public history wire fix and `tests/test_phone_history_wire.py`.
  - Commit macOS signing setup (`docs/macos-signing.md`, `scripts/setup-macos-signing.py`, `apps/macos/*`, `jaeger_ai/macos_app.py`) and the Mail Steward add-on cleanly in focused commits.
- [ ] Remove stray legacy `packages/gateway/auth/__pycache__/` directory so `packages/` contains strictly the 35 `jaeger-*` packages.
- [ ] Add `python3 scripts/refresh_api_registry.py --check` to verification so `docs/api/registry.json` never drifts again.

### Phase 0.0.9-B — Working Daily-Driver Core (Cloud Brain + Hermes iOS Messaging)
- [ ] **Unblock Hermes iOS messaging end-to-end (Beta Gate B3):**
  - Capture live Gateway / phone listener traffic when sending a message from the unmodified Hermes iOS app.
  - Fix any parameter/profile/model mismatch in `phone_protocol.py`, `phone_transport.py`, and `routes_canonical_ws.py` blocking `session.create`, `session.resume`, or `prompt.submit`.
  - Prove full loop on both home Wi-Fi and cellular over private HTTPS: login → WS ticket → roster → open chat → send message → real streamed `message.delta`/`tool.start`/`tool.complete`/`message.complete` → interrupt/stop → close/reopen → revoke pairing.
- [ ] **Qualify Cloud-First Hybrid Intelligence (Beta Gate B2):**
  - Qualify the existing OpenAI Sign-In With ChatGPT (`chatgpt:` / `oauth_siwc`) subscription connector in `plan_access.py` + `plan_responses.py` + `intelligence_manager.py` end-to-end on a live account (sign-in, refresh, revoke, real tool loop, usage/limits, cooldown, zero silent API fallback).
  - Verify metered/cloud API paths (`anthropic`, `openai`, `gemini`, `ollama_cloud`) with explicit opt-in and served-model checks (`./jaeger model routing check --live`).
  - Add OAuth subscription adapters for remaining target providers (`grok` / xAI, `gemini` / Google, `claude` / Anthropic) behind the same `IntelligenceUsageManager` reservation and qualification contract (never adding Nous cloud lock-in).
- [ ] **Unify Agent Identity & Prove Saved Work (Beta Gate B4):**
  - Trace one stable Agent ID from creation across Nexus, phone, workers, tasks, approvals, and restart (per `PRODUCT_SCOPE.md` First Integration Slice).
  - Pass the `day-plan.md` acceptance scenario end-to-end (plan → edit → deny write → approve once → verify file & single receipt → restart Gateway → reopen same session on Mac & phone).

### Phase 0.0.9-C — Full 803-API Parity & Zero-Stub Burn-Down
Work through [`docs/api/API-WORK-PACKETS.md`](api/API-WORK-PACKETS.md) packet-by-packet with failing-first behavior tests (allowed path, denied path, persistence across restart, stream cancellation/reconnect):
- [ ] **Absent WebSocket RPCs (39 methods):** Implement `agents.list` (`JR-001`), `projects.*` (`JR-002`–`JR-003`), `tools.list` / `toolsets.list` (`JR-004`–`JR-005`), `mcp.servers.*` (add/remove/status/test/OAuth), `session.steer`, `learning.*`, `plugins.list`, `process.stop`, and remaining RPC packets.
- [ ] **Missing Web Routes (48 routes) & Method Mismatches (24 routes):**
  - Bridge the **46** missing `/api/plugins/kanban/*` routes (`JR-018`–`JR-055`) onto Jaeger's native `KanbanBoard` (`jaeger-orchestration`) with strict owner-scope enforcement (paired phone chat scope remains honestly denied/empty per policy).
  - Implement `/dashboard-plugins/*` (`JR-006`) and reconcile all **24** HTTP method mismatches (`PUT /api/config`, `PUT /api/memory/provider`, `HEAD /api/files/stream`, `HEAD /api/fs/download`, `POST /api/webhooks/enable`, dashboard/gateway-connection verbs, etc.).
- [ ] **Events (82) & Server Requests (21):**
  - Implement live event emission and replay for the **67** absent event types needed by the iOS app and WebUI (session lifecycle, tool/subagent progress, routine/inbox notifications, board updates, approval state).
  - Implement the **18** absent server-request flows (starting with canonical `approval`, `clarify`, and MCP elicitation) with execution-generation fencing and reconnect replay.
- [ ] **Zero Stubs & Runtime Verification:** Replace all **106** `JR-STUB` placeholders with real Gateway implementations, run live behavior tests against Jaeger Gateway, and update `docs/api/registry.json` (`verified: true`) as each packet passes independent verification.

### Phase 0.0.9-D — WebUI (`frontend/nexus`), Design Tokens & Apple Thin Shells
- [ ] **Migrate to `packages/jaeger-design-tokens`:** Replace `frontend/nexus/src/aether-tokens.css` and `frontend/nexus/src/layout/hermes-skin.css` imports in `frontend/nexus/src/main.tsx` with `packages/jaeger-design-tokens`.
- [ ] **Implement Locked Responsive System:** Container-measured breakpoints (`<600`, `600–839`, `840–1199`, `1200–1599`, `1600+`, short height `<500px`), phone bottom bar locked to **Chat / Agents / Work / Research / More**, and verified layouts across iPhone, Foldable, iPad (Split View / Slide Over), and Mac in both orientations and light/dark modes.
- [ ] **Complete End-to-End Wiring of All Stock Tabs & Add-ons:**
  - Wire `Chats`, `Agents`, `Connections`, `Jaeger Market`, `Library`, `Routines`, `Inbox`, `Notifications`, and `Settings` (all 5 groups / 16 screens) to live Gateway endpoints with zero mock data, zero 404/500s, and working keyboard/focus/Escape accessibility.
  - Ensure all optional add-ons (`Live Office`, `Work`, `Studio`, `Machine`, `Research`, `Avatar/VRM`, `Mail Steward`) toggle cleanly with persisted settings and independent worker lifecycles.
- [ ] **Consolidate Apple Shells:** Keep `apps/macos` lean and aligned with the same-origin WebUI; unify the two iOS targets in `apps/ios/` (`JaegerMobile` and `JaegerIOSApp`/`JaegerIOSShellCore`) into one clean WKWebView shell sharing `JaegerTheme.swift` tokens.

### Phase 0.0.9-E — Modular Decoupling, Gemma Cleanup & Reliability Hardening
- [ ] **Remove Remaining Hardcoded Gemma References:** Clean all **28** non-test Python files still naming `gemma-4-e4b-it-4bit` / `gemma4:12b` (`jaeger-business/team.py`, `jaeger-hardware/streamdeck_hid.py`, `jaeger-models/{llama_server,local_engine,hwfit}.py`, `jaeger-droid/person_overlay.py`, `jaeger-youtube/*`, and `jaeger-gateway/{routes_perception_controls,routes_hermes_parity,routes_feed_youtube,watch_along,runtime_modules/*}.py`) so local model selection is 100% dynamic from oMLX / configured hardware fit.
- [ ] **Decouple `jaeger-gateway`:**
  - Isolate the **34** phone/Hermes compatibility files into a clean adapter boundary (separate subpackage or dedicated `jaeger-hermes-adapter` package) so Hermes wire details never leak into Jaeger Core.
  - Trim `jaeger-gateway`'s **23** hard internal package dependencies by moving optional add-ons (`avatar`, `choreography`, `droid`, `hardware`, `vision`, `youtube`, etc.) behind a unified module manager / capability registry with independent crash/health isolation.
- [ ] **Close Remaining Reliability Gaps (from `HERMES_V1_MODULAR_AUDIT.md`):**
  - Complete live ACP subagent continuation across restarts, durable channel delivery ledger reconciliation, long-chat compaction round-trips with tool-output pointers, and standalone voice module contract fixes (`jaeger-kokoro-tts`, `jaeger-whisper-stt`).
  - Prove the **Non-AI Acceptance Test** (all LLM providers disabled → local perception, E-Stop safety, deterministic schedules, SQLite persistence, and health checks all pass).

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
