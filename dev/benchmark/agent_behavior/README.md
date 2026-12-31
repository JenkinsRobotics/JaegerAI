# Jaeger Agent Behavior Benchmark (Workstream E)

Deterministic 17-scenario behavioral benchmark and regression gate for Jaeger AI (schema `jaeger.agent_behavior.v1`).

## Purpose
This harness drives the real `ModularGatewayRuntime`, `RunCoordinator`, `AgentLoop`, `GatewayStore`, `AssignmentRuntime`, and `group_turn_runner` in an isolated temporary `HOME` + `JAEGER_STATE_DIR` (never touching `~/.jaeger` or the live gateway).

- **Default mode (`--mode scripted`):** Runs a local OpenAI-compatible SSE provider (`ScriptedSSEProvider`) over localhost so every scenario is 100% reproducible and measures Jaeger's own runtime behavior (tool schemas exposed, tool calls executed, per-file reads, model calls, context tokens, prompt/secret/skill leakage, Stop-to-effect latency, and late-write fencing).
- **Optional real mode (`--mode real`):** Uses the runtime's configured model provider via existing routing.

## 17 Scenarios

| # | Scenario ID | Target Workstream | What It Measures |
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

## Usage

### Run the full benchmark and write a receipt
```bash
python -m dev.benchmark.agent_behavior \
  --mode scripted \
  --output dev/benchmark/agent_behavior/baseline-56909e02a.json \
  --summary /tmp/agent-behavior-summary.md
```

### Gate mode (CI / Workstreams A–D)
Exits non-zero if any scenario regresses vs the baseline receipt (or, with `--strict`, if any scenario fails its target threshold):

```bash
python -m dev.benchmark.agent_behavior \
  --gate \
  --baseline dev/benchmark/agent_behavior/baseline-56909e02a.json
```

### Run harness unit & integration tests
```bash
pytest dev/benchmark/agent_behavior -q
```

## Dependencies & Licenses
Uses Python stdlib plus existing Jaeger repo packages (`aiohttp`, `pytest`, `jaeger_gateway`, `jaeger_contracts`, `jaeger_models`, `jaeger_tools`). Zero new third-party dependencies added.

