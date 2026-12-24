# Core Agent Fundamentals, Hermes Parity & Self-Management — Engineering Report

**Repository:** `~/GitHub/JaegerAI` (branch `0.0.9-dev`)  
**Hermes Reference Baseline Inspected (READ-ONLY):** `/Applications/Hermes Agent.app/Contents/Resources/agent-payload/hermes-agent/` (`v1.1.0`, commit `064c0c9df2`, Desktop distribution; `~/.hermes/` left untouched)  
**Last Updated:** 2026-12-24  
**Production Safety Compliance:** The live production Jaeger Gateway (`:33418`), installed macOS app, live `~/.jaeger/` configuration, and `/Applications/Hermes Agent.app` were **NOT** restarted, replaced, or mutated. Every fix was verified in isolated temporary SQLite WAL state and ephemeral `TestServer` instances.

---

## 1. Baseline Research & Existing Work Audit

### 1.1 Hermes Agent `v1.1.0` (`064c0c9df2`) 12-Domain Capability Inventory
An exhaustive read-only source audit of `/Applications/Hermes Agent.app/Contents/Resources/agent-payload/hermes-agent/` established the true Hermes baseline (rather than UI labels or doc assumptions):
- **CLI & Slash Commands:** 66 CLI subcommand modules under `hermes_cli/` and 82 unified slash commands (`hermes_cli/commands.py`).
- **System Prompt & Self-Awareness:** `agent/prompt_builder.py` + `agent/system_prompt.py:521-545` keep the core prefix static for prompt caching while `_timestamp_line()` injects live `Model`, `Provider`, `Session ID`, and local timestamp at the volatile tail.
- **Configuration Management:** `hermes_cli/config*.py` manages `~/.hermes/config.yaml` with `config_effective.py` provenance and corrupt-YAML backups (`config_backups.py`). **Key finding:** Hermes has **no native `config` or `self_inspect` model-callable tool** (`write_file`/`patch` explicitly block edits to `config.yaml`; only `set_theme` is a native tool, while general config requires shelling out via `terminal("hermes config ...")`).
- **Native Tools:** 58 model-callable tools (53 registered in `tools/registry.py` + `tool_search`/`tool_describe`/`tool_call` in `tools/deferral.py` + conditional `message_agent`/`video_read`).
- **Desktop/Web UI Sync:** `tui_gateway/change_watcher.py` polls file hashes and broadcasts `*.changed` notifications.
- **Models & Providers:** 38 provider plugins (`agent/provider_registry.py`), OAuth/API pools, `fallback_cooldown.py`, `usage_gauges.py`, and `/model --runtime` (session) vs persistent `/model`.
- **Memory & Skills:** Bounded `MEMORY.md`/`USER.md` (`tools/memory_tool.py`), SQLite FTS5 `state.db` (`session_search`), `skills_list`/`skill_view`/`skill_manage`. Core `state.db` has no built-in vector/semantic store or cascading provenance forget without external `MemoryProvider` plugins.
- **Subagents, Scheduling & Security:** `delegate_task` (with `resume` and worktrees), `cron/scheduler.py` + `missed_runs.py` + `prompt_scan.py` (no core scheduler `quiet_hours` window), and `approval/gate.py` + `approval/floors.py` + `config_secret_refs.py`.

### 1.2 Investigation of Pre-Existing Jaeger Settings Work & Legacy References
- Inspected pre-existing working-tree work in `tools_core_chat.py`, `settings_control_service.py`, `turn_runner.py`, `turn_context_builder.py`, `canonical.py`, `client_controls.py`, `toolsets.py`, `preflight.py`, `test_conversational_settings.py`, and `dev/benchmark/core_agent_parity/`.
- Checked legacy `settings_get` / `settings_set` references across the entire codebase:
  - `settings_set` remains preserved in `jaeger_authority/canonical.py` (`OWNER_MANAGEMENT_TOOL_IDS`) alongside `jaeger_settings_update` and `jaeger_settings_inspect` so legacy policy rules remain backwards-compatible.
  - `authorized_settings_get` in `routes_tools_skills.py` serves `/v1/authorized/settings` (HTTP route handler, not an obsolete chat tool).
  - Canonical conversational tools are `jaeger_settings_inspect` (`read_only=True`) and `jaeger_settings_update` (`read_only=False`).

---

## 2. Prioritized Gap Analysis & All Defects Fixed (`P0` → `P3`)

