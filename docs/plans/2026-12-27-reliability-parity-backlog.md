# JaegerAI — Master Unfixed Issues & Reliability/Parity Backlog

> **Baseline:** `feat/stable-working-sessions` @ `2b4cd59d2` · **Verdict:** Supervised use only; withhold unattended release sign-off until Phase 1–4 acceptance criteria pass.
>
> **Sources Merged:**
> 1. Live runtime, DB, log, and branch audit (`sess_05605657ca87`, `gateway.log`, `soak_monitor.sqlite3`, `out/ares-01/09_VERIFICATION/jaeger-010-issues.tsv`, `docs/architecture/jaegerai-010-qualification-framework.md`, `out/portfolio/infra.md`, `out/portfolio/ux_parity_audit.md`, `docs/architecture/ARCHITECTURE.md`).
> 2. Independent qualification audit (`2026-12-27`) across isolated clone of `2b4cd59d2`.

---

## 0. Verified CI & Health Baseline (`2b4cd59d2`)

| Check | Status | Details |
|---|---|---|
| `./jaeger verify ci` (isolated clone) | ✅ 5/5 gates | Includes Core clean-env wheel smoke |
| Backend pytest | ✅ 3,690 passed | 2 skipped, 8,861 warnings, unhandled `jaeger-mcp-connect` `TimeoutError` in log |
| Voice contract tests | ✅ 8 passed | Full voice suites beyond module contracts still unrun |
| Frontend (Nexus) Vitest | ✅ 359 passed | 1 skipped |
| Native iOS shell (`swift test`) | ✅ 25 passed | Not yet wired into standard CI |
| Untracked `studio-core` pytest | ✅ 22 passed | Fails when run from repo root (`storage` import); excluded from tracked release |
| Package layering & imports | ✅ 39 packages | 0 layering violations, 0 import errors |
| SQLite integrity (`quick_check` + WAL) | ✅ Passed | Gateway, Task Board, Memory |
| `pip check` (dependency consistency) | ❌ Failed | `jaeger-whisper-stt` and `jaeger-kokoro-tts` declare missing `jaeger-os>=0.9.0` |
| `uv workspace list --offline` | ❌ Failed | `packages/jaeger-design-tokens` lacks `pyproject.toml` and is not excluded |
| Voice / Droid / Stream Deck connectors | ⚠️ 401 Auth | Blocked on owner auth; not yet verified live |
| `build-provenance.json` | ⚠️ Stale | Still records `66bca550d` dirty instead of live `2b4cd59d2` |

---

## Phase 1 — Trust, Honesty & Execution Integrity (Release Blockers)

### Target Execution State Accounting Contract

Never conflate these states in journals, digests, check-backs, or owner summaries:

| State | Required Evidence |
|---|---|
| **Scheduled** | Durable scheduled job row exists |
| **Assigned** | Worker accepted the assignment |
| **Running** | Live execution evidence exists |
| **Progressing** | Measurable progress occurred (not artifact names in prose) |
| **Implemented** | Actual deliverables exist on disk / target surface |
| **Tested** | Relevant tests executed successfully |
| **Verified** | Independent acceptance criteria satisfied |
| **Completed** | Every required deliverable passed verification |
| **Blocked** | Specific recorded blocker prevents continuation |

### Phase 1 Items

