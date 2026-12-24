# Historical Requirements Reconciliation — JaegerAI (`0.0.9` → `0.1.0`)

> **Purpose:** Guarantee zero loss of acceptance criteria during consolidation into `docs/requirements/master_registry.json`. Every historical requirement, beta gate, workstream check, known limitation, roadmap pillar, pilot, and Hermes parity capability (`CA-01`–`CA-30`) is mapped below to its canonical `master_registry.json` ID.

## 1. Reconciliation Actions Applied in This Pass

1. **Added missing consolidated requirements (preserving every category weight sum = `100.0`):**
   - **`A-11`** (*Unified Agent/Character identity contract, fail-closed scoped approvals & local-only privacy routing, Non-AI acceptance test & B4 cross-client saved-work persistence*): Captures `PRODUCT_SCOPE.md` Identity Contract + First Integration Slice + Beta Blocker B4 (day-plan deny→approve→restart across clients), `ROADMAP.md` Rules 1 & 3 (Non-AI Acceptance Test), and `HERMES_FEATURE_PARITY.md` `CA-15`/`CA-24`.
   - **`B-12`** (*Owner-scoped Kanban task board, external peer isolation & responsive Nexus WebUI / native Apple shells parity*): Captures `PRODUCT_SCOPE.md` Tasks & Peers + Nexus workstreams, `ROADMAP.md` Phase 0.0.9-D, and `HERMES_FEATURE_PARITY.md` `CA-27`.
   - **Expanded `M-02` & `M-03`:** Explicitly folded `MARKETING_CLAIMS_MATRIX.md` + `ROADMAP.md` Rule 6 (donor licensing hygiene) into `M-02`, and cryptographic verification receipts + independent novice walkthrough + owner release authorization (`RELEASE-PLAN-0.0.9.md` Phases 9, 11, 12; `PRODUCT_SCOPE.md` B5) into `M-03`.
2. **Honest downgrades under the new cryptographic receipt gate (`jaeger-verification-receipt/v1`):**
   - **`A-03`** downgraded `maturity_impl` from `live_verified` (85) → `integration_tested` (70) (`verification_receipts: []`) because `docs/release-0.0.9/MODEL_BENCHMARK_REPORT.md` explicitly records that underlying prompts and per-case receipts are missing.
   - **`D-07`** downgraded `maturity_impl` from `live_verified` (85) → `integration_tested` (70) with honest `outcome: "partial"` receipt (`rcpt_creative_benchmark_v1_v2_partial.json`), reflecting the `post-upgrade-v2` regression (`7/12` vs `baseline-v1` `9/12`) and unrun Wave 3 `--extended-duration --verify-skill-context` qualification.
3. **Verified receipts bootstrapped from authentic on-disk evidence:**
   - `docs/evidence/receipts/rcpt_rc1_gateway_soak_and_models_5cd.json` (`outcome: "pass"`, commit `b3b27e9667dc9b2be2b4dc650b12b27cb1da0577`) → `A-01`, `A-02`, `A-04`, `D-06`.
   - `docs/evidence/receipts/rcpt_definitive_p3_coding_and_compaction.json` (`outcome: "pass"`, commit `55630e78c83fcdf023f6827da527657cd80f4afe`) → `A-04`, `A-08`, `D-06`.
   - `docs/evidence/receipts/rcpt_creative_benchmark_v1_v2_partial.json` (`outcome: "partial"`, commit `2d988a69ad4b374c027af419318309639887bd53`) → `D-07`, `A-02`.

---

## 2. `docs/release-0.0.9/PRODUCT_SCOPE.md` Mapping

