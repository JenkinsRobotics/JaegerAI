# JaegerAI — Category B Hermes Replacement Requirement-Level Gap Analysis

> **Baseline:** `0.0.9-dev` (reconciled against `docs/requirements/master_registry.json`, `docs/HERMES_FEATURE_PARITY.md`, `docs/pilots/01_iphone_and_messaging.md`–`06_seven_day_hermes_replacement_trial.md`, and live source inspection across `packages/jaeger-*` and `frontend/nexus/src/`).  
> **Evidence Discipline (7-Tier Gate):** Under `scripts/readiness_receipts.py` and `docs/requirements/RECEIPT_SCHEMA.md`, **a checksum verifies artifact integrity, not independent proof across evidence tiers**. Isolated HTTP + SQLite WAL checks (`gateway_api_integration`) prove implementation wiring (`maturity_impl=85`), but operational readiness stays honestly capped at `integration_tested` (`70`) until `conversational_model_execution`, `real_external_integration`, or `production_verification` passes—and `sustained_proven` (`100`) requires `owner_acceptance` in a live/pilot environment.

---

## 1. Executive Reality Check (Post-7-Tier Enforcement)

| Track / Category | Reqs | Implementation % | Operational Readiness % | >80% Both Gate | Honest Summary |
|---|---:|---:|---:|---|---|
| **Category B — Complete Hermes Replacement** | 12 | **69.10%** | **51.90%** | **OPEN** | Strong backend/compat foundation, but Nexus UI gaps (`B-03`, `B-04`, `B-06`, `B-08`), 140 unverified compat doors (`B-01`), concurrent multiuser hold (`B-11`), and unrun live iPhone/channel pilots (`B-02`, `B-09`) block daily-driver cutover. |
| **Software & Hermes Replacement Track (`software_hermes`)** | 39 | **76.45%** | **62.53%** | **OPEN** | Only **5 of 39** requirements currently hold passing `conversational_model_execution` or `production_verification` receipts (`A-01`, `A-02`, `A-04`, `A-08`, `D-06`); **19** sit at `gateway_api_integration` (`ops=70`), and **23** across the full registry have no passing receipt yet. |

### Master Summary Across All 15 Daily-Driver User Journeys

| # | Daily-Driver User Journey | Mapped Registry IDs | Current Highest Passing Tier | Required Tier to Replace Hermes | Execution Bucket |
|---:|---|---|---|---|---|
| 1 | Conversational reliability | `A-01`, `A-08`, `A-09`, `B-08` | `production_verification` (`A-01`), `conversational_model_execution` (`A-08`), `gateway_api_integration` (`A-09`), `none` (`B-08`) | `conversational_model_execution` + `owner_acceptance` | **Build Now** (live multi-turn soak) + **Post-Handoff** (`Composer.tsx` slash autocomplete) |
| 2 | Tool and skill utilization | `A-09`, `B-05`, `D-04`, `D-07` | `gateway_api_integration` (`A-09`, `B-05`, `D-04`); `partial` `conversational_model_execution` (`D-07`) | `conversational_model_execution` + `owner_acceptance` | **Build Now** (`--verify-skill-context` & v2 regression fix) |
| 3 | Model and provider management | `A-02`, `A-03`, `B-07` | `production_verification` (`A-02`), `gateway_api_integration` (`B-07`), `none` (`A-03`) | `real_external_integration` + `production_verification` + `owner_acceptance` | **Build Now** (oMLX 32 GB soak) + **Wave 4 Owner Pilot** (multi-day OAuth / Nous / Ultra) |
| 4 | Settings self-management | `A-09`, `B-07`, `A-11` | `gateway_api_integration` (`A-09`, `B-07`), `none` (`A-11`) | `conversational_model_execution` + `owner_acceptance` | **Build Now** (live model self-edit + WS UI sync check) |
| 5 | File and attachment handling | `B-06`, `C-06` | `gateway_api_integration` (`C-06`), `none` (`B-06`) | `conversational_model_execution` + `owner_acceptance` | **Post-Handoff UI** (`attach.ts`, `Markdown.tsx`, `Composer.tsx`, sandboxed Preview pane) |
| 6 | Computer and browser operation | `A-05`, `A-06` | `gateway_api_integration` (`A-05`), `none` (`A-06`) | `real_external_integration` + `owner_acceptance` | **Build Now** (`A-06` web research battery) + **Wave 4 Owner Pilot** (live macOS TCC + browser) |
| 7 | Persistent projects | `B-03`, `B-11` | `gateway_api_integration` (`B-03`), `none` (`B-11`) | `conversational_model_execution` + `owner_acceptance` | **Post-Handoff UI** (Nexus Projects sidebar/CRUD) + **Build Now** (project-scoped turn proof) |
| 8 | Memory continuity | `A-08`, `C-06`, `D-01`, `D-03` | `conversational_model_execution` (`A-08`), `gateway_api_integration` (`C-06`, `D-01`, `D-03`) | `conversational_model_execution` + `owner_acceptance` | **Build Now** (cross-session live model recall/forget receipt) + **Wave 4 Pilot 06** (multi-day recall) |
| 9 | Long-running execution | `A-07`, `A-08`, `D-06` | `conversational_model_execution` (`A-08`, `D-06`), `production_verification` (`D-06`), `gateway_api_integration` (`A-07`) | `production_verification` + `owner_acceptance` | **Build Now** (SIGKILL cold-boot recovery + 27-task battery) + **Wave 4 Pilot 06** (workday soak) |
| 10 | Multi-agent delegation | `A-07`, `B-04`, `B-12` | `gateway_api_integration` (`A-07`, `B-04`), `none` (`B-12`) | `conversational_model_execution` + `owner_acceptance` | **Build Now** (live delegated worktree + resume soak) + **Post-Handoff UI** (Nexus `/v1/groups` panel) |
| 11 | Approvals and permissions | `A-05`, `A-11`, `B-11` | `gateway_api_integration` (`A-05`), `none` (`A-11`, `B-11`) | `real_external_integration` + `production_verification` + `owner_acceptance` | **Build Now** (live B4 deny→approve→restart receipt) + **Post-Handoff** (`standard_*` multiuser isolation) |
| 12 | Error recovery | `A-01`, `A-08`, `A-09`, `D-06` | `production_verification` (`A-01`, `D-06`), `conversational_model_execution` (`A-08`), `gateway_api_integration` (`A-09`) | `production_verification` + `owner_acceptance` | **Build Now** (live `self_health` repair + SIGKILL WAL recovery + provider cooldown failover proof) |
| 13 | Scheduled automation | `C-07`, `C-09`, `C-06` | `gateway_api_integration` (`C-06`, `C-07`), `none` (`C-09`) | `production_verification` + `owner_acceptance` | **Build Now** (isolated restart/sleep missed-run soak) + **Wave 4 Pilot 01/06** (multi-day routines) |
| 14 | Mobile and remote access | `B-01`, `B-02`, `B-09`, `B-12`, `C-09` | `none` (`B-01`, `B-02`, `B-09`, `B-12`, `C-09`) | `real_external_integration` + `owner_acceptance` | **Build Now** (close remaining 140 `docs/api/registry.json` doors) + **Wave 4 Pilot 01** (physical iPhone + `>=2` channels) |
| 15 | Verified completion | `A-04`, `D-06`, `M-03` | `conversational_model_execution` (`A-04`, `D-06`), `production_verification` (`A-04`, `D-06`), `none` (`M-03`) | `production_verification` + `owner_acceptance` | **Build Now** (tighten pre-settlement lint gate to kill `ruff=1` slips) + **Wave 4 Pilot 06** (7-day trial) |

