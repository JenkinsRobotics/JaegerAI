# JaegerAI — Master Requirements & Objective Readiness Dashboard

> **Auto-generated from** `docs/requirements/master_registry.json` via `scripts/score_readiness.py` (`2026-12-24T23:45:00Z`).
> **Acceptance Bar:** Every core category (A–E) must independently exceed **80.0%** in both Implementation and Operational Readiness with reproducible evidence.
> **7-Tier Receipt Integrity Gate:** `live_verified` (85) and `sustained_proven` (100) require SHA-256-verified structured JSON receipts under `docs/evidence/receipts/*.json` with qualifying `evidence_tier` (4 unique receipts linked across 25 requirements). Checksums verify artifact integrity, not independent proof across tiers.

## 1. Core Category Readiness (A–E + M)

| Category | Reqs | Implementation % | Operational Readiness % | >80% Both Gate |
|---|---:|---:|---:|---|
| **A. Core AI Agent & Engineering** | 11 | **79.90%** | **70.60%** | OPEN |
| **B. Complete Hermes Replacement** | 12 | **69.10%** | **51.90%** | OPEN |
| **C. Personal Assistant & Life Automation** | 9 | **76.90%** | **60.10%** | OPEN |
| **D. Autonomous Intelligence & Self-Improvement** | 7 | **81.25%** | **67.75%** | OPEN |
| **E. Physical Droid, Perception & Personality** | 5 | **76.75%** | **56.50%** | OPEN |
| **M. IGNITION Website, Provenance & Brand** | 3 | **70.00%** | **65.50%** | OPEN |

## 2. Separate Qualification Tracks (Amendment F)

| Qualification Track | Reqs | Implementation % | Operational Readiness % | >80% Gate |
|---|---:|---:|---:|---|
| **Physical Droid & Embodiment Readiness** (`physical_droid`) | 5 | **76.75%** | **56.50%** | OPEN |
| **Public Installation, Brand & Distribution Readiness** (`public_distribution`) | 3 | **70.00%** | **66.58%** | OPEN |
| **Jaeger Software & Hermes Replacement Readiness** (`software_hermes`) | 39 | **76.45%** | **62.53%** | OPEN |

## 3. Evidence-Tier Breakdown (7-Level Anti-Inflation Gate)

| Evidence Tier | Max Ops Credit | Total Linked Receipts | Passing Receipts | Reqs Backed (Highest Passing Tier) |
|---|---|---:|---:|---:|
| `none` *(no passing receipt)* | `integration_tested` (70) | 0 | 0 | 23 |
| `synthetic_fixture` | `unit_tested` (55) | 0 | 0 | 0 |
| `direct_module` | `unit_tested` (55) | 0 | 0 | 0 |
| `gateway_api_integration` | `integration_tested` (70) | 1 | 1 | 19 |
| `conversational_model_execution` | `live_verified` (85) *(software only)* | 2 | 1 | 1 |
| `real_external_integration` | `live_verified` (85) | 0 | 0 | 0 |
| `production_verification` | `live_verified` (85) | 1 | 1 | 4 |
| `owner_acceptance` | `sustained_proven` (100) | 0 | 0 | 0 |

## 4. Active Unfinished Requirements Carry-Forward Ledger