| Historical Criterion | Master Registry ID(s) | Notes |
|---|---|---|
| Identity contract (Agent vs Subagent vs Character zero-authority, Session ownership, fresh install zero personal data) | `A-11`, `A-07`, `A-10` | Newly codified in `A-11` with cross-agent history isolation & stale-specialist rejection. |
| First integration slice (one stable ID across Nexus/phone/workers/receipts; swap/remove Character without forking; upgrade & rollback from old IDs) | `A-11`, `B-01`, `B-10` | Tracked under `A-11` remaining blockers until end-to-end single-ID trace receipt lands. |
| Beta Blocker **B1 Mac** (signed/notarized double-click install, clean Mac, menu item/gateway agreement, upgrade/backup/restore/rollback) | `A-10`, `B-10` | Pilot 5 (`docs/pilots/05_clean_mac_distribution.md`). |
| Beta Blocker **B2 Intelligence** (one qualified subscription, responder/usage/limits/receipts/expiry/recovery, zero silent metered spillover, unknown capacity blocks auto use) | `A-02`, `B-07` | Aligned with `PROVIDER_QUALIFICATION_MATRIX.md`. |
| Beta Blocker **B3 Phone** (stock App Store Hermes iOS private connection with Hermes unavailable; discovery, login/refresh, WS, roster, paged history `api_content`, streaming, Wi-Fi↔cellular, revocation, reject foreign tokens) | `B-01`, `B-02` | Aligned with `HERMES_MOBILE.md` and Pilot 1 (`docs/pilots/01_iphone_and_messaging.md`). |
| Beta Blocker **B4 Saved work** (day-plan scenario: correct plan, deny write, approve once, reopen after restart, matching run/approval/receipt/session across clients) | `A-11`, `A-04`, `A-08` | Explicitly carried in `A-11` remaining blockers. |
| Beta Blocker **B5 Release** (clean suite/CI, 27-task battery, workday soak, interruption/privacy checks, novice walkthrough, 80-journey regression reconciliation, signed bytes/checksums, evidence invalidation, claims-to-proof, owner sign-off) | `D-06`, `A-10`, `M-02`, `M-03` | Cryptographic receipt gate enforces evidence invalidation on artifact hash drift. |
| Workstream: **API compatibility** (803 doors: 429 HTTP, 271 RPC, 82 events, 21 server requests; no stub/denial credit) | `B-01` | 663/803 verified; 140 remaining. |
| Workstream: **Nexus** (one typed client, permanent chats, side threads, group chats, tabs, attachments, model picker, settings, mobile width, no cross-agent leakage) | `B-03`, `B-04`, `B-06`, `B-07`, `B-08`, `B-11`, `B-12` | `B-12` explicitly captures responsive Nexus & native Apple shells parity (`CA-27`). |
| Workstream: **Tasks and peers** (owner-scoped Kanban, assignment/progress/comments/retries/recovery/review; separate external peers from native agents without owner elevation) | `B-12`, `A-07`, `D-06` | Explicitly carried in `B-12`. |
| Workstream: **Modular intelligence** (swappable providers/local models/solvers, offline compaction with network denied, role quality/cost ranking, exhausted pools/outage) | `A-02`, `A-03`, `A-08` | `A-03` honestly downgraded pending Wave 3 oMLX/32 GB receipt. |
| Workstream: **Reliability** (scoped approvals, bounded retries, stuck-loop stop, delivery ledger, worktree isolation, supervised browsing, backup & recovery) | `A-01`, `A-04`, `A-05`, `A-07`, `A-08`, `A-11`, `B-09`, `B-10` | Full coverage across Core A and B. |
| Workstream: **Droid** (safety & E-Stop first, two-way voice, local speaker isolation, presence, camera/eye, Stream Deck, lighting, capture off by default, 60-min live media soak) | `E-01`, `E-02`, `E-03`, `E-04` | Separate `physical_droid` qualification track (Pilot 4). |
| Workstream: **Perception** (fast local detection/tracking/prediction ~30 updates/s, compact obs ~1/s, latency/thermal/dropped frames, max 1 heavy model on 32 GB) | `E-04`, `A-03` | 60-minute live perception soak explicitly carried in `E-04` blockers. |
| Workstream: **Knowledge** (local provenance, retrieval, corrections, session continuity, opt-in notes/media intake, verified capture before authorized cleanup, no auto history deletion) | `C-06`, `D-01`, `D-02`, `D-03` | Pilot 3 (`docs/pilots/03_youtube_knowledge_ingestion.md`) covers verified cleanup. |
| Workstream: **Optional add-ons** (editable settings, visible state, start/stop, independent of open chat; Mail Steward advisory labels, protected mail, approved same-account filing with undo) | `C-01`, `B-05` | Pilot 2 (`docs/pilots/02_mail_calendar_personal_ops.md`). |

---

## 3. `RELEASE-PLAN-0.0.9.md` (Phases 1–12) Mapping

