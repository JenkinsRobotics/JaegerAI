# JaegerAI 1.0.8 — Hermes-Grade Architecture Rebuild Specification

> **Branch:** `dev-1.0.8`
> **Goal:** Rebuild JaegerAI's runtime transport, failure recovery, state authority, and verification discipline to match Hermes Agent v1.0.0 stability — **as JaegerAI's own product**, preserving Jaeger's standalone packages (`packages/jaeger-*`), Droid/Hardware/Vision/Voice stack, and Apple-first Studio UI.
> **Auditability Rule:** Every stage is small, mechanically gated, and independently verifiable by both human operators and external reviewers (e.g., Codex). No stage advances until all automated proofs for the prior stage pass.

---

## 1. Non-Negotiable Architectural Invariants

1. **One Canonical Server, One Wire Protocol (`jaeger-gateway-v1`)**
   - Gateway (`packages/jaeger-gateway`, `:33418`) is the **single authority** for sessions, runs, streaming, approvals, clarifications, and replay.
   - The Studio middleman (`jaeger_ai/interfaces/studio/host.py`, `:8798`) MUST NOT maintain a second session store or second event stream. By Stage 1B, Studio UI connects directly to Gateway `/v1/rpc/ws` (leaving Droid safety/status `/v1/ws` untouched) using the generated `@jaeger/ui-protocol` client; `:8798` becomes either retired or a pure stateless static/native shim.
2. **Python Is the Single Source of Truth for the Wire (`Pydantic -> TypeScript`)**
   - Every canonical RPC method (`Params` + `Result`), server→client interactive request (`approval.request`, `clarify.request`), and streamed event (`Payload`) is declared once in `packages/jaeger-gateway/src/jaeger_gateway/contracts/` using Pydantic v2 (`extra="forbid"`).
   - `scripts/gen_gateway_contracts.py` generates `packages/jaeger-ui-protocol/src/gateway-contract.generated.ts`.
   - CI fails (`test_contract_codegen.py`) if the generated `.ts` file drifts by even one byte; `tsc` fails if any UI caller references a missing/renamed field.
3. **Backend Is Truth; Renderer Is a Cache**
   - `prompt.submit` persists the session + user message + idempotent request row in SQLite WAL **before** execution starts.
   - Every streamed frame carries monotonic per-session `seq` + `execution_generation` + `authority_epoch`.
   - Stale async UI responses are discarded by generation/request token. Background events never steal focus or hijack navigation.
4. **Prompt & Toolset Surface Is Frozen and Audited**
   - Static system prompt + core tool schemas are byte-stable within a conversation (volatile context rides `<system-reminder>` on the trailing user turn; compression is the only sanctioned cache break).
   - `dev/tests/test_prompt_surface.py` snapshots the rendered stock core prompt and domain toolset table into `dev/tests/fixtures/prompt_surface/`; any accidental bloat or drift fails CI immediately.
5. **Fail Loud, Never Swallow, Always Bound**
   - `scripts/check_health.py` runs as a blocking ratchet in `scripts/verify.sh`.
   - New or modified code CANNOT add: silent `try/except: pass` (`S110`), blind `except Exception` without traceback/re-raise (`BLE001`), bare `except:` (`E722`), blocking I/O inside `async def` (`ASYNC230`/`ASYNC240`), HTTP/subprocess calls without `timeout=` (`S113`/`JH006`), dangling `asyncio.create_task` (`RUF006`), or oversized modules/functions (`FILE_LINES > 800`, `FUNC_LINES > 250`, `NESTING > 6`). Existing baseline counts may only decrease.
6. **Hard Runtime Resilience Built Into Core**
   - **OS single-instance lock** (`instance_lock.py`, already landed) — prevents duplicate daemons and `launchd` crash-loops.
   - **Startup-liveness watchdog** (`startup_watchdog.py`) — stdlib-only thread armed *before* runtime bootstrap; dumps all thread stacks (`faulthandler`) and exits cleanly on startup deadlock.
   - **Awake-aware `TurnLivenessWatchdog`** (`jaeger_loop/liveness.py`) — tracks awake monotonic uptime (`CLOCK_UPTIME_RAW` on macOS) so laptop sleep never triggers false aborts, and cancels silently stalled turns under a `(generation, activity_ts)` lock.
   - **Per-provider-call transient auto-recovery ladder** (`jaeger_loop/auto_recovery.py`) — retries ONLY the failed LLM provider call (never re-running prior tool side effects in the turn) when retries + fallback models exhaust on transient 5xx/overload/timeouts with zero tokens emitted on that call, parking with an interruptible visible countdown (`15/30/60/60/60s` or `Retry-After`).