| Priority | Phase / Domain | Defect / Gap Discovered in Jaeger Source Audit | Root Cause & Implemented Fix |
| --- | --- | --- | --- |
| **P0** | Phase 1 (Self-Awareness) | Upstream provider `served_model` was dropped during `AgentLoop` execution, so `provider_confirmed` could never reflect true upstream model confirmation | `_TurnState.record_usage()` in `packages/jaeger-loop/src/jaeger_loop/turn.py` now captures `resp_obj.get("served_model")` and returns `served_model`, `served_models`, and `provider_confirmed` from `finish()`. `JevRoutedModel` (`router.py`) and `_GovernorGuardedModel` (`subagent_loop_builder.py`) now expose `last_responder` and `last_attempts`. |
| **P0** | Phase 1 (Cache & Continuity) | `agent_bus_prompt_notice(rt)` sat inside `live_runtime_truth_block()` (invalidating prompt cache whenever peer bus count changed), and `_last_turn_execution` was lost on Gateway restart | Moved `agent_bus_prompt_notice(rt)` into `volatile_turn_tail()` (`turn_context_builder.py`) with defensive `_drain_state` handling, and persisted `last_turn_execution` atomically into SQLite `sessions.metadata_json` via `GatewayStore.patch_session_metadata()` (`store.py`, `turn_runner.py`). |
| **P0** | Phase 1/3 (Runtime Crash Fixes) | `_running_now_state()` and `inspect_capabilities()` called non-existent `rt.characters.active_character()`, `rt.skills.list_skills()`, and `rt.mcp.list_servers()`, and missed `base.profile(model_id).context_window` | Wired real `rt.identity.get()` + `rt.characters.get(active_char_id)`, real `discover_skills(rt)` (upgraded to also scan `workspace/.agents/skills/` with workspace-first sorting), real `rt.mcp.list_servers_health()`, real `spec.is_available()` unavailable-tool reporting, and `base.profile(model_id).context_window` (`settings_control_service.py`, `settings_capability_truth.py`, `memory_wiki_service.py`). |
| **P0** | Phase 2 (30-Category Settings) | Conversational settings only covered routing + 3 basic Nexus preference tabs (~20 of 30 required categories) and lacked revision-to-revision comparison (`section='compare'`) and setting provenance (`source`) | Built `settings_extended_domains.py` + `settings_capability_truth.py` + `settings_history_store.py` + `settings_mutations.py` covering all **30 Phase 2 categories**, `detect_setting_source` (`session_override` / `environment` / `saved_profile` / `default`), `compare_settings_revisions` (`revA..revB`), and aligned schema defaults with `HybridRoutingConfig`. |
| **P0** | Phase 4 (Session Override & Billing Safety) | `PUT /v1/models/selection` called `model_selector(model_id)` even when `session_id` was provided (overwriting global `primary`!), subscription fallbacks only checked `chatgpt:`/`codex:` (missing `grok:`, `claude:`, `agy-*:`, `xai-oauth:`), and `guard_local_model_port` did not unwrap `PreflightGuardedModel` | Isolated session-scoped `PUT /v1/models/selection` in `routes_nexus_v1.py`; added `is_included_subscription_model_id()` (all 12 subscription prefixes) & `is_metered_api_model_id()` in `turn_model_router.py`; unwrapped/rewrapped `PreflightGuardedModel` in `subagent_loop_builder.py` so local fallback legs always obey the 32 GB `ResourceGovernor`; added `vision`, `tools`, `structured_output`, and `prompt_caching` flags to `model_capabilities()` (`reasoning_effort.py`). |
| **P0** | Phase 10 (Live UI Sync & Unified History) | Conversational settings updates only published to in-process `rt.global_bus` (not forwarded to `/v1/rpc/ws` browser clients), and UI REST changes bypassed `SettingsHistoryStore` | Added typed `SettingsUpdatedPayload` + `gateway_event("settings.updated")` (`contracts/events.py`), mapped it in `canonical_ws_helpers.py`, added `SessionEventHub.active_sessions()` fan-out (`stream.py`), regenerated `jaeger-gateway-contract.generated.ts`, wired `frontend/nexus/src/gateway/{types,index}.ts` + `chat/controller.ts` to dispatch `nexus-settings-updated` and refresh routing/models live, and recorded UI REST mutations (`routes_models.py`, `routes_nexus_v1.py`, `routes_settings.py`) into `SettingsHistoryStore`. |
| **P0** | Phase 11 (Security & Non-Forgeable Approval) | Sensitive settings changes relied solely on an LLM-supplied boolean (`confirmed_sensitive=True`) and lacked an explicit `owner_local` check on external channel turns | Wired `_verify_human_approval_for_sensitive()` in `settings_mutations.py` to invoke out-of-band `rt._request_tool_approval` whenever attached (cannot be bypassed by LLM passing `confirmed_sensitive=True`), added `owner_local=False` `403` rejection, enforced `OWNER_MANAGEMENT_TOOL_IDS` + `requires_owner_context`, and verified `PolicyEngine` blocks direct `write_file`/`shell` tampering with `state_dir` config files. |
| **P1** | Phase 5 (Memory Quality & Scope) | `PersistentLearningStore.add()` inserted duplicate rows on repeated identical lessons; `memory.project_scope` (`'off'` / `'project_only'`) was not enforced in `memory_snapshot_block()` or `learned_lessons_block()`; `memory_forget` only deleted `facts` rows | Added normalized `(scope, subject, content)` deduplication in `PersistentLearningStore.add()` (`learning.py`); enforced `effective_project_memory_scope(rt)` across `memory_snapshot_block()` and `learned_lessons_block()`; extended `memory_list(explain_id=..., include_learning=...)` and cascading `memory_forget` (`learning:*`, `fact:*`, `wiki:*`, `mem_*`) via `MemoryTransparencyService`. |
| **P1** | Phase 7 (Subagent Continuation) | `resume_subagent` only existed on HTTP and dropped the completed worker's prior assignment, transcript, output summary, and isolated worktree path | Persisted worker `full_task`, `prior_transcript`, `final_summary`, and `workspace_path`/`worktree` in `subagent_delegator.py`, injected full context + preserved worktree on `resume_subagent`, and exposed `kind="resume"` on `message_subagent` (`tools_orchestration_schedule.py`). |
| **P1** | Phase 8 (Scheduler Honesty) | Zero-token script crons with `wake_on="nonempty"` or `"changed"` that exited nonzero with empty/unchanged output settled as `status="done", ok=True` | Fixed `run_script_scheduled_job()` (`scheduler_service.py`) so any nonzero exit without escalation settles as `status="failed", ok=False`, and added opt-in `metadata={"on_failure": "continue"}` in `schedule_repo.py` while keeping default fail-closed `stopped` semantics intact. |
| **P1** | Phase 9 (Self-Diagnostics) | `self_health` did not surface `subsystem_supervisor` degradation, active `provider_rests` cooldowns, open `routine_incidents`, or `recent_turn_failures` | Enriched `self_health()` in `health_restart_service.py` with `subsystems`, `provider_cooldowns`, `routine_incidents`, and `recent_turn_failures`. |
| **P2** | Gate 4 Modularity & Code Health | `turn_runner.py`, `turn_model_router.py`, `settings_control_service.py`, and `settings_extended_domains.py` needed clean modular boundaries below the `< 800 LOC` file ceiling and `<= 250 LOC` function ceiling | Decomposed settings cleanly into 5 focused `< 800 LOC` modules (`settings_history_store.py`, `settings_capability_truth.py`, `settings_mutations.py`, `settings_control_service.py`, `settings_extended_domains.py`) and extracted `turn_telemetry_warmup.py` and `turn_execution_settlement.py` with `0` `check_health.py` violations. |

