# JaegerAI 0.1.0-rc.1 — Release Candidate Qualification Ledger

**Date:** 2026-12-30  
**Version:** `0.1.0` (`0.1.0-rc.1` Release Candidate)  
**Branch:** `master` (single authoritative consolidated codebase; stale `.worktrees/*` retired)

---

## 1. Priority 0 — Release Blocker Closure

| Blocker | Resolution & Evidence | Status |
|---|---|---|
| **Code consolidation** | Audited all 63 modified/untracked files in `.worktrees/ares-group-fix`, `.worktrees/evidence-gate`, and all 24 local branches via 3-way merge analysis. Ported Ares's `CheckBinding` execution-receipt slice (`check_binding.py`, `task_evidence.py`, `turn.py`, `verification_receipt.py`, `delegation.py`, `orchestrator.py`) onto `master` without regressing Nexus UI or unified agent registry, and pruned `.worktrees/`. | **PASS** |
| **Conversation continuity** | Verified deterministic startup selection, `New Chat`, `/fresh` (`Fresh session` clearing provider carryover while preserving active task, history, checkpoints, and selected model), `Continue with checkpoint`, and archive/retirement non-resurrection (`test_chat_session_continuity.py`, `test_chat_context.py`, `test_restart_auto_resume.py`). | **PASS** |
| **Group chat reliability & Universal Conversation Manager** | Replaced fixed Ares-first ordering with Gateway-level `ConversationManager` (`group_conversation_manager.py`, `group_settings.py`, `group_agent_context.py`, `group_parallel_modes.py`): 10 interchangeable modes (`natural` ⭐, `casual`, `round_robin`, `independent`, `debate`, `consensus`, `collaboration`, `lead_reviewer`, `mention_only`, `custom`), conversational mode/leader/pause/mute/stop switching, 7-signal fair speaker selection (zero permanent Ares first-speaker bias across 100 neutral starters), perspective-transformed independent history & private `SpecialistMemoryStore` isolation, per-agent model & tool-scope enforcement, natural silence (`[PASS]`), lightweight reactions (`[REACT:emoji]`), repetitive-reply suppression, Nexus `GROUP SETTINGS` drawer + multi-agent typing strip + reply-to threads, and `10/10` behavioral acceptance tests (`test_intelligent_group_chat_acceptance.py`, `test_core_groups_api.py`). | **PASS** |
| **Agent execution reliability** | Enforced out-of-band `CheckBinding` git-revision + diff-digest + `edit_epoch` receipt verification in `SubagentOrchestrator` and `DelegationResult` (`test_bound_pytest_execution`, `test_coding_trust_loop.py`), plus atomic generation-fenced approval closure (`approval_coordinator.py`), rejecting narrative claims, `echo pytest` / `--collect-only`, wrong-worker receipts, and post-test file edits. | **PASS** |
| **Full regression testing** | Executed `./jaeger verify ci` — **ALL 5 GATES PASSED**: Stage-0 gates (`0` regressions), monolithic isolated pytest (`4,535 passed, 0 failed`), Kokoro/voice contracts (`131 passed, 0 failed`), `jaeger-browser` (`3/3`) & `@jaeger/design-tokens` (`26/26`), portable Core wheel clean-venv smoke test, Nexus clean `npm ci` + unit/boundary suite (`518/518` active tests) + Vite production build, and zero-runtime-junk check (`check_repo_hygiene` `0` findings). | **PASS** |

---

## 2. Priority 1 — Product Reliability Verification

- **Execution receipts before claiming success:** Verified via `CheckBinding` + `TurnVerificationReceipt` (`edit_epoch` tracking).
- **Fast stall & error detection:** `TurnLivenessWatchdog` (`AwakeIdleMeter` + `MODEL_IDLE_LIMIT_S = 90.0s` model-idle cap) aborts hung model sockets without waiting 600s and ignores macOS sleep intervals.
- **Reliable interruption & cancellation:** Verified immediate hard-stop after tool batch (`test_hard_stop_after_tool_batch_never_calls_model_again`).
- **Automatic context compaction & Continue with Checkpoint:** Verified in `ChatTabs.tsx` (`Continue with checkpoint` + `Fresh session`) and `jaeger-loop` compaction middleware.
- **Progress-based execution limits:** `TaskConvergenceController` + `turn_harness.py` track verified progress vs non-progress loops up to high safety backstop (`400` tool calls).
- **Isolated coding workspaces:** `WorktreePool` (`/v1/system/worktrees`) + subagent folder jailing (`subagent_loop_builder.py`) prevent concurrent worker overwrites while honoring direct owner orders in main chat.
- **Strict model selection (zero silent fallback):** Enforced `selection_is_exact` with `allow_local_fallback=False` and `allow_provider_failover=False` across `turn_runner.py`, `group_turn_runner.py`, and `subagent_loop_builder.py` (`test_worker_model_exact_cloud_override_disables_silent_local_fallback`).
- **Peer handoff coordination (`@ares` / `alpha`):** Fixed `grokbot_bot_messaging.py` (`@ares` / `ares` / `jaeger` -> `chief`) and `channel_agent_repo.py` primary inbox alias matching (`test_agent_bus_and_bot_messaging_resolve_ares_primary_aliases`).

---

## 3. Priority 2 — External Public Distribution Checklist (Post-RC.1 Owner Sign-Off)

These external hardware/account steps remain intentionally gated on owner credentials & secondary devices prior to public external distribution:
1. **Apple Developer ID Signing & Notarization:** Run `scripts/setup-macos-signing.py` & `scripts/build-macos-release.py` with active Developer ID Application certificate and Apple Notary credentials.
2. **Clean Secondary Mac Trial:** Run novice Finder install & first-run onboarding on secondary MacBook (`docs/pilots/05_clean_mac_distribution.md`).
3. **Cellular / External Network iPhone Soak:** Validate multi-day Wi-Fi + cellular roaming on physical iPhone Duo (`docs/pilots/01_iphone_and_messaging.md`).
