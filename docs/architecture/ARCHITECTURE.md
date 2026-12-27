# JaegerAI architecture

> **Classification:** Master topology and ownership contract — review draft against `66bca550d`.
> Scope: committed source, not uncommitted changes or installed behavior. For product scope see [PRODUCT](../PRODUCT.md) and [operating rules](../../AGENTS.md). Security and test details belong in [THREAT_MODEL](THREAT_MODEL.md) and [TEST_ARCHITECTURE](TEST_ARCHITECTURE.md). Update this map when a boundary changes; do not fork it in feature guides.

## 1. End to end

JaegerAI is the platform. Jaeger is the default primary agent; the operator can choose another identity. Clients, models, temporary workers and characters do not own that identity.

Solid arrows describe the logical contract, not necessarily a direct call. Numbered paths below identify what was traced. Dashed arrows show an **unproven requirement**, not a new service. No path is certified live by this document.

```mermaid
flowchart TD
  U[Owner: Mac / iPhone / Nexus / CLI] --> G[Gateway: authenticate and route]
  D[Devices / voice / vision] --> E[Perception and events]
  E --> G
  G --> T[Primary turn: AgentLoop]
  M[Identity / memory / skills] --> T
  T <--> P[Provider selection: local or cloud]
  T -->|Reply| R[Session stream and notifications]
  R --> U
  T -->|Authorized objective| L[Learning: active goals and checkpoints]
  T -->|Work plan| B[Task Board: dependencies and review]
  C[Companion tick] --> I[Initiative: eligibility and cooldown]
  L --> I
  B -->|Exclude open goal IDs| I
  I -->|Eligible non-board goal| A[Autonomous goal step]
  A --> W[Subagent orchestrator]
  B --> Q[Dispatcher: claim ready work]
  Q --> H[Board worker coordinator]
  H --> W
  T -->|Direct delegation| W
  W --> S[Specialist execution]
  S --> P
  T --> K{Tool permitted?}
  S --> K
  K -->|Request approval or deny| R
  K -->|Allowed| X[Tools: workspace / browser / services / hardware]
  X --> F[Artifacts and observations]
  F --> T
  F --> S
  S --> V[Worker settlement and evidence]
  V -->|Board reconciliation| B
  V -->|Goal callback| L
  V -->|Reactive wake| R
  Z[Startup: resume and reconcile] --> B
  Z --> Y[Assignment state]
  Y --> H
  L -.-> N[Account for every unfinished goal]
  B -.-> N
  V -.-> N
  N -.->|Verified outcome or explicit blocker| R
```

## 2. Source trace

Paths below are relative to [Gateway runtime modules](../../packages/jaeger-gateway/src/jaeger_gateway/runtime_modules) unless linked. Line numbers refer to the baseline above. **Wired** means a call or binding exists; it does not prove the branch was taken.

1. **Turn — wired.** `turn_runner.py:609–628` constructs [AgentLoop](../../packages/jaeger-loop/src/jaeger_loop/loop.py) with the turn model, tool gate, memory, reliability, events, plan-mode and checkpoint middleware and streaming. The Gateway composes execution as well as serving clients. A model response is not authorization or durable state.
2. **Initiative — wired.** `runtime_bootstrap.py:328–341` binds a work-item provider and `autonomous_goal_step`. `companion_activity.py:43–64` can return before evaluation; configured and goals-only evaluation differ. `autodream_coordinator.py:24–60` reads active learning goals, excludes running and board-owned IDs and applies eligibility and burst limits. Lines 170–359 include checkpoint writes and a direct spawn. An empty checkpoint alone does not prove missing persistence.
3. **Board — wired separately.** `runtime_bootstrap.py:379–416` constructs assignment, resume, board, orchestrator and dispatcher objects and calls reconciliation. `subsystem_supervisor.py:376` starts dispatch on the relevant startup path. [TaskBoard](../../packages/jaeger-orchestration/src/jaeger_orchestration/task_board.py):581 and 2092 distinguish open ownership from dispatch eligibility. `board_worker_coordinator.py:101` reconciles results. A dispatcher pass starting zero workers is not by itself an error.
4. **Other entries — audit pending.** Compare `assignment_coordinator.py:547`, `subagent_delegator.py:483`, `proactive_agenda.py:184` and `autodream_coordinator.py:336`. Shared spawn calls do not establish shared assignment tracking, cancellation, budget or recovery semantics. Do not consolidate until those differences are tested.

## 3. One owner per fact