---

## 3. Security & Permission Review (Phase 11 Audit)

1. **Zero Secret Exposure:** `is_secret_setting_key()` rejects any key matching `api_key`, `apikey`, `token`, `secret`, `password`, `passwd`, `credential`, `oauth`, `cookie`, or `private_key` with HTTP/status `403` before touching stores or revision logs (`remote_access.diagnostics_token_enabled` boolean toggle is explicitly allowlisted and never returns token contents).
2. **Non-Forgeable Out-of-Band Human Approval:** Raising `daily_cloud_budget_usd` or `autonomous_cloud_budget_usd`, disabling `jev_sensitive_local_only` / `privacy.local_first` / `privacy.raw_media_local_only`, relaxing `permissions.approval_mode` (e.g. toward `workspace_sandbox` or `full_access`), or enabling `microphone.enabled`, `camera.enabled`, `camera.continuous_perception`, `security.owner_autonomy`, `permissions.auto_review_enabled`, `remote_access.diagnostics_token_enabled`, or `remote_access.lan_read_only` triggers `_verify_human_approval_for_sensitive()`. It constructs a real `(ActionProposal(..., tier="external_effect"), PolicyVerdict(DecisionKind.REQUIRE_APPROVAL, ...))` pair and invokes `rt._request_tool_approval`, which `standing_grant_auto_approves` and `run_auto_review` never auto-approve—even in `FULL_ACCESS` mode—so an LLM passing `confirmed_sensitive=True` **cannot** bypass human approval.
3. **Actor, Ingress & Session-Pinning Isolation:** Both `jaeger_settings_inspect` and `jaeger_settings_update` are classified in `jaeger_authority.OWNER_MANAGEMENT_TOOL_IDS` and `requires_owner_context()`, hiding them from subagents, external rooms, and unauthenticated callers; `ACTIVE_RUN_CONTEXT["owner_local"] is False` hard-fails **both** `inspect_settings` and `apply_settings_change` with `403`, and active turns pin `session_id` to `ACTIVE_RUN_CONTEXT["session_id"]` (rejecting cross-session overrides with `403`).
4. **Direct File-Tampering Defense:** `PolicyEngine` denies direct `write_file` / `shell` redirection writes targeting `~/.jaeger/model_routing.json` outside the workspace sandbox.
5. **Billing & Privacy Fail-Closed Boundaries:** Included OAuth/CLI subscriptions and local models never silently fall back to paid metered API keys, and `local_only` sessions / high-confidence secret payloads fail closed rather than egressing to cloud models.