7. **Core Gateway Boots Fast and Isolated From Optional Subsystems**
   - Core Gateway only requires: SQLite store, session coordinator, agent loop, model router, watchdogs, and `/v1/rpc/ws` + HTTP routes.
   - Heavy/hardware/autonomous subsystems (Droid/gimbal/vision/voice, AutoDream/CognitiveLifeLoop/predictive synthesis, Minecraft, Avatar, MCP) initialize behind isolated supervisors with strict startup timeouts so a crash or stall in any optional module can NEVER wedge chat.
8. **Repository Golden Rules Stay Intact**
   - Zero in-repo runtime junk (`~/.jaeger/venv`, `~/.cache/jaeger/...`).
   - Strict package layering (`packages/jaeger-*` never import `jaeger_ai`).
   - Zero hardcoded personal names in committed code (`test_personal_data_hygiene.py`).

---

## 2. Architecture Target Topology

```mermaid
flowchart LR
    subgraph Clients["Clients (Renderer = Cache)"]
        Mac["Jaeger AI.app / Studio Web"]
        TUI["./jaeger TUI / CLI"]
        Remote["iPhone / iPad / Tailscale"]
    end

    subgraph Wire["Single Generated Contract (jaeger-gateway-v1)"]
        WS["/v1/rpc/ws Bidirectional JSON-RPC + Replay"]
    end

    subgraph Core["Canonical Jaeger Gateway (:33418)"]
        Auth["Auth + Single-Instance Lock + StartupWatchdog"]
        Authority["Session Authority + SQLite WAL Durable Journal"]
        Loop["AgentLoop + TurnLivenessWatchdog + AutoRecoveryLadder"]
        Router["Model Router + SharedProviderRestRegistry + Compaction"]
    end

    subgraph Isolated["Supervised Optional Workers (Fail-Isolated)"]
        Droid["Droid / Hardware / Vision / Voice"]
        Auto["AutoDream / Scheduler / TaskBoard / Routines"]
        Ext["MCP Servers / Avatar / Minecraft"]
    end

    Mac & TUI & Remote <--> WS
    WS <--> Auth --> Authority --> Loop --> Router
    Authority -. "bounded IPC / events" .-> Droid & Auto & Ext
```

---

## 3. Phased Delivery Plan & Mechanical Exit Gates

### Stage 0 — Mechanical Guardrails & Single-Source Contract *(Current Stage)*
**Deliverables:**
- `docs/architecture/JAEGER_1_0_8_REBUILD_SPEC.md` (this locked spec).
- `scripts/check_health.py` + `dev/baselines/code_health_baseline.json` + `dev/tests/test_code_health_ratchet.py`.
- `packages/jaeger-gateway/src/jaeger_gateway/contracts/` (`base.py`, `registry.py`, `canonical.py`, `events.py`, `server_requests.py`) + `scripts/gen_gateway_contracts.py` + `packages/jaeger-ui-protocol/src/gateway-contract.generated.ts` + `packages/jaeger-gateway/tests/test_contract_codegen.py`.
- `scripts/prompt_surface.py` + `dev/tests/fixtures/prompt_surface/` + `dev/tests/test_prompt_surface.py`.
- Wired into `scripts/verify.sh` (`evals` target).

**Exit Gate (must be 100% green before Stage 1):**
- `python scripts/check_health.py` exits `0` and its unit tests prove every rule catches a planted violation.
- `test_contract_codegen.py` passes (committed `.ts` matches regenerated `.ts` byte-for-byte; unknown params rejected with validation error).
- `test_prompt_surface.py` passes (committed prompt/tool snapshot matches live renderer byte-for-byte).
- Studio `tsc --noEmit` + `vitest run` pass with `@jaeger/ui-protocol` exporting the generated contract.

---

### Stage 1A — Hard Runtime Resilience (Core Gateway & Loop)
**Deliverables:**
- `packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/startup_watchdog.py` — stdlib-only deadlock watchdog armed at process start, disarmed when `aiohttp` loop is serving.
- `packages/jaeger-loop/src/jaeger_loop/liveness.py` — awake-aware `TurnLivenessWatchdog` (`CLOCK_UPTIME_RAW` / sleep-safe idle clock, generation-locked abort).
- `packages/jaeger-loop/src/jaeger_loop/auto_recovery.py` — bounded pre-delivery transient auto-recovery ladder (`15/30/60/60/60s` or `Retry-After`, emits `turn.recovery_wait`, interruptible by Stop/steer).
- Durable atomic pre-turn admission in `EventJournalRepository` + `RunCoordinator` (session + user row committed before execution thread starts; idempotent retry by `input_id`/`request_id`).
- Deterministic compaction fallback in `jaeger-loop` when summary LLM stalls.