| Fact | Owner or required boundary | Evidence level |
|---|---|---|
| Goal intent, status and goal checkpoint | Learning goal record, keyed by goal ID | Source trace 2 |
| Dependencies, readiness, claim, review | Task Board item; plan IDs can map back to source goals | Source trace 3 |
| Assignment lifecycle vs active worker | AssignmentRuntime vs SubagentOrchestrator; reconcile by IDs, not titles | Construction traced; coverage open |
| Conversation vs identity | Gateway session vs operator instance identity | Contract; audit persistence separately |
| Knowledge vs prompt | Durable memory and skills vs disposable turn context | Contract |
| Permission vs effect | Policy decision before action; evidence after action | Contract; verify each adapter |
| Completion | Acceptance criteria and independent observations, never exit status alone | Contract; enforcement open |

Clients must not write Gateway SQLite. Keep persistence embedded, preserve owner priority and stop controls, and require explicit approval for external effects. Uncertain execution after restart requires reconciliation before replay. No proposed continuation mechanism may bypass review, spending limits or cancellation.

## 4. Autonomy investigation and acceptance

`list_open_goal_ids()` includes `waiting`, `ready`, `working`, `needs_person` and `for_review`, plus mapped source goals. A correctly paused review can therefore look like an idle project. **Incident cause unknown.** For one stalled goal capture the same-time goal checkpoint, matched plan and item states, live assignment, last tick decision, capacity and retry deadline. If there is no matching board item, check initiative admission before debugging the dispatcher.

Required outcome: each authorized unfinished goal has one accountable route, a bounded retry or a visible blocker. Test a waiting dependency, review pause, stale claim, simultaneous manual/background dispatch, missing tools, provider backoff, sleep/restart and stop. Assert no duplicate effects, no replay of completed work and no new model call for an idle scan. Test manual and background consumers independently. Evaluate the existing dispatcher and supervisor before adding any timer.

Donor comparisons (references only, not provenance): Hermes Agent `646c982ea7`, `hermes_cli/kanban_owner_recovery.py:134,248` checks ownership before reclaim. OpenClaw `ccf19297ace`, `src/cron/service.restart-catchup.test.ts:192,235,322,390` tests stale completion, removal, queued reservations and backoff. Adapt these scenarios to board and non-board recovery; do not import a second scheduler.

## 5. Package inventory

Tracked directories under `packages/`, grouped for navigation, not a claim of startup or availability. Client roots: `apps/macos`, `apps/ios`, `frontend/nexus`. External device controllers, CAD, storage and third-party services are integration boundaries, not prerequisites for a turn.

- **Turn and contracts:** [gateway](../../packages/jaeger-gateway), [loop](../../packages/jaeger-loop), [authority](../../packages/jaeger-authority), [contracts](../../packages/jaeger-contracts), [events](../../packages/jaeger-events), [protocols](../../packages/jaeger-protocols), [checkpoints](../../packages/jaeger-checkpoints), [reliability](../../packages/jaeger-reliability), [evals](../../packages/jaeger-evals)
- **Reasoning and work:** [cognition](../../packages/jaeger-cognition), [memory](../../packages/jaeger-memory), [models](../../packages/jaeger-models), [orchestration](../../packages/jaeger-orchestration), [skills](../../packages/jaeger-skills), [worldview](../../packages/jaeger-worldview)
- **Tools and integrations:** [acp](../../packages/jaeger-acp), [browser](../../packages/jaeger-browser), [channels](../../packages/jaeger-channels), [lsp](../../packages/jaeger-lsp), [macos](../../packages/jaeger-macos), [mcp](../../packages/jaeger-mcp), [tools](../../packages/jaeger-tools)
- **Devices and presentation:** [avatar](../../packages/jaeger-avatar), [choreography](../../packages/jaeger-choreography), [design-tokens](../../packages/jaeger-design-tokens), [droid](../../packages/jaeger-droid), [embodiment-minecraft](../../packages/jaeger-embodiment-minecraft), [hardware](../../packages/jaeger-hardware), [kokoro-tts](../../packages/jaeger-kokoro-tts), [realtime](../../packages/jaeger-realtime), [satellite](../../packages/jaeger-satellite), [vision](../../packages/jaeger-vision), [wake](../../packages/jaeger-wake), [whisper-stt](../../packages/jaeger-whisper-stt)
- **Domain features:** [business](../../packages/jaeger-business), [finance](../../packages/jaeger-finance), [shopping](../../packages/jaeger-shopping), [travel](../../packages/jaeger-travel), [youtube](../../packages/jaeger-youtube)

## 6. Review boundary

The old topology named `packages/jaeger-agent` and called a removed WorkState module implemented. Neither is an accepted source anchor here. Preserve prior status claims as historical evidence via `git show 66bca550d:docs/architecture/ARCHITECTURE.md`; do not inherit its verification labels. Before adoption, independently check each edge, especially provider return paths, approvals, startup, worker settlement and client delivery. Record a test command or live receipt before promoting any path to verified.