---

## 4. Permanent Conversational & Runtime Acceptance Suite (`dev/benchmark/core_agent_parity/`)

All 4 suite modules stay strictly `<= 400 LOC` and execute in `< 10s` against isolated `tmp_path` SQLite WAL databases and ephemeral `TestServer` sockets (`35` parity tests total):
- `dev/benchmark/core_agent_parity/test_core_agent_parity.py` (400 LOC) — 26 unit & routing acceptance tests across all 21 required Phase 1/2 prompts, model lineage, conflict detection, capability truth, E-Stop limitations, and QA regression guards.
- `dev/benchmark/core_agent_parity/e2e_harness.py` (343 LOC) — Isolated full-stack `AgentLoop` + `ToolRegistry` + `DomainToolsetRouter` + real `GatewayStore` (`AwakeRepository`), `IdentityStore`, `ModuleToggleRegistry`, `InitiativeEngine`, `AuthorizedGrantStore`, `OwnerPermissionAllowlist`, `SqliteStateMemory`, and `PersistentLearningStore` harness.
- `dev/benchmark/core_agent_parity/test_e2e_conversational_parity.py` (338 LOC) — Real multi-step `AgentLoop` execution of all 12 Phase 1 self-awareness conversations (with `served_model` confirmation + restart survival), all 12 Phase 2 conversational settings flows across all 30 categories (`revA..revB` compare + env-override provenance + rollback), Phase 3 `.agents/skills` + MCP + unavailable-tool audit, Phase 4 `TestServer` `PUT /v1/models/selection` session isolation + billing guard, and Phase 5 learning dedup + `project_memory_scope` (`project_only`/`off`) + provenance `explain_id` + cascading `memory_forget`.
- `dev/benchmark/core_agent_parity/test_e2e_runtime_autonomy_ws_parity.py` (398 LOC) — Real `TurnMailbox` mid-turn steering & abort + `CancelScope` hard-stop + `TurnVerificationReceipt` & `verify_workspace_completion` false-completion blocking (Phase 6), supervised git-worktree `SubagentOrchestrator` `message_subagent(kind='resume')` with detached handoff verification (Phase 7), zero-token script nonzero failure settlement + `on_failure='continue'` (Phase 8), enriched `self_health` (Phase 9), live `/v1/rpc/ws` `settings.updated` WebSocket push (Phase 10), non-forgeable `(ActionProposal, PolicyVerdict)` human approval even in `FULL_ACCESS` mode + `owner_local=False` `403` on read/write + active-turn session pinning `403` + `PolicyEngine` config-tampering block (Phase 11), and real runtime store round-trips + partial UI REST diff verification.

---

## 5. Remaining Owner Decisions & Safe Deployment / Rollback Instructions

### Remaining Owner-Gated Verification Steps
1. **Live Production Gateway Reload (`:33418`):** Per Section 1 rules, the running production Gateway (`pid=893`) was left untouched. Once you approve deploying `0.0.9-dev` onto the live daemon, reload it so the running process picks up the new `settings.updated` WS event, 30-category settings tools, `.agents/skills` discovery, and Nexus frontend bundle.
2. **Live Physical iPhone & Multi-Provider OAuth Soak:** After reloading the live Gateway, run a quick physical iPhone check (session model switch + group chat turn) and live subscription failover check.

### Deployment Instructions (When Ready)
```bash
cd ~/GitHub/JaegerAI
./jaeger verify
./jaeger verify frontend
# Build Nexus WebUI into ~/.cache/jaeger/web and gracefully reload live Gateway:
./jaeger update
./jaeger doctor
```

### Rollback Instructions
- **Runtime configuration rollback (no restart needed):** Ask Jaeger `"Restore my previous configuration"` (invokes `jaeger_settings_update(action="rollback")`) or target any specific `cfg_*` revision from `jaeger_settings_inspect(section="history")`.
- **Source & deployment rollback:** `git revert <commit-sha>` on `0.0.9-dev` followed by `./jaeger update` cleanly restores the prior Gateway code and cached WebUI bundle while keeping all SQLite WAL databases intact (`settings_history.sqlite3` and `sessions.metadata_json` patches are 100% additive and backwards-compatible).
