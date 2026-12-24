# JaegerAI — Original Vision Recovery & Hermes Replacement Progress Dashboard

> Canonical in-repo mirror of the Vision Recovery progress ledger (updated across sessions).
> **Acceptance bar:** Every category (A–E) must individually exceed **80.0%** in both Implementation and Operational Readiness with reproducible evidence.

## Readiness Scorecard (2026-12-24 · Post-Phase 4 Wave 1)

| Category | Reqs | Baseline Impl | Post-Wave 1 Impl | Baseline Ops | Post-Wave 1 Ops | Status |
|---|---:|---:|---:|---:|---:|---|
| **A. Core AI Agent & Engineering** | 13 | 77.05% | **78.60%** | 70.45% | **70.45%** | Wave 2 next |
| **B. Complete Hermes Replacement** | 29 (12 areas) | 57.43% | **63.28%** | 49.28% | **54.48%** | Wave 2 next |
| **C. Personal Assistant & Life Automation** | 13 | 53.85% | **65.38%** | 36.54% | **45.77%** | Wave 2 next |
| **D. Autonomous Intelligence & Self-Improvement** | 13 | 61.15% | **66.54%** | 47.69% | **51.92%** | Wave 2 next |
| **E. Physical Droid, Perception & Personality** | 15 | 66.00% | **69.00%** (SW) | 39.00% | **40.00%** (0% phys HW) | Wave 2 + HIL next |

## Phase 4 Wave 1 Delivered
- **4A/B:** `projects_repo.py` + `routes_projects.py`, `settings_providers.py` (Settings → Providers HTTP 200), expanded `slash_commands.py` + honest phone RPC dispatch, live `PluginRuntime.dispatch_hook()` wiring in `tool_dispatcher.py` + `scheduler_service.py` + `serve_launcher.py`.
- **4C:** Standalone `packages/jaeger-finance`, `packages/jaeger-shopping`, `packages/jaeger-travel` (SQLite WAL, fail-closed `AUTO_SPEND`/`AUTO_PURCHASE`/`AUTO_BOOKING = False`).
- **4D:** `CapabilityGapDetector`, `RecurringWorkflowMiner`, `UnifiedKnowledgeFacade`, fail-closed `routes_youtube_kb.py`.
- **4E:** `LEDRingDriver`, `SerialTransportPort`, `KokoroTTSAdapter` + `WakeTriggerAdapter` in `jaeger-droid/real_duplex_adapter.py`, opt-in `LiveUSGSSeismicProvider` in `jaeger-worldview`.
