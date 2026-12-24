# JaegerAI — Master Requirements & Objective Readiness Dashboard

> **Auto-generated from** `docs/requirements/master_registry.json` via `scripts/score_readiness.py` (`2026-12-24T22:05:00Z`).
> **Acceptance Bar:** Every core category (A–E) must independently exceed **80.0%** in both Implementation and Operational Readiness with reproducible evidence.

## 1. Core Category Readiness (A–E + M)

| Category | Reqs | Implementation % | Operational Readiness % | >80% Both Gate |
|---|---:|---:|---:|---|
| **A. Core AI Agent & Engineering** | 10 | **74.80%** | **67.90%** | OPEN |
| **B. Complete Hermes Replacement** | 11 | **54.60%** | **36.80%** | OPEN |
| **C. Personal Assistant & Life Automation** | 9 | **60.70%** | **43.30%** | OPEN |
| **D. Autonomous Intelligence & Self-Improvement** | 7 | **67.00%** | **50.50%** | OPEN |
| **E. Physical Droid, Perception & Personality** | 5 | **70.00%** | **38.00%** | OPEN |
| **M. IGNITION Website, Provenance & Brand** | 3 | **65.50%** | **65.50%** | OPEN |

## 2. Separate Qualification Tracks (Amendment F)

| Qualification Track | Reqs | Implementation % | Operational Readiness % | >80% Gate |
|---|---:|---:|---:|---|
| **Physical Droid & Embodiment Readiness** (`physical_droid`) | 5 | **70.00%** | **38.00%** | OPEN |
| **Public Installation, Brand & Distribution Readiness** (`public_distribution`) | 3 | **70.00%** | **66.25%** | OPEN |
| **Jaeger Software & Hermes Replacement Readiness** (`software_hermes`) | 37 | **63.48%** | **50.24%** | OPEN |

## 3. Active Unfinished Requirements Carry-Forward Ledger

