# JaegerAI 0.0.9 — Feature Reconciliation Report

**Integration branch:** `release/0.0.9`
**Base (`origin/master`):** `edf7b17ad92e7febd5e498eb62153f4a3b53a567` (18 master-exclusive commits)
**Merged (`dev`):** `740eee768e1016fcc91352d781f394989cc0a24f` (80 dev-exclusive commits)
**Reconciliation merge commit:** `6d01d1ef0`
**Scope:** Reconciled both branches in an isolated worktree while keeping active `~/GitHub/JaegerAI` services and the separate `jaeger-0.0.9` Hermes-derived checkout untouched.

---

The tables inventory source features at integration. Recheck behavior on the installed build using the [release plan](../../RELEASE-PLAN-0.0.9.md).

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

## 3. Release branch follow-up

- Source at `976794f41` supplied API scaffolding, installer scripts, a proxy and launch material. See [independent findings](EVIDENCE_LEDGER.md).
- The experimental plan route uses Gateway-owned proof, per-request reservations and a local usage summary. A plan cannot select a metered fallback.
- The private phone listener shares the canonical dispatcher. Existing upstream proxy behavior requires explicit configuration.
- Installer payload now contains built wheels and the compiled interface. The production installer creates a backup in its per-build directory.
- Camera and microphone controls apply to selected capture paths. Audit all remaining paths before claiming comprehensive privacy.

## 4. Merge Conflict Resolution Summary (`6d01d1ef0`)

Only 4 frontend files had merge conflicts; zero backend Python files conflicted:

1. `frontend/nexus/src/chat/Transcript.tsx` — Kept `master` scoped-approval rendering alongside `dev` Hermes chat layout hooks.
2. `frontend/nexus/src/chat/state.ts` — Kept `master` approval-choice preservation and `dev` multi-tab/agent metadata.
3. `frontend/nexus/src/gateway/rest.ts` — Merged `master` reliability/backup/worktree/subagent/browser REST clients with `dev` remote-host and parity clients.
4. `frontend/nexus/src/settings/SettingsHome.tsx` — Kept `master` reliability/backup settings sections alongside `dev` Hermes 1.0.3 donor tab ordering.

### Retired Group Rooms vs. Group Chats Resolution
- Obsolete room-infrastructure tests in `dev/tests/test_stale_specialist_dispatch.py` (previously skipped in `dev` commit `7a4323827`) were replaced with active tests verifying multi-agent group coordination through the Gateway's `coordinate_bots` architecture, matching the Nexus `Group chats` UI section.