| Release Plan Phase | Master Registry ID(s) |
|---|---|
| Phase 1: Integration (branch reconciliation, retained behavior retest — `FEATURE_RECONCILIATION.md`) | `A-01`, `B-10`, `B-12` |
| Phase 2: Engineering (full clean suite, hosted CI across supported platforms) | `A-01`, `M-03` |
| Phase 3: Cloud default (one qualifying subscription live sign-in, tools, receipts, limits, billing, recovery — `PROVIDER_QUALIFICATION_MATRIX.md`) | `A-02`, `B-07` |
| Phase 4: Local media (default-off capture audit, 60-min sustained perception soak — `MODEL_BENCHMARK_REPORT.md`) | `A-03`, `E-01`, `E-04` |
| Phase 5: Mac (signed/notarized download, clean-Mac Finder run, logout, upgrade, rollback — `INSTALL_AND_ROLLBACK.md`) | `A-10`, `B-10` |
| Phase 6: Phone (stock App Store Hermes iOS on Wi-Fi & cellular, guided private setup, revocation — `HERMES_MOBILE.md`) | `B-01`, `B-02` |
| Phase 7: Positioning (every claim matched to build evidence — `MARKETING_CLAIMS_MATRIX.md`) | `M-02` |
| Phase 8: Launch material (`README.md`, website previews, release notes, limitations, sample-data captures) | `M-01`, `M-02` |
| Phase 9: Product acceptance (27-task installed battery, workday soak, interruption tests, independent novice walkthrough) | `D-06`, `A-08`, `M-03` |
| Phase 10: Packaging (signed bytes, nested wheels, SHA256SUMS, permissions, clean install) | `A-10`, `M-02` |
| Phase 11: Publish (draft-only workflow, explicit release-owner authorization, beta then website) | `M-01`, `M-03`, `A-10` |
| Phase 12: Record (final SHAs, cryptographic receipts, sign-off, rollback target) | `M-03`, `A-10` |

---

## 4. `KNOWN-LIMITATIONS.md` (8 Verified Boundaries) Mapping

| Known Limitation | Master Registry ID(s) | Current Honesty State |
|---|---|---|
| Distribution & Code Signing (ad hoc signature, Apple Silicon arm64, Developer ID notarization open) | `A-10` | `maturity_ops: implemented` |
| Headless Cold-Boot Recovery (FileVault pre-boot unlock vs service restart) | `A-10`, `A-08` | Explicitly carried in `A-08` & `A-10` blockers |
| Subscriptions & Optional Providers (Nous/Google AI Ultra unwired; multi-day quota/billing trial open) | `A-02`, `B-07` | `A-02` `maturity_ops: integration_tested` |
| Physical iPhone Client Verification (663/803 doors verified; physical Wi-Fi↔cellular trial open) | `B-01`, `B-02` | `B-02` `maturity_ops: designed` |
| Local Media, Perception, Avatar & Hardware (experimental & default OFF; dynamic oMLX) | `A-03`, `E-01`–`E-05` | `A-03` downgraded to `integration_tested`; `E-01`–`E-05` in `physical_droid` track |
| Worldview Extension (fixture-backed vertical slice; opt-in live feeds pending browser proof) | `E-05` | `maturity_ops: unit_tested` |
| Planned Nexus Menu & Workspace Items (`New project`, `Export agent`, `Move to section`, etc.) | `B-03`, `B-06`, `B-12` | Open in Wave 3 UI |
| Extended Endurance & Workday Soak (27-task battery & multi-day unattended soak open) | `D-06`, `M-03` | `D-06` `maturity_ops: integration_tested` |

---

## 5. `docs/ROADMAP.md` Mapping

| Roadmap Section | Master Registry ID(s) |
|---|---|
| Rule 1 (Identity & Ownership — user-owned `~/.jaeger/identity.json`, zero-authority Characters) | `A-11`, `A-01` |
| Rule 2 (32 GB Apple Silicon hybrid resource split, max 1 heavy local model, zero hardcoded Gemma) | `A-02`, `A-03` |
| Rule 3 (Fail-Closed Safety & Non-AI Acceptance Test) | `A-11`, `E-02`, `E-04` |
| Rule 4 (Thin Gateway & Isolated Hermes Adapter) | `A-01`, `B-01` |
| Rule 5 (Honest Evidence Only — no credit for static matches/stubs/mocks) | `M-03` (enforced by `scripts/readiness_receipts.py`) |
| Rule 6 (Donor Licensing Hygiene — MIT/Apache-2.0 attribution, zero AGPL/GPL) | `M-02` |
| Phases `0.0.9-A` through `0.0.9-F` | `A-01`–`A-11`, `B-01`, `B-02`, `B-12`, `D-06`, `M-03` |
| Pillar 1: Same-Chat Multi-Provider Switching + Unified Quota Strip | `A-02`, `B-07` |
| Pillar 2: Toggleable IDE Workbench Mode -> Same Session on iPhone | `A-04`, `B-06`, `B-12` |
| Pillar 3: Direct-Execution Default & Anti-Bureaucracy Guardrails | `A-04`, `A-07`, `A-11` |
| Pillar 4: Lean Prompt + Transparent Active Context Drawer | `A-08`, `A-09` |
| Pillar 5: Honest Live Verification & Delivery Discipline | `M-03` |
| `0.1.0` Graduation Bar (100% Hermes-independent, 803 doors, iOS daily-driver, Nexus/shells, multi-user clean-Mac, truthful marketing) | `B-01`, `B-02`, `B-10`, `B-11`, `B-12`, `A-10`, `M-01`, `M-02`, `M-03` |