---

## 2. Requirement-Level Breakdown of All 15 Prioritized Daily-Driver User Journeys

### Journey 1 — Conversational Reliability
- **Mapped Registry IDs:** `A-01`, `A-08`, `A-09`, `B-08`, `B-12`
- **What Works Today:**
  - *Backend API:* Canonical Gateway HTTP/WS runtime (`packages/jaeger-gateway/src/jaeger_gateway/runtime.py`, `routes_canonical_ws.py`, `stream.py`), cache-stable prompt prefix + volatile turn tail (`runtime_modules/turn_context_builder.py`, `runtime_modules/turn_runner.py`), SQLite WAL session store (`store.py`, `session_repo.py`), and 16 model-free slash commands (`runtime_modules/slash_commands.py`: `/help`, `/status`, `/model`, `/effort`, `/sessions`, `/search`, `/memory`, `/skills`, `/mcp`, `/cron`, `/chat|/agent|/plan`, `/diff`, `/fork`, `/compress`, `/reset`, `/health`).
  - *UI:* Nexus Chat Workbench (`frontend/nexus/src/chat/Transcript.tsx`, `Composer.tsx`, `ContextMeter.tsx`, `ConversationRail.tsx`) passes 317 Vitest unit/fakeGateway tests.
  - *Live Conversational Proof:* `A-01` has `production_verification` (`rcpt_rc1_gateway_soak_and_models_5cd.json`); `A-08` has `conversational_model_execution` (`rcpt_definitive_p3_coding_and_compaction.json`, 2/2 live compactions on `codex:gpt-6-sol`).
- **Exact User-Journey Gaps Preventing Hermes Replacement Today:**
  1. Slash command coverage is 16 commands vs Hermes's 82 unified slash commands (`B-08`), and Nexus `Composer.tsx` has **no fuzzy `/` autocomplete popup**.
  2. No live browser post-reload verification across `[390, 412, 1024, 1440]` px in light/dark modes confirming streaming SSE/WS chat never glitches, drops scroll lock, or loses state on reload (`B-12`).
  3. Conversational self-awareness (`A-09`) is only proven via `gateway_api_integration` and mocked `AgentLoop` unit tests, not a live multi-turn model transcript verifying truthful active model/provider/session reporting across switches.
- **Evidence Tier:** Current: `production_verification` (`A-01`), `conversational_model_execution` (`A-08`), `gateway_api_integration` (`A-09`), `none` (`B-08`, `B-12`) → Required: `conversational_model_execution` + `owner_acceptance`.
- **Concrete Bounded Implementation Slice:**
  - *Build Now:* Run an isolated live-model conversational reliability suite (active model/effort reporting, `/model`, `/effort`, `/fork`, `/compress`, `/reset`) emitting a `conversational_model_execution` receipt for `A-09` and `B-08`.
  - *Waits for Concurrent Nexus/Multiuser Handoff:* Wire fuzzy slash autocomplete into `frontend/nexus/src/chat/Composer.tsx` and run live responsive Playwright verification (`390/412/1024/1440px`, light+dark) for `B-12`.
  - *Owner-Gated Wave 4 Pilot:* Pilot 06 Days 1–7 conversational stability sign-off (`owner_acceptance`).

### Journey 2 — Tool and Skill Utilization
- **Mapped Registry IDs:** `A-09`, `B-05`, `D-04`, `D-07`
- **What Works Today:**
  - *Backend API:* Progressive `<1 ms` domain pre-promotion (`<=24` active schemas on Step 1 via `packages/jaeger-loop/src/jaeger_loop/toolsets.py`), workspace/state/`.agents/skills`/shared skill discovery & security scanning (`packages/jaeger-skills/src/jaeger_skills/{store,workspace,skills_guard,skill_sandbox_probe}.py`, `runtime_modules/memory_wiki_service.py`), live `PluginRuntime` hook dispatch (`packages/jaeger-gateway/src/jaeger_gateway/plugin_runtime.py`), and `AutoDream` sandbox probe gate (`packages/jaeger-cognition/`).
  - *UI:* Library/Skills destination (`frontend/nexus/src/destinations/library.tsx`) and Plugins settings (`frontend/nexus/src/settings/plugins.tsx`).
  - *Live Conversational Proof:* `rcpt_creative_benchmark_v1_v2_partial.json` (`conversational_model_execution`, `outcome: "partial"`) ran live `codex:gpt-6.3-astra` tasks (`baseline-v1` 9/12, `post-upgrade-v2` regressed to 7/12, `holdout-v2` 4/6). `A-09`, `B-05`, and `D-04` only hold `gateway_api_integration` receipts.