| ID | Initiative | Track | Impl | Ops | Receipts | Workstream | Top Remaining Blocker |
|---|---|---|---|---|---:|---|---|
| `A-02` | `core_agent_fundamentals` | `software_hermes` | `live_verified` | `integration_tested` | 3 | `W2-A/B1` | Multi-day OAuth refresh soak |
| `A-03` | `core_agent_fundamentals` | `software_hermes` | `integration_tested` | `integration_tested` | 0 | `W3-Live` | Produce signed live oMLX + 32 GB local-model pressure soak receipt in Wave 3 |
| `A-04` | `core_agent_fundamentals` | `software_hermes` | `live_verified` | `live_verified` | 2 | `Core` | Eliminate remaining ruff=1 slips in pre-settlement gate |
| `A-05` | `core_agent_fundamentals` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W2-A/B1` | Isolated live runtime & owner-approved macOS GUI/browser verification |
| `A-06` | `core_agent_fundamentals` | `software_hermes` | `integration_tested` | `unit_tested` | 0 | `W3-Live` | Live research reliability battery receipt |
| `A-07` | `core_agent_fundamentals` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W2-A/B1` | Isolated live multi-agent soak |
| `A-08` | `core_agent_fundamentals` | `software_hermes` | `live_verified` | `live_verified` | 2 | `Core` | Hard-kill cold-boot recovery proof |
| `A-09` | `conversational_self_management` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W2-A/B1` | Confirm selected skills enter live model context during CreativeBench Wave 3 run |
| `A-10` | `public_release_qualification` | `public_distribution` | `integration_tested` | `implemented` | 0 | `W4-Pilot5` | Developer ID notarization |
| `A-11` | `core_agent_fundamentals` | `software_hermes` | `integration_tested` | `integration_tested` | 0 | `W3-Live` | Live B4 day-plan deny->approve->restart cross-client receipt |
| `B-01` | `hermes_parity_replacement` | `software_hermes` | `integration_tested` | `integration_tested` | 0 | `Core` | Close remaining 140 unverified API doors |
| `B-02` | `hermes_parity_replacement` | `software_hermes` | `integration_tested` | `designed` | 0 | `W4-Pilot1` | Physical iPhone Wi-Fi<->cellular owner pilot |
| `B-03` | `hermes_parity_replacement` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W3-UI` | Nexus UI sidebar/menu wiring in Wave 3 |
| `B-04` | `hermes_parity_replacement` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W2-B2` | Wire Nexus GroupChat panel in Wave 3 after concurrent UI handoff |
| `B-05` | `hermes_parity_replacement` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W3-Live` | Isolated live runtime hook verification |
| `B-06` | `hermes_parity_replacement` | `software_hermes` | `implemented` | `implemented` | 0 | `W3-UI` | Wait for other agent handoff on Markdown.tsx/Composer.tsx |
| `B-07` | `hermes_parity_replacement` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W3-Live` | Isolated live Settings->Providers browser check |
| `B-08` | `hermes_parity_replacement` | `software_hermes` | `integration_tested` | `unit_tested` | 0 | `W3-UI` | Add Composer fuzzy slash autocomplete after other agent handoff |
| `B-09` | `hermes_parity_replacement` | `software_hermes` | `unit_tested` | `implemented` | 0 | `W4-Pilot1` | Owner-approved live channel pilot (>=2 channels) |
| `B-10` | `hermes_parity_replacement` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W2-B2` | Isolated dry-run on copied state fixture |
| `B-11` | `multiuser_functionality` | `software_hermes` | `implemented` | `designed` | 0 | `Concurrent-Agent` | Await explicit handoff confirming concurrent multiuser work is ready |
| `B-12` | `hermes_parity_replacement` | `software_hermes` | `integration_tested` | `unit_tested` | 0 | `W3-UI` | Live post-reload responsive browser check across 390/412/1024/1440px in light & dark modes |
| `C-01` | `personal_assistant_life_automation` | `software_hermes` | `integration_tested` | `implemented` | 0 | `W4-Pilot2` | Owner-approved live Mail Steward filing & undo pilot |
| `C-02` | `personal_assistant_life_automation` | `software_hermes` | `integration_tested` | `unit_tested` | 0 | `W2-C` | Owner-approved live Apple PIM & TCC Pilot 2 |
| `C-03` | `personal_assistant_life_automation` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W2-C` | Isolated live Gateway turn-to-SQLite qualification in Wave 3 |
| `C-04` | `personal_assistant_life_automation` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W2-C` | Isolated live Gateway turn-to-SQLite qualification in Wave 3 |
| `C-05` | `personal_assistant_life_automation` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W2-C` | Isolated live Gateway turn-to-SQLite qualification in Wave 3 |
| `C-06` | `personal_assistant_life_automation` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W2-C` | Isolated live IntakeScheduler & local triage qualification in Wave 3 |
| `C-07` | `personal_assistant_life_automation` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W2-C` | Isolated live daily/weekly briefing generation check in Wave 3 |
| `C-08` | `personal_assistant_life_automation` | `software_hermes` | `unit_tested` | `implemented` | 0 | `W2-C` | Back declarative business tools with real handlers |
| `C-09` | `personal_assistant_life_automation` | `software_hermes` | `integration_tested` | `unit_tested` | 0 | `W4-Pilot1` | Multi-day accountability & physical iPhone continuity trial |
| `D-01` | `autonomous_intelligence` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W2-D` | Isolated live multi-source knowledge retrieval check in Wave 3 |
| `D-02` | `autonomous_intelligence` | `software_hermes` | `integration_tested` | `unit_tested` | 0 | `W4-Pilot3` | Owner-approved live YouTube playlist ingest & cleanup Pilot 3 |
| `D-03` | `autonomous_intelligence` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W2-D` | Isolated E2E turn-to-proposal verification |
| `D-04` | `autonomous_intelligence` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W2-D` | Isolated live AutoDream skill-synthesis & probe trial in Wave 3 |
| `D-05` | `autonomous_intelligence` | `software_hermes` | `live_verified` | `integration_tested` | 1 | `W2-D` | Isolated live worktree self-improvement dry-run receipt in Wave 3 |
| `D-06` | `autonomous_intelligence` | `software_hermes` | `live_verified` | `integration_tested` | 2 | `W3-Live` | 27-task installed battery & multi-day unattended workday soak |
| `D-07` | `creative_engineering_benchmarks` | `software_hermes` | `integration_tested` | `integration_tested` | 1 | `W2-IGNITION` | Run --extended-duration --verify-skill-context benchmark in Wave 3 and resolve v2 regression |
| `E-01` | `physical_droid_robotics` | `physical_droid` | `integration_tested` | `implemented` | 0 | `W4-Pilot4` | 30-min live room Apple AEC full-duplex + barge-in bench proof (Pilot 4) |
| `E-02` | `physical_droid_robotics` | `physical_droid` | `live_verified` | `integration_tested` | 1 | `W2-E` | Physical JP01 UART + LED ring + E-Stop HIL bench proof (Pilot 4) |
| `E-03` | `physical_droid_robotics` | `physical_droid` | `integration_tested` | `implemented` | 0 | `W4-Pilot4` | Physical Elgato Stream Deck USB HID bench receipt (Pilot 4) |
| `E-04` | `physical_droid_robotics` | `physical_droid` | `live_verified` | `integration_tested` | 1 | `W2-E` | Physical webcam/PTZ & <250ms E-Stop HIL proof (Pilot 4) |
| `E-05` | `physical_droid_robotics` | `physical_droid` | `integration_tested` | `unit_tested` | 0 | `W4-Pilot4` | Live VRM lip-sync & opt-in USGS browser verification (Pilot 4) |
| `M-01` | `ignition_website` | `public_distribution` | `integration_tested` | `integration_tested` | 0 | `W2-IGNITION` | Owner visual acceptance of all 4 previews before any publish |
| `M-02` | `github_brand_redesign` | `public_distribution` | `integration_tested` | `integration_tested` | 0 | `W2-IGNITION` | Owner review of GitHub brand/README, marketing claims alignment, and 4-tier provenance display |
| `M-03` | `original_vision_recovery` | `software_hermes` | `integration_tested` | `unit_tested` | 0 | `Governance` | Complete 7-day owner-approved software-only Hermes replacement trial |

## 5. Project Presence — 27-Check Additive Acceptance Ledger

> **Source:** `docs/project-presence/presence_checks.json` (tracked separately; does NOT alter or inflate A–E / M / `software_hermes` scores).
> **Totals:** 27 checks (20 mapped to `A-05, A-09, A-11, B-01, B-02, B-05, C-09, E-01, E-04`; 7 unmapped Fitness/pose feasibility checks) — **PASS:** 3, **PARTIAL:** 4, **FAIL:** 0, **NOT_RUN:** 20.

| Phase | Total | PASS | PARTIAL | FAIL | NOT_RUN | Mapped | Unmapped |
|---|---:|---:|---:|---:|---:|---:|---:|
| **Phase 0** | 7 | 3 | 4 | 0 | 0 | 7 | 0 |
| **Phase 1** | 8 | 0 | 0 | 0 | 8 | 8 | 0 |
| **Phase 2** | 4 | 0 | 0 | 0 | 4 | 0 | 4 |
| **Phase 3** | 6 | 0 | 0 | 0 | 6 | 3 | 3 |
| **Phase 4** | 2 | 0 | 0 | 0 | 2 | 2 | 0 |