---

## 6. `docs/HERMES_FEATURE_PARITY.md` (`CA-01`–`CA-30`) Mapping

| Capability ID(s) | Capability Group | Master Registry ID(s) |
|---|---|---|
| `CA-01`, `CA-02`, `CA-03`, `CA-04` | Self-Awareness (live runtime truth, 9-way `served_model` lineage, context meter, route explanation) | `A-09` |
| `CA-05`, `CA-06`, `CA-07`, `CA-08`, `CA-09`, `CA-10`, `CA-11` | Conversational Settings (30 categories, provenance, live readback, session-vs-global model isolation, drift/conflicts, WAL history/rollback, `/v1/rpc/ws` live UI sync) | `A-09`, `A-02`, `B-07` |
| `CA-12`, `CA-13` | Progressive Tool Discovery (`<=24` pre-promoted schemas) & Truthful Capability/Skill/MCP Introspection | `A-09` |
| `CA-14` | Multi-Provider OAuth/CLI/Local Catalog & Zero-Metered-Leak Guard | `A-02`, `A-03` |
| `CA-15` | Fail-Closed Local-Only Routing for High-Confidence Secrets & `local_only` Sessions | `A-11` |
| `CA-16` | SQLite WAL Facts, Deduplicated Learning, Provenance `explain_id`, `project_memory_scope` & Cascading Forget | `A-09`, `C-06`, `D-01` |
| `CA-17` | Procedural Skill Discovery, Security Scanning & Workspace Loading | `A-09`, `D-04` |
| `CA-18` | Mid-Turn User Steering (`TurnMailbox`) & Immediate Hard-Stop (`CancelScope`) | `A-07` |
| `CA-19` | Machine Verification Receipts & Workspace Artifact Completion Gates | `A-04` |
| `CA-20` | Subagent Delegation, Isolated Git Worktrees, Live Steering/Stop & Stateful `resume` | `A-07` |
| `CA-21` | Cron/Interval Scheduler, Missed-Run Policies, Threat Scanning & Nonzero Script Failure Honesty | `C-09`, `B-05` |
| `CA-22` | Multi-Session Persistence, FTS Search, Lineage Branching, Export, Rewind & Compaction | `A-08`, `A-01` |
| `CA-23` | Agent-Callable Self-Health Diagnostics, Repair, WAL Checkpoint & Scoped Diagnostics API | `D-06`, `A-01` |
| `CA-24` | Out-of-Band Human Approval for Sensitive Changes, Local-Owner Authority & Secret `403` Wall | `A-11` |
| `CA-25` | Live MCP Client/Server Management, Messaging Channels, Browser Verifier & Native Apple PIM | `A-05`, `B-09`, `C-01`, `C-02` |
| `CA-26` | Cross-Gateway Group Chats (`groups.*`, `bot_relay.*`) & Hermes iOS Wire Adapter | `B-01`, `B-02`, `B-04` |
| `CA-27` | Nexus Liquid Glass Workbench, macOS/iOS Native Shells, CLI & Live Voice | `B-12`, `B-06`, `E-01` |
| `CA-28` | 32 GB Apple Silicon `ResourceGovernor` & Physical Hardware E-Stop Latch | `A-03`, `E-02`, `E-04` |
| `CA-29` | Worldview 3D Geospatial Globe Extension & Typed Event/Command Loop | `E-05` |
| `CA-30` | Virtual Performer Avatar Stage & Blinded Transferable-Learning Eval Lab | `E-05`, `D-07` |

---

## 7. Owner Pilot Runbooks (`docs/pilots/`) & `docs/vision-recovery/DASHBOARD.md` Mapping

| Pilot / Vision Artifact | Master Registry ID(s) |
|---|---|
| `docs/pilots/01_iphone_and_messaging.md` | `B-02`, `B-09`, `C-09` |
| `docs/pilots/02_mail_calendar_personal_ops.md` | `C-01`, `C-02` |
| `docs/pilots/03_youtube_knowledge_ingestion.md` | `D-02` |
| `docs/pilots/04_physical_droid_and_voice.md` | `E-01`, `E-02`, `E-03`, `E-04`, `E-05` |
| `docs/pilots/05_clean_mac_distribution.md` | `A-10` |
| `docs/pilots/06_seven_day_hermes_replacement_trial.md` | `M-03`, `B-02`, `D-06` |
| `docs/vision-recovery/DASHBOARD.md` | Auto-generated directly from `docs/requirements/master_registry.json` via `scripts/score_readiness.py --write-dashboard docs/vision-recovery/DASHBOARD.md` |