- **Exact User-Journey Gaps Preventing Hermes Replacement Today:**
  1. CreativeBench `post-upgrade-v2` regressed from 9/12 (`75.0%`) to 7/12 (`58.3%`), and `--verify-skill-context` has **not yet proven in a live model run** that auto-selected skills actually enter model prompt context and improve execution (`A-09`, `D-07`).
  2. `PluginRuntime` hooks (`B-05`) and `AutoDream` skill synthesis (`D-04`) have zero `conversational_model_execution` receipts showing a real model invoking plugin-augmented tools or promoting a newly synthesized skill after sandbox probing.
- **Evidence Tier:** Current: `gateway_api_integration` (`A-09`, `B-05`, `D-04`), `partial` `conversational_model_execution` (`D-07`) → Required: passing `conversational_model_execution` + `owner_acceptance`.
- **Concrete Bounded Implementation Slice:**
  - *Build Now:* Root-cause and fix the `post-upgrade-v2` regression, run `scripts/run_creative_benchmark.py --verify-skill-context --extended-duration` on included subscription models, and add a live-model plugin hook + AutoDream synthesis qualification script emitting `conversational_model_execution` receipts for `A-09`, `B-05`, `D-04`, `D-07`.
  - *Owner-Gated Wave 4 Pilot:* Pilot 06 real-task skill reuse audit.

### Journey 3 — Model and Provider Management
- **Mapped Registry IDs:** `A-02`, `A-03`, `B-07`
- **What Works Today:**
  - *Backend API:* Multi-provider routing & included-subscription zero-metered-spillover guard (`packages/jaeger-models/src/jaeger_models/{router,fallback_chain,hybrid_routing,reasoning_effort,preflight,omlx}.py`, `runtime_modules/turn_model_router.py`), `PUT /v1/models/selection` session-isolated selection (`routes_nexus_v1.py`), and fail-closed `Settings -> Providers` custom endpoint/disconnect CRUD (`settings_providers.py`, `routes_settings.py`).
  - *UI:* Collapsible provider selector (`frontend/nexus/src/chat/BarModels.tsx`), `Settings -> Providers` (`frontend/nexus/src/settings/providers.tsx`), and `Settings -> Models` (`frontend/nexus/src/settings/models.tsx`).
  - *Live Conversational Proof:* Stage 5C (`rcpt_rc1_gateway_soak_and_models_5cd.json`, `production_verification`) verified 93-model `/v1/models` inventory (`34.93 ms` cold / `13.68 ms` warm) and live switching across `codex:gpt-6-sol` → `grok:grok-4.7` → `agy-gemini:gemini-4-neon-high`.
- **Exact User-Journey Gaps Preventing Hermes Replacement Today:**
  1. `A-03` (local Apple Silicon oMLX inference & 32 GB `ResourceGovernor` slot discipline) has **zero verification receipts** (`MODEL_BENCHMARK_REPORT.md` lacked per-case receipts and was honestly downgraded to `integration_tested`).
  2. `A-02` lacks a **multi-day OAuth refresh soak** (`packages/jaeger-models/src/jaeger_models/{codex_oauth,xai_oauth,oauth_health}.py`) and live credential verification for Nous Portal (`nous_portal.py`) and Google AI Ultra (`google_ai_ultra.py`).
  3. `B-07` (`Settings -> Providers`) is only verified at `gateway_api_integration` (HTTP CRUD); interactive browser OAuth/endpoint management against live Gateway has not been verified (`real_external_integration`).
- **Evidence Tier:** Current: `production_verification` (`A-02` partial scope), `gateway_api_integration` (`B-07`), `none` (`A-03`) → Required: `conversational_model_execution` (`A-03`) + `real_external_integration` / `production_verification` (`A-02`, `B-07`) + `owner_acceptance`.
- **Concrete Bounded Implementation Slice:**
  - *Build Now:* Execute an isolated local oMLX + 32 GB `ResourceGovernor` pressure soak (verifying max-1 heavy resident model, cloud-prefix slot isolation, and fallback wrapping) emitting a `conversational_model_execution` receipt for `A-03`.
  - *Owner-Gated Wave 4 Pilot:* Multi-day OAuth token refresh soak, optional Nous/Google AI Ultra auth verification, and live `Settings -> Providers` browser walkthrough (Pilot 06 Day 3).

### Journey 4 — Settings Self-Management
- **Mapped Registry IDs:** `A-09`, `B-07`, `A-11`
- **What Works Today:**
  - *Backend API:* Full 30-category non-secret schema, provenance (`session_override`/`environment`/`saved_profile`/`default`), saved-vs-running drift diff, conflict detection, SQLite WAL revision history/compare/rollback, and post-write readback verification (`runtime_modules/{settings_control_service,settings_extended_domains,settings_mutations,settings_history_store,settings_capability_truth}.py`). Emits typed `settings.updated` events over `/v1/rpc/ws` (`canonical_ws_helpers.py`, `stream.py`).
  - *UI:* `frontend/nexus/src/chat/controller.ts` subscribes to `settings.updated` and refreshes routing/models without reload; settings pages live under `frontend/nexus/src/settings/`.
  - *Live Conversational Proof:* None yet — verified only in isolated `pytest` (`test_e2e_conversational_parity.py`, `test_e2e_runtime_autonomy_ws_parity.py`) and `gateway_api_integration` (`rcpt_wave3_isolated_runtime_qualification.json`).
- **Exact User-Journey Gaps Preventing Hermes Replacement Today:**
  1. No `conversational_model_execution` receipt proving a live LLM reliably chooses `jaeger_settings_inspect` / `jaeger_settings_update`, refuses secret keys (`403`), triggers out-of-band human approval for sensitive settings, and rolls back via revision ID on natural user prompts.
  2. Live browser verification that a conversational model setting change updates Nexus UI controls immediately over `/v1/rpc/ws` without page reload has not run against the real built UI bundle.
