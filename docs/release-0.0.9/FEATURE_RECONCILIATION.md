# JaegerAI 0.0.9 — Feature Reconciliation Report

**Integration branch:** `release/0.0.9`
**Base (`origin/master`):** `edf7b17ad92e7febd5e498eb62153f4a3b53a567` (18 master-exclusive commits)
**Merged (`dev`):** `740eee768e1016fcc91352d781f394989cc0a24f` (80 dev-exclusive commits)
**Reconciliation merge commit:** `6d01d1ef0`
**Scope:** Reconciled both branches in an isolated worktree (`/Users/matthewjenkins/GitHub/JaegerAI-release-0.0.9`) while keeping active `~/GitHub/JaegerAI` services and the separate `jaeger-0.0.9` Hermes-derived checkout untouched.

---

## 1. Preserved Capabilities from `origin/master` (`edf7b17ad`)

| Capability | Source Modules / Surfaces | Status on `release/0.0.9` | Verification |
|---|---|---|---|
| **SQLite backups & restoration** | `packages/jaeger-reliability`, `/v1/system/backups*`, `RestClient.*Backup*` | **Preserved** | RestClient tests + package suites |
| **Scoped approvals** | `packages/jaeger-authority`, `PendingPrompt` (`approve`/`allow_session`/`allow_always`/`deny`), `toRequestOpenEvent` | **Preserved** | Nexus unit tests + Gateway auth tests |
| **Resumable subagents** | `packages/jaeger-orchestration`, `/v1/subagents/resume*`, `RestClient.*Subagent*` | **Preserved** | RestClient tests + orchestration suites |
| **Runtime locking & recovery** | `packages/jaeger-reliability` (`RuntimeLock`, restart drain), `/v1/system/reliability` | **Preserved** | `audit-guard.py` G24 + reliability tests |
| **Delivery ledger** | `packages/jaeger-reliability`, `/v1/system/delivery-ledger*`, `RestClient.*DeliveryLedger*` | **Preserved** | RestClient tests + reliability tests |
| **Worktree management** | `packages/jaeger-orchestration` (`WorktreePool`), `/v1/worktrees*`, `RestClient.*Worktree*` | **Preserved** | RestClient tests + orchestration tests |
| **Supervised browser controls** | `packages/jaeger-gateway/src/jaeger_gateway/routes_browser.py`, `/v1/browser/*` | **Preserved** | RestClient tests + Gateway tests |
| **Package layering & hygiene** | `dev/tests/test_package_layering.py`, `dev/tests/test_personal_data_hygiene.py`, `scripts/check_health.py` | **Preserved** | Passed (`0 regressions`) |

---

## 2. Preserved Capabilities from `dev` (`740eee768`)

| Capability | Source Modules / Surfaces | Status on `release/0.0.9` | Verification |
|---|---|---|---|
| **Hermes-style 4-pane Nexus UI** | `StatusBar.tsx`, `Composer.tsx`, `ConversationRail.tsx`, `ChatTabs.tsx`, `AgentPanel.tsx`, `LayoutZones.tsx` | **Preserved** | `npm test` (238/238) + `npm run build` |
| **Native macOS `JaegerAI.app` fixes** | `apps/macos/AppIcon.icns`, `Info.plist`, `main.swift`, `ShellChrome.swift`, `jaeger_ai/macos_app.py` | **Preserved** | Swift tests + `codesign --verify --deep --strict` |
| **Provider management & auth health** | `routes_hermes_parity.py`, `settings/providers.tsx` (now routed through `src/gateway/`) | **Preserved + Boundary-Fixed** | `check-boundary.mjs` + `npm test` |
| **Local oMLX integration** | `packages/jaeger-models/src/jaeger_models/omlx.py`, `/v1/local-models/*` | **Preserved** | Unit tests + live oMLX check |
| **Hermes iPhone protocol bridge** | `routes_hermes_iphone_bridge.py` (`/login`, `/auth/*`, `/webapp/*`, `/api/*`, `WS /api/ws`) + scrypt fallback | **Preserved** | `tests/test_hermes_iphone_bridge.py` + live Tailscale smoke |
| **Watchdog & stability guards** | Hot-reload, disk/SQLite guard, circuit breaker, OAuth health (`066c2065d`) | **Preserved** | `check_health.py` passed (`0 regressions`) |
| **Paperclip 3rd-party adapters & JSON profile import** | `/v1/adapters*`, `/v1/profiles/import`, `destinations/agents.tsx` (routed through `src/gateway/`) | **Preserved + Boundary-Fixed** | `check-boundary.mjs` + `npm test` |
| **Profiles, skills & workflows** | 360 YouTube pipeline, Xcode/GitHub workflow, guarded RDP helpers (`987397bc7`) | **Preserved** | Syntax + health checks passed |