- **R1-01 (P1) — Paused goals can reactivate:** `autodream_coordinator.py:170-203` uses a pre-worker checkpoint and writes `active` on budget continuation; `board_worker_coordinator.py:135-172` guards work-plan pauses, not normal parent goals. Enforce transactional live-state check at dispatch and settlement.
- **R1-02 (P1) — Failed work journaled as completed:** `autodream_coordinator.py:144-149,286-325` returns early on empty content and journals `goal_completed`/`completed` after non-empty responses without verifying a successful verdict. Gate completion on verified outcome; log failures/progress separately.
- **R1-03 (P1) — Restart recovery trusts stale verification receipt:** `board_worker_coordinator.py:101-123` moves items to `done` from old evidence. Re-verify current deliverables against receipts on restart before marking `done`.
- **R1-04 (P1) — Inconsistent background eligibility & prose-only progress:** `autodream_coordinator.py:41-57` vs `assignment_reporting.py:37-58`. Share one eligibility predicate across schedulers (including `auto_promoted`, pacing, burst limits, paused plans/goals, and review-only exclusions) and require verifiable progress evidence rather than artifact names in prose.
- **R1-05 (P1) — Live step-1 bare-intent guard bypassed:** `packages/jaeger-loop/src/jaeger_loop/turn_harness.py:59-96` missed 4 consecutive live turns (`sess_05605657ca87` `#2733, #2735, #2737, #2741`) due to `all(...)` sentence-start matching and missing verbs (`look up`, mid-sentence `so I'll trace...`).
- **R1-06 (P1) — Context compaction summarizer emitted bare-intent stub:** `session_lifecycle.py:275-315` allowed meta-narration (`"I'll reconstruct the handoff..."`) to overwrite `compaction_handoff`. Reject/retry bare-intent compaction outputs and preserve prior handoff on fallback.
- **R1-07 (P1) — Dispatcher shutdown race across event loops:** `packages/jaeger-orchestration/src/jaeger_orchestration/task_board.py:2318-2329` clears `_task` without awaiting a foreign-loop task. Serialize stop/restart safely across loops.
- **R1-08 (P2) — Inaccurate status/digest reporting & checkpoint clobbering:** `slash_commands.py:381-389` (`/goal status` labels unfiltered goals active), `autonomy_http_service.py:35-42,109-113` (digest counts dispatches toward completions), `routes_memory_research.py:368-375` (omitted checkpoint clobbers existing checkpoint).
- **R1-09 (P2) — Ollama residency eviction failure (`ResidencyProbeError`):** `packages/jaeger-models/src/jaeger_models/omlx.py:480-532` fails unloading `qwen3:14b` via `/api/chat` `keep_alive=0`, blocking local `oMLX` slots and forcing cloud fallback (`J010`).

---

## Phase 2 — Conversation, Cross-Device & Notification Reliability

- **R2-01 (P1) — Archive races with incoming send:** `routes_sessions.py:187`, `routes_canonical_ws.py:452`, `dispatch.py:104`. Coordinate admission and archive with one session fence.
- **R2-02 (P1) — Hermes reconnect / replay metadata stripped:** `compat/hermes/phone_protocol.py:391-406`. Negotiate versioned fields or compatible gap recovery without breaking older clients.
- **R2-03 (P1) — Background worker notifications lost at turn shutdown:** `reactive_wake_coordinator.py:263-285` steers a live mailbox before durable persistence. Persist durably before steering, acknowledge consumption, and recover once across restart. (Reconcile `dev/dispatch-receipts` `38d5aa25f`.)
- **R2-04 (P1) — Internal settlement / check-back isolation is WebUI-only:** `frontend/nexus/src/chat/routine-filter.ts:117-133` hides `[Reactive Worker Settlement`, `**Check-back update (`, and `**@<bot> handoff (` only in Nexus WebUI; `modular_gateway.sqlite3` and Hermes/iOS mobile API still expose them in main chat.
- **R2-05 (P1) — Photo / attachment delivery contract (Gate 01 · `J001`–`J008`):** Reconcile `photo-budget.ts` (`4 MiB` vs Gateway `12 MiB`), merge client 12 MiB guard (`e1c5a547f`) + large-JPEG reconnect test (`8a05b1612`), add binary upload + message-ID dedupe, and close `J003`–`J008`.
- **R2-06 (P2) — Long-context >1,000-message truncation & group-turn duplicate persistence:** `session_lifecycle.py:231` and `group_turn_runner.py:538`.
- **R2-07 (P2) — Recreated agent history & project-room isolation (`J018`):** `routes_grokbot.py`, `routines.py`, `bot_dm_service.py` need generation filtering and project-room isolation.

---

## Phase 3 — Codex & Antigravity Slash-Command & UX Parity

- **R3-01 (P1) — Unified `/plan` workflow (Codex & Antigravity parity):** Consolidate bare `/plan` (`slash_commands.py:457-464`, `execution_mode_service.py:235-260`) and `/plan <task>` (`slash_catalog.py:256-264,373-393`) into one visible planning state with attached task, structured plan review/revisions, and direct **Proceed / Implement** execution through testing & verification without retyping or custom `/plan on`/`/plan off`/`/execute` commands. Handle mixed `/plan` + `/goal`/`/fix`/`/ship` explicitly.
- **R3-02 (P2) — Slash menu drift & UX parity (`UX-01`–`UX-08`):** Eliminate silent fetch fallback masking, remove 12-match cap, distinguish queued vs running in Live Office, and fix mobile Kanban write-back exception swallowing and multi-board TaskBoard merging.

---