- **Evidence Tier:** Current: `gateway_api_integration` (`A-09`, `B-07`) → Required: `conversational_model_execution` + `production_verification` + `owner_acceptance`.
- **Concrete Bounded Implementation Slice:**
  - *Build Now:* Run an isolated live-model conversational settings qualification script (inspect provenance → change session model → verify global untouched → rollback → confirm `settings.updated` WS frame) emitting a `conversational_model_execution` receipt for `A-09`.
  - *Owner-Gated Wave 4 Pilot:* Verify live Nexus reload-free sync during Pilot 06.

### Journey 5 — File and Attachment Handling
- **Mapped Registry IDs:** `B-06`, `C-06`
- **What Works Today:**
  - *Backend API:* Document/PKM intake store and scheduler (`packages/jaeger-memory/src/jaeger_memory/intake/`, `packages/jaeger-gateway/src/jaeger_gateway/routes_intake.py`, `runtime_modules/intake_runtime_service.py`) verified at `gateway_api_integration` (`C-06`); multimodal hot-frame attachment for vision/voice (`multimodal_turn.py`).
  - *UI:* `frontend/nexus/src/attach.ts` handles **only** images (`image/*` → JPEG data URL), videos (4 JPEG keyframes), and audio (16 kHz mono PCM). `frontend/nexus/src/chat/markdown.ts` handles paragraphs, headings, lists, code fences, and inline images.
  - *Live Conversational Proof:* None for document attachments or rich rendering (`B-06` is `implemented`/`implemented` with `0` test evidence and `0` receipts).
- **Exact User-Journey Gaps Preventing Hermes Replacement Today:**
  1. **Critical daily-driver blocker (`B-06`):** `frontend/nexus/src/attach.ts` silently returns `[]` for PDFs, DOCX, XLSX, CSV, TXT, JSON, Markdown, and source-code files—users **cannot attach documents or code files in Nexus chat**.
  2. **Markdown & Artifact Rendering (`B-06`):** `frontend/nexus/src/chat/markdown.ts` lacks GFM table parsing; `ReplyMarkdown.tsx:49` and `patchmark/html.ts:199` render `mermaid` blocks as raw `<pre><code>` text instead of diagrams; there is **no sandboxed HTML/SVG live Preview pane**.
  3. No backend upload/extraction bridge wiring attached PDF/Office/text files from Composer into turn context + workspace receipts.
- **Evidence Tier:** Current: `none` (`B-06`), `gateway_api_integration` (`C-06`) → Required: `conversational_model_execution` + `owner_acceptance`.
- **Concrete Bounded Implementation Slice:**
  - *Build Now (Backend-only):* Add typed file-attachment ingestion/extraction service & REST upload route (bounded size, MIME sniffing, PDF/DOCX/CSV/text extraction, fail-closed binary guard) with unit + Gateway API tests.
  - *Waits for Concurrent Nexus/Multiuser Handoff:* Extend `frontend/nexus/src/attach.ts`, `Composer.tsx`, `Markdown.tsx` / `markdown.ts` (GFM tables + Mermaid diagram rendering + sandboxed `iframe sandbox=""` HTML/SVG Preview pane) once concurrent edits to `Composer.tsx` and `Markdown.tsx` are handed off.
  - *Owner-Gated Wave 4 Pilot:* Pilot 06 real PDF/spreadsheet/diagram workflows.

### Journey 6 — Computer and Browser Operation
- **Mapped Registry IDs:** `A-05`, `A-06`
- **What Works Today:**
  - *Backend API:* 4-gate macOS `ComputerUseController` (`packages/jaeger-macos/src/jaeger_macos/{computer_use,computer_guard,tcc}.py`, enforcing E-Stop, `owner_approved=True`, app allowlist, TCC probe, default `dry_run=True`), `MultiDomainBrowserController` (`packages/jaeger-tools/src/jaeger_tools/{multi_domain_browser,browser_guard,browser_verify}.py` with SSRF/metadata/DNS-rebinding protection, DOM secret redaction, and runtime session domain grants), `routes_browser.py`, and web search (`packages/jaeger-tools/src/jaeger_tools/web_search.py`).
  - *UI:* `frontend/nexus/src/BrowserPane.tsx` and `frontend/nexus/src/settings/browser.tsx`.
  - *Live Conversational Proof:* `A-05` has only `gateway_api_integration` (`rcpt_wave3_isolated_runtime_qualification.json`, probe 06 with deterministic stubs); `A-06` (web/deep research) has **zero receipts** (`ops=unit_tested`).
- **Exact User-Journey Gaps Preventing Hermes Replacement Today:**
  1. `MacOSQuartzBackend` (`computer_use.py`) has **never been verified with real macOS TCC Screen Recording + Accessibility permissions** against live desktop apps (`real_external_integration`).
  2. `MultiDomainBrowserController` has not executed a live conversational multi-domain Playwright session verifying redirect policy re-check, DOM extraction, and secret redaction on real web apps (`real_external_integration`).
  3. Multi-backend web/deep research synthesis (`A-06`) lacks a reproducible live reliability & citation-accuracy qualification battery (`real_external_integration` / `conversational_model_execution`).
- **Evidence Tier:** Current: `gateway_api_integration` (`A-05`), `none` (`A-06`) → Required: `real_external_integration` + `owner_acceptance`.
- **Concrete Bounded Implementation Slice:**
  - *Build Now:* Build and run a bounded live web/deep-research synthesis battery (`A-06`) against deterministic + live public docs emitting a `conversational_model_execution` / `real_external_integration` receipt.
  - *Owner-Gated Wave 4 Pilot:* Owner-approved live macOS TCC desktop automation & multi-domain browser pilot (`A-05`, `real_external_integration`).

