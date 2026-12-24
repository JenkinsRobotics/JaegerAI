# Core Agent Fundamentals & Hermes Parity Acceptance Suite

Permanent, repeatable acceptance suite verifying JaegerAI's core agent
fundamentals (Phases 1–11) in isolated temporary SQLite WAL state with real
`AgentLoop` tool execution and ephemeral `TestServer` WebSocket `/v1/rpc/ws`
transport (zero production Gateway mutation, zero unapproved cloud charges).

## Run

```bash
cd ~/GitHub/JaegerAI
PYTHONDONTWRITEBYTECODE=1 ~/.jaeger/venv/bin/pytest dev/benchmark/core_agent_parity -v
```

For fast isolated skill-scan runs (~8s when skipping `$HOME/.agents/skills`):

```bash
JAEGER_SHARED_SKILLS_DIR=/tmp/jaeger_empty_shared_skills \
  PYTHONDONTWRITEBYTECODE=1 ~/.jaeger/venv/bin/pytest dev/benchmark/core_agent_parity -v
```

## Modules & Phase Coverage

- `test_core_agent_parity.py` — Deterministic `<1 ms` `DomainToolsetRouter`
  verification across 21 required Phase 1/2 prompts, 9-way model lineage,
  conflict detection, capability introspection, E-Stop limitations, and QA
  type/bounds/rollback regression guards.
- `e2e_harness.py` — Shared isolated `GatewayStore` + `SqliteStateMemory` +
  `PersistentLearningStore` + `HybridRoutingStore` + `ToolRegistry` +
  `AgentLoop` (`max_active_tools=24`) harness.
- `test_e2e_conversational_parity.py` — End-to-end `AgentLoop` execution for:
  - **Phase 1 (Self-Awareness):** All 12 conversational questions, upstream
    `served_model` confirmation, prompt-cache prefix invariance, and SQLite
    restart survival.
  - **Phase 2 (Conversational Settings):** All 30 settings categories, all 12
    conversational modification/inspection scenarios, `JAEGER_*` environment
    override provenance, `revA..revB` revision comparison, and verified
    rollback.
  - **Phase 3 (Capabilities):** Real `.agents/skills` discovery, unavailable
    tool reason reporting, live vs degraded MCP health, and dry-run hardware
    reporting.
  - **Phase 4 (Models & Billing):** Per-model capability flags (`vision`,
    `tools`, `structured_output`, `prompt_caching`), subscription/local
    zero-metered-leak guards, and `TestServer` `PUT /v1/models/selection`
    session isolation + unified UI->chat rollback.
  - **Phase 5 (Memory):** `PersistentLearningStore` deduplication,
    `memory.project_scope` (`default` / `project_only` / `off`) prompt
    enforcement, `memory_list(explain_id=...)` provenance, and cascading
    `memory_forget` across disk reopen.
- `test_e2e_runtime_autonomy_ws_parity.py` — End-to-end runtime verification:
  - **Phase 6 (Task Execution):** `TurnMailbox` mid-turn steering & abort,
    `CancelScope` immediate hard-stop, `TurnVerificationReceipt` unverified-edit
    tracking, and `verify_workspace_completion` missing-artifact rejection.
  - **Phase 7 (Multi-Agent):** Real `SubagentOrchestrator` delegation and
    stateful `message_subagent(kind='resume')` preserving prior assignment,
    execution trace, output summary, and workspace path.
  - **Phase 8 (Scheduler):** Zero-token script nonzero exit failure settlement
    under `wake_on='nonempty'` plus default fail-closed stop vs opt-in
    `metadata={'on_failure': 'continue'}`.
  - **Phase 9 (Self-Diagnostics):** `self_health` reporting degraded
    subsystems, active provider cooldowns, open routine incidents, and recent
    turn failures.
  - **Phase 10 (Live UI Sync):** Ephemeral `TestServer` `/v1/rpc/ws` client
    receiving live `settings.updated` JSON-RPC push frames on conversational
    mutations.
  - **Phase 11 (Security & Authority):** Non-forgeable out-of-band human
    `_request_tool_approval` blocking LLM-supplied `confirmed_sensitive=True`,
    external `owner_local=False` `403` rejection, worker owner-context
    isolation, and `PolicyEngine` blocking direct `write_file`/`shell` edits to
    `state_dir/model_routing.json`.