## Phase 4 — Installation, Packaging, Security & Full Qualification

- **Packaging & workspace:** Fix `pip check` (`jaeger-os>=0.9.0` in `jaeger-whisper-stt`/`jaeger-kokoro-tts`), exclude `packages/jaeger-design-tokens` in `pyproject.toml`, consolidate install profiles (`scripts/setup.py`, `scripts/build-core.py`, `jaeger-gateway[full]`), confirm `phone_media.py` wheel (`J009`).
- **CI & repo hygiene:** Wire `swift test` (`apps/ios`), full voice suites, and both UI variants into CI; align `dev/scripts/run_tests.sh` with `scripts/verify.sh`; fail CI on unhandled worker exceptions (`jaeger-mcp-connect` timeout); burn down 8,861 test warnings; ignore/relocate `.jaeger-uploads/`; decide disposition of untracked `studio-core/`; refresh `build-provenance.json` automatically.
- **Security & privacy:** Enforce privacy classifier at the provider request boundary (not just as an optional tool in `tools_core_chat.py`); add real `pip-audit`/OSV checks to CI matching `SECURITY.md`; re-authorize and test Voice/Droid/Stream Deck connectors; document elevated live posture vs fresh defaults.
- **Remaining qualification, infra & domain items:** Close `J011`, `J014`, Gates `01`–`13`; wire `INF-01`–`INF-06` (`reap_stale_orphans`, `checkpoint_sqlite_databases`, `rescue_corrupt_json_files`, `DeliveryCircuitBreaker`, continuous `ConfigHotReloader`, real OAuth expiry checks); build proposed autonomy subsystems in `docs/architecture/ARCHITECTURE.md` and stalled-worker reclaim tests in `out/portfolio/recovery.md`; resolve YouTube ingestion/timeline defects and daily bug-hunt triage.

---

## Unmerged Branch Triage (`2026-12-27`)

| Branch / Commit | Status | Disposition |
|---|---|---|
| `58eb22565` (Duo status island) | Already in `2b4cd59d2` | Skipped (0 diff vs HEAD) |
| `0f43323ce` (WebKit early text/JPEG) | Superseded by `7d54ff602` in `2b4cd59d2` | Skipped (HEAD has newer `clearSent` / `deliverHead`) |
| `38d5aa25f` (`dev/dispatch-receipts`) | Already in `2b4cd59d2` | Verified (`test_dispatch_receipts.py` 0 diff) |
| `dec5038e1` (`dev/dispatch-release`) | Already in `2b4cd59d2` | Verified (`test_review_chain.py` 0 diff) |
| `e1c5a547f` (`feat/010-photo-8645`) | Reconciled on `feat/reliability-parity-phase1` | Updated `FRAME_LIMIT = 12 MiB` + added `gateway.test.ts` regression |
| `8a05b1612` (`feat/010-photo-8645`) | Reconciled on `feat/reliability-parity-phase1` | Applied large-JPEG reconnect regression test cleanly |
| `41b5e06c7` (`hermes/dev-mcp-review`) | Reconciled on `feat/reliability-parity-phase1` | Applied opt-in loopback assignment-status MCP reviewer + test |

---

## Completion & Verification Receipts (`feat/reliability-parity-phase1`)

### Completed Code & Regression Suites

- **Phase 1 (Commit `2a6e8a163`):**
  - `R1-01`–`R1-09`, `R2-04` (Hermes transcript filtering), `R2-06` (compaction >1,000 msgs + bare-intent stub rejection), `pyproject.toml` `uv` workspace exclusion (`packages/jaeger-design-tokens`), `.gitignore` `.jaeger-uploads/`, unmerged branch reconciliation (`e1c5a547f`, `8a05b1612`, `41b5e06c7`).
  - Regression gate: `packages/jaeger-gateway/tests/test_phase1_reliability_parity.py`.