### Journey 7 — Persistent Projects
- **Mapped Registry IDs:** `B-03`, `B-11`
- **What Works Today:**
  - *Backend API:* First-class SQLite WAL Projects repository and `/v1/projects` CRUD + `/v1/projects/{project_id}/sessions` link/unlink routes (`packages/jaeger-gateway/src/jaeger_gateway/{projects_repo,routes_projects}.py`), plus per-project memory scope (`GET/PUT /v1/projects/{project_id}/memory-scope` in `routes_memory_transparency.py`). Verified at `gateway_api_integration` (`rcpt_wave3_isolated_runtime_qualification.json`, probe 09).
  - *UI:* `frontend/nexus/src/gateway/rest.ts` ONLY calls `/v1/projects/{project_id}/memory-scope` — **zero Nexus UI components call `/v1/projects` CRUD or session linking**.
  - *Live Conversational Proof:* None yet.
- **Exact User-Journey Gaps Preventing Hermes Replacement Today:**
  1. **No Projects UI in Nexus (`B-03`):** Users cannot create, browse, edit instructions/pinned files, switch active project, or group threads under a project from Nexus sidebar (`ConversationRail.tsx`).
  2. **No live conversational project-context proof:** Need `conversational_model_execution` proof that linking a session to a project actually injects project instructions, pinned files, and `project_memory_scope` into a live LLM turn across restarts.
  3. Multiuser project/chat ownership boundaries wait on concurrent `standard_*` workstream (`B-11`).
- **Evidence Tier:** Current: `gateway_api_integration` (`B-03`), `none` (`B-11`) → Required: `conversational_model_execution` + `owner_acceptance`.
- **Concrete Bounded Implementation Slice:**
  - *Build Now (Backend + Live Model):* Verify project instructions & pinned files are injected into `turn_context_builder.py` for linked sessions and run a live-model qualification test emitting a `conversational_model_execution` receipt for `B-03`.
  - *Waits for Concurrent Nexus/Multiuser Handoff:* Add Nexus Projects sidebar section, project creation/settings modal, and session-to-project switcher (`frontend/nexus/src/chat/ConversationRail.tsx`, `gateway/rest.ts`), and align ownership with `B-11`.
  - *Owner-Gated Wave 4 Pilot:* Pilot 06 Day 5 multi-session project recall trial.

### Journey 8 — Memory Continuity
- **Mapped Registry IDs:** `A-08`, `C-06`, `D-01`, `D-03`
- **What Works Today:**
  - *Backend API:* SQLite WAL state memory, deduplicated `PersistentLearningStore` with cascading parent→child forget, `MemoryTransparencyService` (`explain_id` provenance + `project_memory_scope`), `LocalWikiStore`, and `UnifiedKnowledgeService` cited retrieval (`packages/jaeger-memory/src/jaeger_memory/{store,learning,transparency,wiki,unified_knowledge}.py`, `runtime_modules/memory_wiki_service.py`, `tools/tools_memory_goals.py`). `A-08` context compaction passed 2/2 live runs (`rcpt_definitive_p3_coding_and_compaction.json`).
  - *UI:* Memory settings (`frontend/nexus/src/settings/memory.tsx`) and `/v1/memory/records*` endpoints.
  - *Live Conversational Proof:* `A-08` has `conversational_model_execution`; `C-06`, `D-01`, and `D-03` hold only `gateway_api_integration` receipts.
- **Exact User-Journey Gaps Preventing Hermes Replacement Today:**
  1. No `conversational_model_execution` receipt proving a live LLM stores facts/corrections (`D-03`), retrieves cited unified knowledge across sessions/restarts (`D-01`), respects `project_only`/`off` scoping, and executes cascading forget without hallucinating forgotten facts.
  2. Multi-day real-life memory continuity across Mac + iPhone sessions has not been exercised (`Pilot 06 Day 5`).
- **Evidence Tier:** Current: `conversational_model_execution` (`A-08`), `gateway_api_integration` (`C-06`, `D-01`, `D-03`) → Required: `conversational_model_execution` + `owner_acceptance`.
- **Concrete Bounded Implementation Slice:**
  - *Build Now:* Execute an isolated live-model 3-session memory continuity harness (Session 1 teach + correct → Gateway restart → Session 2 cited recall + `explain_id` → Session 3 cascading forget + verify absence) emitting a `conversational_model_execution` receipt for `D-01` and `D-03`.
  - *Owner-Gated Wave 4 Pilot:* Pilot 06 Day 5 cross-day recall sign-off.

### Journey 9 — Long-Running Execution
- **Mapped Registry IDs:** `A-07`, `A-08`, `D-06`
- **What Works Today:**
  - *Backend API:* `TurnMailbox` mid-turn steering & `CancelScope` hard stop (`packages/jaeger-loop/src/jaeger_loop/{primitives,turn,liveness,auto_recovery}.py`), SQLite WAL checkpoint/event journal (`checkpoint_repo.py`, `event_journal_repo.py`, `runtime_modules/task_continuity.py`), and `run_autonomy_soak.py` / `run_pressure_benchmark.py`.
  - *UI:* Floating composer steer bar, Stop button, `LivePlanBar.tsx`, and `RewindDialog.tsx`.
  - *Live Conversational Proof:* `rcpt_definitive_p3_coding_and_compaction.json` (`conversational_model_execution`) passed 2/2 unattended `7C_unattended_monitord_v2` and 2/2 `7A_compaction_pressure_ledgerflow`; `rcpt_rc1_gateway_soak_and_models_5cd.json` (`production_verification`) passed Stage 5D 4/4 tasks with RSS `188.11→193.36 MB` and `0` orphan child PIDs.
- **Exact User-Journey Gaps Preventing Hermes Replacement Today:**
  1. **Hard-kill (`SIGKILL`) cold-boot recovery proof (`A-08`)** is still open — only controlled mid-run interruption recovery has been proven.
  2. **27-task installed battery & multi-day unattended workday soak (`D-06`)** remain open (Stage 5D only ran 4 tasks).
  3. Mid-turn steering + immediate hard-stop cancellation (`A-07`) has only `gateway_api_integration` proof, not a live LLM streaming steer/cancel receipt confirming zero runaway token burn after Stop.