**Exit Gate:**
- Unit + concurrency tests for every watchdog/ladder/admission race (sleep simulation, wedged turn cancellation, transient 503 countdown + mid-countdown Stop cancel, duplicate `input_id` idempotency, startup watchdog disarm/fire).
- `scripts/check_health.py` shows `0` regressions across all new/touched files.

---

### Stage 1B — Canonical `/v1/rpc/ws` JSON-RPC Endpoint + Real Loopback Probe
**Deliverables:**
- `packages/jaeger-gateway/src/jaeger_gateway/ws_rpc.py` + `routes_canonical_ws.py`:
  - Serves `/v1/rpc/ws` (`jaeger-gateway-v1`, keeping Droid safety/status on `/v1/ws` intact) validating every inbound param and outbound result against `jaeger_gateway.contracts`.
  - Implements: `client.hello` (single-round-trip capabilities + multi-session watermark replay + deduped `open_requests`), `session.create`, `session.resume`, `session.list`, `session.mutate`, `prompt.submit`, `prompt.stop`, `prompt.steer`, `prompt.queue_replace`, and bidirectional server→client `approval.request` / `clarify.request` with `request.respond`.
- `packages/jaeger-ui-protocol/src/wsClient.ts`: typed browser/Node `JaegerWsClient` built strictly over `gateway-contract.generated.ts` (reconnect backoff, `client.hello` replay, generation fencing, local fsync/storage pending-submission journal).
- `dev/scripts/canonical_ws_probe.py`: real end-to-end loopback probe (boots real Gateway on temp state dir + loopback mock OpenAI/Ollama server, connects two real WS clients simultaneously, streams, interrupts mid-tool, disconnects & replays history + pending approval without mocks).

**Exit Gate:**
- `dev/scripts/canonical_ws_probe.py` passes all modes (`text`, `stop`, `approval`, `reconnect`) deterministically with zero flakiness.
- Legacy HTTP/SSE routes remain backward-compatible during migration so nothing breaks while Stage 2 switches Studio UI over.

---

### Stage 2 — Single-Transport Studio Chat UI & Kill the `:8798` Dual-State Middleman
**Deliverables:**
- Replace dual-stream stitching (`useStudioEventStream.ts` + `studioStreamStore.ts` + `host.py`'s `jaeger_agent.ui` session layer) with `JaegerWsClient` talking directly to Gateway `/v1/rpc/ws`.
- Upgrade chat transcript renderer to virtualized, glitch-free streaming (`@tanstack/react-virtual`, `streamdown`, `@tanstack/react-query`, granular per-slice subscriptions).
- Enforce state-authority contract: backend is truth, optimistic send rolls back visibly on `admitted: false`, stale replies dropped by generation, zero focus hijack on background events, Apple responsive layout verified across 375px / 768px / 1440px.
- Collapse `jaeger_ai/interfaces/studio/host.py` so `:8798` holds zero session state (or serve Studio static bundle directly from Gateway `:33418` with native `Jaeger AI.app` pointed straight at `:33418`).

**Exit Gate:**
- Zero dual-stream code paths; Playwright E2E suite (streaming, tab switch mid-stream, stop mid-tool, reload/reconnect replay, approval card restore, 375px mobile keyboard) 100% green.
- `tsc --noEmit`, Vitest, and Vite production build 100% green.

---

### Stage 3 — Fail-Isolated Optional Subsystems
**Deliverables:**
- Extract optional boot loops out of Gateway's synchronous critical boot path (`runtime_bootstrap.py`) into supervised, bounded, toggleable isolation boundaries:
  1. **Embodiment & Hardware worker** (`jaeger-droid`, `jaeger-hardware`, `jaeger-vision`, `jaeger-voice`).
  2. **Autonomy worker** (`AutoDream`, `CognitiveLifeLoop`, `predictive_synthesis`, `TaskBoardDispatcher`).
  3. **External integrations** (`MCP` servers, `Minecraft`, `Avatar` bridges).
- Core Gateway boots to `/health` + `/v1/rpc/ws` ready in `< 1.0 s` even when every optional worker is disabled, offline, or crashed.

**Exit Gate:**
- Fault-injection tests prove killing or hanging any optional worker leaves `/v1/rpc/ws` chat latency `< 50 ms` and session continuity 100% intact.
- Full `./jaeger verify --all` + `canonical_ws_probe.py` + `scripts/check_health.py` green.