- **Phase 2 & Phase 3 (Commit `b3fe7be6e`):**
  - `R2-01` (fenced `archive_home` vs `submit_with_receipt`), `R2-02` (Hermes `replay_epoch -> authority_epoch` & `snapshot_required` propagation), `R2-03` (durable deterministic `rwake_*` enqueue instead of fragile mailbox steer), `R2-05` (stable `inputId` across unacknowledged photo retries + `J003`–`J008` verified), `R2-06` (group turn partial-reply preservation + real `ResourceGovernor.end_owner_work()` signature fix), `R2-07` / `J018` (recreated-agent history & DM isolation + `CoreGroupStore` project-room membership/join-time isolation).
  - `R3-01` (unified Codex/Antigravity `/plan` & `/plan <task>` visible `PLAN` mode, persisted across restarts, mixed mutating commands deferred, Proceed auto-exits `PLAN -> AGENT`), `R3-02` (`UX-01` honest Live Office queue copy, `UX-04` removed 12-match slash cap & logged fetch errors, `UX-07`/`UX-08` multi-board mobile Kanban TaskBoard projection & HTTP 409 error propagation).
  - Regression gates: `packages/jaeger-gateway/tests/test_phase2_reliability_parity.py`, `packages/jaeger-gateway/tests/test_phase3_slash_and_ux_parity.py`, `frontend/nexus/src/chat/fakeGateway.test.ts`.
- **Phase 4 (Current commit on `feat/reliability-parity-phase1`):**
  - **Packaging & CI Hygiene:** Removed obsolete `jaeger-os>=0.9.0` from `packages/jaeger-whisper-stt/requirements.txt` and `packages/jaeger-kokoro-tts/requirements.txt`; synced `packages/jaeger-gateway/pyproject.toml` `addons`/`full` extras with `scripts/setup.py`; added explicit `J009` `jaeger_gateway/compat/hermes/phone_media.py` Core wheel check in `dev/tests/check_portable_core.py`; aligned `dev/scripts/run_tests.sh` (removed nonexistent `packages/jaeger-agent` & `packages/jaeger-os`); wired `apps/ios` `swift test` and `SECURITY.md` `pip-audit` job into `.github/workflows/ci.yml`; fixed `NotAppKeyWarning` hotspots (`STATE_DIR_KEY`, `PHONE = web.RequestKey`); caught `jaeger-mcp-connect` `TimeoutError`; auto-refreshed `build-provenance.json` on gateway startup in `serve_launcher.py`; fixed `prompt.submit` `queued` flag race when head turn has not yet popped from `_queues`.
  - **Security, Infra (`INF-01`–`INF-05`), & Recovery Drills:** Wired `jaeger_authority.evaluate_cloud_egress` privacy classifier at the outbound model-routing boundary (`turn_runner.py`); wired live `StartupWatchdog.reap_stale_orphans()` (`INF-01`), startup `rescue_corrupt_json_files()` & maintenance `checkpoint_sqlite_databases()` (`INF-02`), JWT/OAuth expiry + xAI/YouTube coverage in `oauth_health.py` (`INF-03`), restart-persistent `DeliveryCircuitBreaker` (`INF-04`), and continuous `ConfigHotReloader` polling in `scheduler_loop` + live `/v1/system/stability` exposure (`INF-05`); added `expected_attempt` & `now` fencing to `TaskBoard.move` and `board_worker_coordinator.py` with all 3 controlled-clock recovery drills (`packages/jaeger-gateway/tests/test_phase4b_security_infra_recovery.py`).
  - **Qualification & YouTube Pipeline (`J011`, `J014`, `YT-01`–`YT-07`):** Verified `J011` (`test_subsystem_isolation.py` 6/6) and `J014` (`test_workbench_cognition.py` 3/3); implemented rolling VTT overlap deduplication + exact 30s hook boundary, persisted playlist cursor resume + invalid-token recovery, missing-card disk verification, and UTC-midnight quota exhaustion deferral in `packages/jaeger-youtube` with full offline tests (`packages/jaeger-youtube/tests/test_playlist_kb.py`).

### Residual Environment / Operator-Only Items (Explicitly Out of Offline Code Scope)

- **Live Gateway Deployment:** Production Gateway PID `30920` on `feat/stable-working-sessions` (`2b4cd59d2`) and `~/.jaeger/` were intentionally left untouched pending owner approval to merge/deploy.
- **Installed Venv Metadata (`pip check`):** Source `requirements.txt` for `jaeger-whisper-stt` and `jaeger-kokoro-tts` no longer require `jaeger-os`; re-installing those two optional packages into `~/.jaeger/venv` (or a fresh `./install.sh`) updates the installed `.dist-info/METADATA`.
- **Authenticated Live Hardware & Connectors:** Voice, Droid, Stream Deck, iPhone/iPad physical device pairing (`INF-06`), and live YouTube/OAuth connectors require owner-authenticated hardware/credentials and remain explicitly uncertified until tested live by the owner.
- **Untracked `studio-core/`:** Left untouched pending owner disposition (track, move, or remove).