- **Evidence Tier:** Current: `production_verification` (`D-06` partial scope), `conversational_model_execution` (`A-08`), `gateway_api_integration` (`A-07`) → Required: `production_verification` + `owner_acceptance`.
- **Concrete Bounded Implementation Slice:**
  - *Build Now:* Add an isolated `SIGKILL` Gateway restart recovery harness (spawn ephemeral Gateway → start long task → `SIGKILL` → reboot on same WAL → assert clean resume/reconciliation with 0 orphan PIDs) and a live-model steer/cancel test emitting `conversational_model_execution` / `production_verification` receipts for `A-07` and `A-08`.
  - *Owner-Gated Wave 4 Pilot:* Full 27-task battery & Pilot 06 Day 6–7 unattended workday soak (`D-06`).

### Journey 10 — Multi-Agent Delegation
- **Mapped Registry IDs:** `A-07`, `B-04`, `B-12`
- **What Works Today:**
  - *Backend API:* `SubagentOrchestrator` with git worktree isolation (`packages/jaeger-tools/src/jaeger_tools/worktree_pool.py`), `delegate_task`, `delegate_status`, `stop_subagent`, stateful `resume_subagent` / `message_subagent` (`runtime_modules/subagent_delegator.py`, `routes_subagent_resume.py`, `tools/tools_orchestration_schedule.py`), plus native core `/v1/groups` GroupChat & guarded bot relay (`core_groups_store.py`, `routes_groups_core.py`).
  - *UI:* Agents destination (`frontend/nexus/src/destinations/agents.tsx`), `TaskRoster.tsx`, `HandoffIndicators.tsx`, `settings/subagent-resume.tsx`, `settings/worktrees.tsx`. **Gap:** zero Nexus UI wiring for `/v1/groups`.
  - *Live Conversational Proof:* None yet — `A-07` and `B-04` hold only `gateway_api_integration` receipts.
- **Exact User-Journey Gaps Preventing Hermes Replacement Today:**
  1. **No Nexus GroupChat UI (`B-04`):** `/v1/groups` backend exists and passed probe 04, but Nexus has no GroupChat panel or room composer.
  2. **No live multi-agent delegation soak (`A-07`):** No `conversational_model_execution` receipt proving a real orchestrator delegates parallel worktree tasks, steers/cancels a live worker, resumes a paused worker with preserved transcript/worktree, and prevents worker mutation of owner settings.
  3. **External peer scoped-access live check (`B-12`):** Peer isolation has unit tests, not a live multi-actor verification receipt.
- **Evidence Tier:** Current: `gateway_api_integration` (`A-07`, `B-04`), `none` (`B-12`) → Required: `conversational_model_execution` + `owner_acceptance`.
- **Concrete Bounded Implementation Slice:**
  - *Build Now:* Run an isolated live-model delegation + worktree + stateful `resume_subagent` soak emitting a `conversational_model_execution` receipt for `A-07`.
  - *Waits for Concurrent Nexus/Multiuser Handoff:* Wire Nexus GroupChat UI (`B-04`) to `/v1/groups` once `ConversationRail.tsx` / `ChatSurface.tsx` handoff completes.
  - *Owner-Gated Wave 4 Pilot:* Pilot 06 Day 6 live multi-agent delegation & cross-gateway room test.

### Journey 11 — Approvals and Permissions
- **Mapped Registry IDs:** `A-05`, `A-11`, `B-11`
- **What Works Today:**
  - *Backend API:* Fail-closed `PolicyEngine`, `safety_floor.py`, `write_gate.py`, `seatbelt_base.sbpl` (`packages/jaeger-authority/src/jaeger_authority/`), out-of-band `_request_tool_approval` (`runtime_modules/approval_coordinator.py`, `settings_mutations.py`), local-only privacy routing (`turn_runner.py`), and `OWNER_MANAGEMENT_TOOL_IDS` / `owner_local=False -> 403` boundaries.
  - *UI:* `frontend/nexus/src/chat/RequestCard.tsx`, `settings/approvals.tsx`, `settings/permissions.tsx`.
  - *Live Conversational Proof:* None yet — `A-11` has **zero receipts** (`integration_tested`/`integration_tested`), `B-11` is held for concurrent agent handoff (`implemented`/`designed`).
- **Exact User-Journey Gaps Preventing Hermes Replacement Today:**
  1. **Missing B4 live proof (`A-11`):** No receipt proving an end-to-end deny → owner-approve → Gateway restart → cross-client persistence trace with non-forgeable approval tokens and single-ID Agent/Character swap rollback.
  2. **Multiuser isolation (`B-11`):** Concurrent `standard_*` portal/auth/chat isolation workstream (`standard_auth.py`, `standard_chats.py`, `standard_portal.py`, `standard_phone.py`) is still `held_for_handoff` with zero end-to-end verification receipt.
  3. Live macOS TCC + approval-card interaction in real browser has not been proven (`A-05`).
- **Evidence Tier:** Current: `gateway_api_integration` (`A-05`), `none` (`A-11`, `B-11`) → Required: `conversational_model_execution` + `real_external_integration` + `owner_acceptance`.
- **Concrete Bounded Implementation Slice:**
  - *Build Now:* Build and execute an isolated live-model B4 approval & privacy-routing qualification harness (verify LLM cannot self-approve sensitive setting, deny blocks side effect, out-of-band approve executes + survives Gateway restart, `local_only` blocks cloud egress) emitting a `conversational_model_execution` receipt for `A-11`.
  - *Waits for Concurrent Nexus/Multiuser Handoff:* Integrate and qualify `B-11` multiuser auth/chat isolation once explicitly handed off.
  - *Owner-Gated Wave 4 Pilot:* Owner approval UX verification across Mac + iPhone during Pilot 06.

