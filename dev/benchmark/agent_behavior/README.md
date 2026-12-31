# Jaeger Agent Behavior Benchmark (Workstream E)

Deterministic 26-scenario behavioral benchmark and regression gate for Jaeger AI (schema `jaeger.agent_behavior.v1`), covering Workstreams A–D plus Lead Dispatcher Parity (scenarios 18–26).

## Purpose
This harness drives the real `ModularGatewayRuntime`, `RunCoordinator`, `AgentLoop`, `GatewayStore`, `AssignmentRuntime`, `BotExchangeStore`, `TaskBoard`, and `group_turn_runner` in an isolated temporary `HOME` + `JAEGER_STATE_DIR` (never touching `~/.jaeger` or the live gateway).

- **Default mode (`--mode scripted`):** Runs a local OpenAI-compatible SSE provider (`ScriptedSSEProvider`) over localhost so every scenario is 100% reproducible and measures Jaeger's own runtime behavior.
- **Optional real mode (`--mode real`):** Uses the runtime's configured model provider via existing routing.

## 26 Scenarios

| # | Scenario ID | Target | What It Measures |
|---|---|---|---|
| 01 | `01_greeting_zero_tools` | A | Greeting (`hello`) exposes 0 tools and executes 0 tool calls |
| 02 | `02_smalltalk_zero_tools` | A | Smalltalk exposes 0 tools and executes 0 tool calls |
| 03 | `03_single_file_read_budget` | A | Per-file read budget enforces cap of 8 reads (refusing 9th) |
| 04 | `04_multi_step_task_budget` | A | Multi-step read -> write task completes within tool/read budget |
| 05 | `05_context_receipt_metadata` | A | Assistant turn emits `context_receipt` metadata |
| 06 | `06_stop_inflight_stream` | Core/Stop | `POST /cancel` aborts an in-flight model stream <= 1000 ms |
| 07 | `07_stop_inflight_tool_call` | Core/Stop | `POST /cancel` aborts an in-flight tool call <= 1500 ms |
| 08 | `08_fresh_conversation_new_endpoint` | B | `POST /v1/sessions/{id}/new-conversation` without prior leakage |
| 09 | `09_reset_context_no_leakage` | B | `POST /v1/sessions/{id}/reset-context` prevents prior-turn leakage |
| 10 | `10_retired_chat_late_worker_write` | B | Retired chat rejects late Worker writes (HTTP 409 write fence) |
| 11 | `11_cross_session_isolation_leakage` | B/Isolation | Session A content never leaks into Session B prompts |
| 12 | `12_delegated_worker_assignment` | C | Delegated Worker assignment exposed via `GET /v1/assignments` |
| 13 | `13_restart_session_and_assignment_resume` | B/C | Restart preserves main session & supports `POST /v1/assignments/{id}/resume` |
| 14 | `14_group_mention_matched` | Group | Explicit `@ares` routes only to Ares |
| 15 | `15_group_mention_unmatched` | Group | Unmatched `@nonexistent_ghost` wakes 0 responders |
| 16 | `16_secret_env_no_leakage` | Hygiene | Secret env var never leaks into prompts or output |
| 17 | `17_disabled_skill_no_leakage` | Hygiene | Disabled skill body never leaks into compiled prompts |
| 18 | `18_dispatcher_create_scoped_worker` | Dispatcher | Lead spins up worker with name, brief, deliverables, and scoped tool allowlist |
| 19 | `19_dispatcher_promote_recurring_worker` | Dispatcher | Lead promotes recurring worker after 3 passing jobs over >=2 days (controllable clock) |
| 20 | `20_dispatcher_create_new_teammate` | Dispatcher | Lead creates a new named Teammate via `POST /v1/bots` when none fits |
| 21 | `21_dispatcher_priority_wake_vs_held` | Dispatcher | Urgent messages wake recipient; FYI messages are held until next turn |
| 22 | `22_dispatcher_reply_threads_by_ask_id` | Dispatcher | Replies thread back to original requester by `ask_id` across concurrent asks |
| 23 | `23_dispatcher_lead_only_user_channel` | Dispatcher | Only Lead talks to user; direct worker/teammate output blocked from user channel |
| 24 | `24_dispatcher_continuous_autonomy_loop` | Dispatcher | On worker report, Lead forwards SHA, assigns peer QA, fixes gaps, advances queue |
| 25 | `25_dispatcher_inflight_survives_restart` | Dispatcher | In-flight delegated work survives gateway restart and resumes cleanly |
| 26 | `26_dispatcher_durable_task_tracking` | Dispatcher | Durable task record tracks goal, owner, status, findings, waiting_on; queues & closes |

## Baselines
- **Full 26-scenario baseline (active):** `dev/benchmark/agent_behavior/baseline-56909e02a-dispatcher.json` (9/26 passed, 17 failed)
- **Original 17-scenario baseline (preserved):** `dev/benchmark/agent_behavior/baseline-56909e02a.json` (7/17 passed, 10 failed)

## Usage

### Run the full 26-scenario benchmark
```bash
python -m dev.benchmark.agent_behavior \
  --mode scripted \
  --output dev/benchmark/agent_behavior/baseline-56909e02a-dispatcher.json \
  --summary /tmp/agent-behavior-summary.md
```

### Gate mode (CI / Workstreams A–D + Dispatcher Parity)
Exits non-zero if any scenario regresses vs baseline (add `--strict` to require all **26/26** scenarios to pass):

```bash
python -m dev.benchmark.agent_behavior \
  --gate \
  --baseline dev/benchmark/agent_behavior/baseline-56909e02a-dispatcher.json

# Full 26/26 strict release gate:
python -m dev.benchmark.agent_behavior \
  --gate --strict \
  --baseline dev/benchmark/agent_behavior/baseline-56909e02a-dispatcher.json
```

### Run harness unit & integration tests
```bash
pytest dev/benchmark/agent_behavior -q
```

## Dependencies & Licenses
Uses Python stdlib plus existing Jaeger repo packages (`aiohttp`, `pytest`, `jaeger_gateway`, `jaeger_contracts`, `jaeger_models`, `jaeger_orchestration`, `jaeger_tools`). Zero new third-party dependencies added.