| ID | Initiative | Track | Impl | Ops | Workstream | Top Remaining Blocker |
|---|---|---|---|---|---|---|
| `A-02` | `core_agent_fundamentals` | `software_hermes` | `live_verified` | `integration_tested` | `W2-A/B1` | Multi-day OAuth refresh soak |
| `A-03` | `core_agent_fundamentals` | `software_hermes` | `live_verified` | `integration_tested` | `Core` | Sustained 32 GB local-model pressure soak |
| `A-04` | `core_agent_fundamentals` | `software_hermes` | `live_verified` | `live_verified` | `Core` | Eliminate remaining ruff=1 slips in pre-settlement gate |
| `A-05` | `core_agent_fundamentals` | `software_hermes` | `implemented` | `implemented` | `W2-A/B1` | Implement computer_use.py and multi_domain_browser.py |
| `A-06` | `core_agent_fundamentals` | `software_hermes` | `integration_tested` | `unit_tested` | `W3-Live` | Live research reliability battery receipt |
| `A-07` | `core_agent_fundamentals` | `software_hermes` | `integration_tested` | `integration_tested` | `W2-A/B1` | Core reliability contract E2E |
| `A-08` | `core_agent_fundamentals` | `software_hermes` | `live_verified` | `live_verified` | `Core` | Hard-kill cold-boot recovery proof |
| `A-09` | `conversational_self_management` | `software_hermes` | `integration_tested` | `integration_tested` | `W2-A/B1` | Verify selected skills enter model context automatically |
| `A-10` | `public_release_qualification` | `public_distribution` | `integration_tested` | `implemented` | `W4-Pilot5` | Developer ID notarization |
| `B-01` | `hermes_parity_replacement` | `software_hermes` | `integration_tested` | `integration_tested` | `Core` | Close remaining 140 unverified API doors |
| `B-02` | `hermes_parity_replacement` | `software_hermes` | `integration_tested` | `designed` | `W4-Pilot1` | Physical iPhone Wi-Fi<->cellular owner pilot |
| `B-03` | `hermes_parity_replacement` | `software_hermes` | `integration_tested` | `unit_tested` | `W3-UI` | Nexus UI sidebar/menu wiring in Wave 3 |
| `B-04` | `hermes_parity_replacement` | `software_hermes` | `implemented` | `designed` | `W2-B2` | Build routes_groups_core.py in Wave 2 |
| `B-05` | `hermes_parity_replacement` | `software_hermes` | `integration_tested` | `unit_tested` | `W3-Live` | Isolated live runtime hook verification |
| `B-06` | `hermes_parity_replacement` | `software_hermes` | `implemented` | `implemented` | `W3-UI` | Wait for other agent handoff on Markdown.tsx/Composer.tsx |
| `B-07` | `hermes_parity_replacement` | `software_hermes` | `integration_tested` | `unit_tested` | `W3-Live` | Isolated live Settings->Providers browser check |
| `B-08` | `hermes_parity_replacement` | `software_hermes` | `integration_tested` | `unit_tested` | `W3-UI` | Add Composer fuzzy slash autocomplete after other agent handoff |
| `B-09` | `hermes_parity_replacement` | `software_hermes` | `unit_tested` | `implemented` | `W4-Pilot1` | Owner-approved live channel pilot (>=2 channels) |
| `B-10` | `hermes_parity_replacement` | `software_hermes` | `designed` | `missing` | `W2-B2` | Build hermes_importer.py & portable_backup.py in Wave 2 |
| `B-11` | `multiuser_functionality` | `software_hermes` | `implemented` | `designed` | `Concurrent-Agent` | Await explicit handoff confirming concurrent multiuser work is ready |
| `C-01` | `personal_assistant_life_automation` | `software_hermes` | `integration_tested` | `implemented` | `W4-Pilot2` | Owner-approved live Mail Steward filing & undo pilot |
| `C-02` | `personal_assistant_life_automation` | `software_hermes` | `integration_tested` | `unit_tested` | `W2-C` | Wire media_pim.py into tools_apple_pim.py |
| `C-03` | `personal_assistant_life_automation` | `software_hermes` | `unit_tested` | `implemented` | `W2-C` | Wire Gateway routes & conversational tools in Wave 2 |
| `C-04` | `personal_assistant_life_automation` | `software_hermes` | `unit_tested` | `implemented` | `W2-C` | Wire Gateway routes & conversational tools in Wave 2 |
| `C-05` | `personal_assistant_life_automation` | `software_hermes` | `unit_tested` | `implemented` | `W2-C` | Wire Gateway routes & conversational tools in Wave 2 |
| `C-06` | `personal_assistant_life_automation` | `software_hermes` | `integration_tested` | `implemented` | `W2-C` | Wire IntakeScheduler runtime controller + intake_search/commitments_list tools in Wave 2 |
| `C-07` | `personal_assistant_life_automation` | `software_hermes` | `implemented` | `implemented` | `W2-C` | Build life_briefing aggregator in Wave 2 |
| `C-08` | `personal_assistant_life_automation` | `software_hermes` | `unit_tested` | `implemented` | `W2-C` | Back declarative business tools with real handlers |
| `C-09` | `personal_assistant_life_automation` | `software_hermes` | `integration_tested` | `unit_tested` | `W4-Pilot1` | Multi-day accountability & physical iPhone continuity trial |
| `D-01` | `autonomous_intelligence` | `software_hermes` | `integration_tested` | `unit_tested` | `W2-D` | Register knowledge_search agent tool in Wave 2 |
| `D-02` | `autonomous_intelligence` | `software_hermes` | `integration_tested` | `unit_tested` | `W4-Pilot3` | Owner-approved live YouTube playlist ingest & cleanup pilot |
| `D-03` | `autonomous_intelligence` | `software_hermes` | `unit_tested` | `implemented` | `W2-D` | Isolated E2E turn-to-proposal verification |
| `D-04` | `autonomous_intelligence` | `software_hermes` | `integration_tested` | `unit_tested` | `W2-D` | Wire mandatory skill_sandbox_probe gate into AutoDreamEngine in Wave 2 |
| `D-05` | `autonomous_intelligence` | `software_hermes` | `implemented` | `designed` | `W2-D` | Build SelfImprovementPipeline & RoadmapPlanner in Wave 2 with strict non-escalation guards |
| `D-06` | `autonomous_intelligence` | `software_hermes` | `live_verified` | `integration_tested` | `W3-Live` | 27-task installed battery & multi-day unattended workday soak |
| `D-07` | `creative_engineering_benchmarks` | `software_hermes` | `live_verified` | `integration_tested` | `W2-IGNITION` | Fix timeout 0-tool-calls telemetry bug |
| `E-01` | `physical_droid_robotics` | `physical_droid` | `integration_tested` | `implemented` | `W4-Pilot4` | 30-min live room Apple AEC full-duplex + barge-in bench proof |
| `E-02` | `physical_droid_robotics` | `physical_droid` | `integration_tested` | `designed` | `W2-E` | Wire optional drivers bridge in Wave 2 |
| `E-03` | `physical_droid_robotics` | `physical_droid` | `integration_tested` | `implemented` | `W4-Pilot4` | Physical Elgato Stream Deck USB HID bench receipt |
| `E-04` | `physical_droid_robotics` | `physical_droid` | `integration_tested` | `implemented` | `W2-E` | Build vision_spatial_bridge.py & all-path privacy capture audit in Wave 2 |
| `E-05` | `physical_droid_robotics` | `physical_droid` | `integration_tested` | `unit_tested` | `W4-Pilot4` | Live VRM lip-sync & opt-in USGS browser verification |
| `M-01` | `ignition_website` | `public_distribution` | `integration_tested` | `integration_tested` | `W2-IGNITION` | Build 3 standalone preview modes (Intelligence/Mechanical/Presence) |
| `M-02` | `github_brand_redesign` | `public_distribution` | `integration_tested` | `integration_tested` | `W2-IGNITION` | Verify all 14 receipts against artifact snapshots & 4 explicit attribution classes |
| `M-03` | `original_vision_recovery` | `software_hermes` | `unit_tested` | `unit_tested` | `Governance` | Complete 7-day owner-approved software-only Hermes replacement trial |