### Journey 12 — Error Recovery
- **Mapped Registry IDs:** `A-01`, `A-08`, `A-09`, `D-06`, `B-10`
- **What Works Today:**
  - *Backend API:* `self_health(action='diagnose'|'repair'|'restart')` auditing SQLite `quick_check`, `subsystem_supervisor`, provider cooldowns, `routine_incidents`, and recent turn failures (`runtime_modules/health_restart_service.py`, `diagnostics_service.py`), `jaeger-loop/auto_recovery.py`, `model_failure.py`, read-only Hermes state importer & portable WAL backup archive (`hermes_importer.py`, `portable_backup.py`, `routes_backup.py`).
  - *UI:* `OfflineBanner.tsx`, `settings/reliability.tsx`, `settings/backup.tsx`, `settings/sqlite-backups.tsx`.
  - *Live Conversational Proof:* `A-01` and `D-06` hold `production_verification` (`rcpt_rc1_gateway_soak_and_models_5cd.json`); `A-08` holds `conversational_model_execution`; `B-10` holds `gateway_api_integration`.
- **Exact User-Journey Gaps Preventing Hermes Replacement Today:**
  1. **Hard-kill WAL recovery (`A-08`):** No automated proof that killing Gateway mid-turn recovers cleanly without corrupted sessions or wedged locks.
  2. **Live provider failure → cooldown → fallback recovery (`A-02`, `D-06`):** No live conversational receipt proving clean automatic fallback on upstream 429/5xx without silent metered spillover or wedged turn state.
  3. **Hermes importer & backup dry-run (`B-10`):** Only verified on synthetic tmp fixtures in probe 05; needs isolated dry-run against a realistic copied state fixture plus owner approval before touching `~/.hermes` or enabling scheduled backups.
- **Evidence Tier:** Current: `production_verification` (`A-01`, `D-06`), `conversational_model_execution` (`A-08`), `gateway_api_integration` (`A-09`, `B-10`) → Required: `production_verification` + `owner_acceptance`.
- **Concrete Bounded Implementation Slice:**
  - *Build Now:* Combine `SIGKILL` cold-boot WAL recovery, simulated upstream 429 fallback recovery (verifying zero metered leak), and `self_health(action='diagnose'|'repair')` live-model verification into an isolated recovery qualification suite (`A-08`, `A-09`, `D-06`).
  - *Owner-Gated Wave 4 Pilot:* Owner-approved copied-state Hermes migration dry-run (`B-10`) and Pilot 06 real-world failure triage.

### Journey 13 — Scheduled Automation
- **Mapped Registry IDs:** `C-06`, `C-07`, `C-09`, `B-05`
- **What Works Today:**
  - *Backend API:* `scheduler_service.py` + `schedule_repo.py` (`skip`/`run_once`/`catch_up` missed-run policies, `scan_scheduled_prompt` threat scanner, routine `active_hours`/quiet hours, deduplicated `routine_incidents`, fail-closed nonzero exit honesty on zero-token scripts), `IntakeScheduler` (`intake_runtime_service.py`), and proactive daily/weekly life briefings (`life_briefing.py`).
  - *UI:* Routines destination (`frontend/nexus/src/destinations/routines.tsx`) and `/v1/jobs*` / `/v1/routines*` routes (`routes_jobs_routines.py`).
  - *Live Conversational Proof:* `C-06` and `C-07` hold only `gateway_api_integration` receipts; `C-09` holds **zero receipts** (`ops=unit_tested`).
- **Exact User-Journey Gaps Preventing Hermes Replacement Today:**
  1. No `conversational_model_execution` receipt proving a user can conversationally create, inspect, pause, and receive output from a real scheduled routine (and that a failing script routine honestly reports `status='failed'` instead of false success).
  2. No multi-restart / Mac-sleep wake soak proving missed-run deduplication and `active_hours` quiet-window enforcement across real wall-clock sleep/wake cycles (`C-09`).
  3. Daily/weekly life briefing (`C-07`) has only been triggered via HTTP probe, not delivered conversationally to Nexus + mobile/channel with real calendar/intake/finance data (`Pilot 02` & `Pilot 06 Day 4`).
- **Evidence Tier:** Current: `gateway_api_integration` (`C-06`, `C-07`), `none` (`C-09`) → Required: `conversational_model_execution` + `production_verification` + `owner_acceptance`.
- **Concrete Bounded Implementation Slice:**
  - *Build Now:* Run an isolated live-model conversational routine lifecycle test (propose → fire → nonzero-exit failure incident → Gateway restart → missed-run dedup → daily briefing generation) emitting a `conversational_model_execution` receipt for `C-06` and `C-07`.
  - *Owner-Gated Wave 4 Pilot:* Multi-day sleep/wake routine & accountability trial (Pilot 01 & Pilot 06 Day 4/6 for `C-09`).

### Journey 14 — Mobile and Remote Access
- **Mapped Registry IDs:** `B-01`, `B-02`, `B-09`, `B-12`, `C-09`
- **What Works Today:**
  - *Backend API:* Isolated Hermes wire-compatibility adapter (`packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/*` — 40+ modules covering PKCE/password auth, WS RPC dispatch, sessions, models, thinking selector, RoomLink, Kanban, routines, files), channel pairing & delivery ledger (`routes_channels_pairing.py`, `routes_channels_remote.py`, `delivery_ledger.py`, `channel_bridge_service.py`), and Swift native shells (`apps/macos/`, `apps/ios/`).
  - *UI:* `frontend/nexus/src/destinations/connections.tsx`, `settings/pairing.tsx`, and Hermes iOS compatibility surface.
  - *Live Conversational Proof:* **Zero receipts across all 5 requirements (`B-01`, `B-02`, `B-09`, `B-12`, `C-09`).** `B-01` has 663/803 doors verified (140 remaining); `B-02` is `ops=designed`; `B-09` is `ops=implemented`.
- **Exact User-Journey Gaps Preventing Hermes Replacement Today:**
  1. **140 unverified Hermes compatibility API doors (`B-01`):** Remaining doors in `docs/api/registry.json` lack behavioral verification receipts, risking silent 404/schema breaks on unmodified Hermes iOS screens.
  2. **Unproven physical iPhone Wi-Fi ↔ cellular roam (`B-02`, `C-09`):** Unmodified App Store Hermes iOS (`id6807440627`) has not yet executed Pilot 01 over private Tailscale HTTPS across Wi-Fi → cellular → Wi-Fi handoff and Mac Nexus parity check.
  3. **Unproven live messaging channels (`B-09`):** Zero real external delivery receipts across `>=2` configured messaging channels (e.g., Telegram + Signal/Discord/iMessage) with fail-closed unknown-sender rejection.