---

## 3. New Capabilities Added on `release/0.0.9`

| Phase | Commit | Summary |
|---|---|---|
| Phase 2 | `cd237beae` | Resolved all 41 `check_health.py` violations on newly merged modules; replaced 2 skipped obsolete room tests in `dev/tests/test_stale_specialist_dispatch.py` with active `coordinate_bots` group coordination tests; added `0.0.9-dev` & `release/**` CI triggers; unified product version to `0.0.9`. |
| Phase 3 | `c41cce323` | Added provider-neutral `IntelligenceUsageManager`, atomic reservation & subscription-only failover (reproducing and eliminating 36-exhaustion loops), routing explainability (`GET /v1/models/routing/check`, `/v1/intelligence/route-explain`), `/v1/intelligence/connections`, `/v1/intelligence/usage`, real `/v1/onboarding/readiness`, and 6 built-in guided lessons (`/v1/onboarding/lessons`). |
| Phases 4–6 | `0f48ebb2d` | Added `/v1/perception/policy` (independent camera/mic toggles off by default, raw-media-local-only, bounded rolling buffer, hard `voice_face_auth_allowed: false`, `max_heavy_resident_models: 1`, Experimental badges), upgraded double-click `Install Jaeger AI.command` with pre-flight & automatic `~/.jaeger-backups/` snapshot, added mobile device expiration + revocation (`POST /v1/mobile/devices/{id}/revoke`) and Wi-Fi / Tailscale Serve setup guidance (`GET /v1/mobile/setup`), and added `scripts/build-macos-release.py` + `.github/workflows/release.yml` macOS artifact publication. |
| Phases 7–8 | `6ae45eb20` | Rewrote `README.md` customer-first, authored `RELEASE-NOTES.md`, `KNOWN-LIMITATIONS.md`, and responsive `docs/website/index.html`. |
| Phase 9 | `596fae6e2` | Moved 8 direct `fetch('/v1/...')` calls in `destinations/agents.tsx` and `settings/providers.tsx` into `frontend/nexus/src/gateway/`, restoring 100% `check-boundary.mjs` compliance. |

---

## 4. Merge Conflict Resolution Summary (`6d01d1ef0`)

Only 4 frontend files had merge conflicts; zero backend Python files conflicted:

1. `frontend/nexus/src/chat/Transcript.tsx` — Kept `master` scoped-approval rendering alongside `dev` Hermes chat layout hooks.
2. `frontend/nexus/src/chat/state.ts` — Kept `master` approval-choice preservation and `dev` multi-tab/agent metadata.
3. `frontend/nexus/src/gateway/rest.ts` — Merged `master` reliability/backup/worktree/subagent/browser REST clients with `dev` remote-host and parity clients.
4. `frontend/nexus/src/settings/SettingsHome.tsx` — Kept `master` reliability/backup settings sections alongside `dev` Hermes 1.0.3 donor tab ordering.

### Retired Group Rooms vs. Group Chats Resolution
- Obsolete room-infrastructure tests in `dev/tests/test_stale_specialist_dispatch.py` (previously skipped in `dev` commit `7a4323827`) were replaced with active tests verifying multi-agent group coordination through the Gateway's `coordinate_bots` architecture, matching the Nexus `Group chats` UI section.