- **Evidence Tier:** Current: `none` (`B-01`, `B-02`, `B-09`, `B-12`, `C-09`) → Required: `gateway_api_integration` (`B-01` door closure) + `real_external_integration` (`B-02`, `B-09`) + `owner_acceptance`.
- **Concrete Bounded Implementation Slice:**
  - *Build Now:* Audit and close the remaining 140 unverified compatibility doors in `docs/api/registry.json` with automated HTTP/WS contract tests (`B-01`, producing a signed `gateway_api_integration` receipt).
  - *Owner-Gated Wave 4 Pilot:* Execute `docs/pilots/01_iphone_and_messaging.md` (physical iPhone Wi-Fi ↔ cellular + `>=2` live messaging channels) emitting `real_external_integration` and `owner_acceptance` receipts for `B-02`, `B-09`, and `C-09`.

### Journey 15 — Verified Completion
- **Mapped Registry IDs:** `A-04`, `D-06`, `M-03`
- **What Works Today:**
  - *Backend API:* `TurnVerificationReceipt` invalidating stale test passes after subsequent edits (`packages/jaeger-loop/src/jaeger_loop/verification_receipt.py`), `verify_workspace_completion` rejecting missing artifacts (`packages/jaeger-gateway/src/jaeger_gateway/work_completion.py`), atomic syntax-gated editors (`packages/jaeger-tools/src/jaeger_tools/editors.py`), and 7-level evidence-tier cryptographic receipt governance (`scripts/readiness_receipts.py`, `scripts/score_readiness.py`).
  - *UI:* One-click Turn Checkpoint / Diff review (`frontend/nexus/src/WorkReview.tsx`, `chat/ReviewPane.tsx`, `FileChanges.tsx`).
  - *Live Conversational Proof:* `A-04` and `D-06` hold BOTH `conversational_model_execution` (`rcpt_definitive_p3_coding_and_compaction.json`: 9/10 functional vs Hermes 4/10 raw / 6/10 adj, 193/225 blind quality) AND `production_verification` (`rcpt_rc1_gateway_soak_and_models_5cd.json`: 3/3 artifact-verified + 1/1 fail-closed negative canary, 0 false completions).
- **Exact User-Journey Gaps Preventing Hermes Replacement Today:**
  1. **Pre-settlement lint gate slips (`A-04`):** 2/10 live `definitive_p3` trials still exited with single-line `ruff=1` lint slips (80% automated maintainability instead of 100%).
  2. **No 7-day software-only Hermes replacement trial (`M-03`):** `docs/pilots/06_seven_day_hermes_replacement_trial.md` has not been executed, so zero daily-driver requirements hold `owner_acceptance` (`sustained_proven=100`).
  3. **Independent novice walkthrough (`M-03`):** End-to-end clean-user completion check remains open.
- **Evidence Tier:** Current: `production_verification` + `conversational_model_execution` (`A-04`, `D-06`), `none` (`M-03`) → Required: `production_verification` + `owner_acceptance`.
- **Concrete Bounded Implementation Slice:**
  - *Build Now:* Tighten the pre-settlement lint check in `packages/jaeger-loop/src/jaeger_loop/quality_gate.py` / `verification_commands.py` to catch single-line `ruff` regressions before turn settlement, and re-verify on the `definitive_p3` coding tasks (`A-04`).
  - *Owner-Gated Wave 4 Pilot:* Execute the 7-day software-only Hermes replacement trial (`docs/pilots/06_seven_day_hermes_replacement_trial.md`) and novice walkthrough, logging every fallback into `master_registry.json` and signing `owner_acceptance` receipts (`M-03`).

---

## 3. Recommended Execution Sequence to Cross >80% on `software_hermes`

1. **Wave 3A — Build & Qualify Now (No UI Handoff or Owner Hardware Needed):**
   - Run live `conversational_model_execution` qualification harnesses on included subscription/local models for:
     - `A-03` (local oMLX + 32 GB `ResourceGovernor` soak)
     - `A-06` (web/deep-research synthesis battery)
     - `A-07`, `A-08`, `A-09`, `A-11` (live delegation+resume, `SIGKILL` WAL recovery, settings self-edit + WS push, B4 deny→approve→restart)
     - `B-01` (close remaining 140 compat API doors), `B-05`, `B-08` (backend slash expansion)
     - `C-03`–`C-07`, `D-01`, `D-03`–`D-05`, `D-07` (fix CreativeBench v2 regression + `--verify-skill-context`)
   - Tighten pre-settlement `ruff` check (`A-04`).
2. **Wave 3B — Post-Handoff Nexus UI & Multiuser Integration (After Concurrent Agent Handoff):**
   - `B-06`: Rich GFM tables, Mermaid rendering, PDF/Office/code file attachment pipeline, sandboxed HTML/SVG Preview pane.
   - `B-03`, `B-04`, `B-08`, `B-12`: Nexus Projects CRUD sidebar, GroupChat `/v1/groups` panel, Composer fuzzy slash autocomplete, live responsive browser check (`390/412/1024/1440px`, light/dark).
   - `B-11`: Integrate and verify multiuser `standard_*` auth/chat isolation.
3. **Wave 4 — Owner-Gated External & Sustained Pilots (`real_external_integration` → `owner_acceptance`):**
   - Pilot 01 (`B-02`, `B-09`, `C-09`): Physical iPhone Wi-Fi ↔ cellular + `>=2` live messaging channels.
   - Pilot 02 (`C-01`, `C-02`, `A-05`): Live Apple Mail/PIM/TCC + macOS desktop/browser automation.
   - Pilot 03 (`D-02`): Live YouTube playlist knowledge ingestion & owner-approved cleanup.
   - Pilot 06 (`M-03`, `D-06`, `A-02`, `B-10`): 7-day software-only Hermes replacement trial (Hermes kept intact as fallback) + Day-7 fallback triage into `master_registry.json`.
