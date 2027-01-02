# JaegerAI — Master System Architecture

> **Classification:** Single authoritative master topology and ownership contract (`Target: JaegerAI 0.1.0+`).
> **Scope:** Committed platform architecture and source-traced boundaries. For product scope see [PRODUCT](../PRODUCT.md) and [operating rules](../../AGENTS.md). Security and verification details belong in [THREAT_MODEL](THREAT_MODEL.md), [TEST_ARCHITECTURE](TEST_ARCHITECTURE.md), [PACKAGE_OWNERSHIP](PACKAGE_OWNERSHIP.md), and [CORE_MODULE_MAP](CORE_MODULE_MAP.md). Update this specification when a boundary changes; do not fork competing master diagrams in feature guides.

---

## Which architecture document to use

This document is the canonical master specification: system topology, the authoritative
owner of each fact, the Section 8 backend module catalog, and the rules for placing new code.
Update it when an architectural boundary or module changes.

The root [ARCHITECTURE.md](../../ARCHITECTURE.md) is the quick reference map of the current
source tree: a short overview, the frontend and backend boundary rules, key entry points for
each package, and the everyday edit and verification commands.
It is the canonical reference for the quick package-entry-point map and the file-health limits.
When the two describe the same boundary differently, reconcile the root map with this
specification in the same change, after checking the source.

## 1. End-to-End Master System Architecture

### Status Legend

- **Green (`existing`):** Existing components or wiring inspected in current source.
- **Blue (`documented`):** Existing documented architecture or package responsibilities; full live integration still requires end-to-end verification.
- **Orange (`proposed`):** Proposed additions or architectural improvements (dashed borders/edges).
- **Purple (`external`):** External systems, inference providers, infrastructure, and physical embodiment boundaries.
- **Red (`safety`):** Mandatory authority, approval, and fail-closed safety boundaries.

```mermaid
flowchart TD

    OWNER["OWNER<br/>Goals · Instructions · Preferences"]

    subgraph SURFACES["01 — INTERFACES AND EMBODIMENT"]
        MAC["Mac Application"]
        IOS["iPhone / Mobile"]
        WEB["Nexus WebUI<br/>Chat · IDE · Workbench"]
        CLI["CLI / Terminal / API"]
        VOICE["Voice · Wake Word<br/>Speech · Avatar"]
        BODY["Desk Droid · Cameras<br/>Sensors · Robotics"]
    end

    OWNER --> MAC & IOS & WEB & CLI & VOICE
    MAC & IOS & WEB & CLI & VOICE --> GW
    BODY --> PERCEPTION

    subgraph CONTROL["02 — JAEGER GATEWAY · CONTROL PLANE"]
        GW["Gateway<br/>Authentication · Connections · API"]
        SESSION["Sessions · Requests · Streaming<br/>Attachments · Run Control"]
        EVENTS["Event Fabric<br/>Messages · Notifications · Lifecycle Events"]
        GW --> SESSION --> EVENTS
    end

    subgraph AWARE["03 — PERCEPTION AND AWARENESS"]
        PERCEPTION["Multimodal Perception<br/>Vision · Audio · Device Events"]
        WORLD["Worldview<br/>Environment · Devices · Runtime State"]
        ATTENTION["Attention and Salience<br/>Relevance · Urgency · Interruptions"]
        PERCEPTION --> WORLD --> ATTENTION
    end

    ATTENTION --> EVENTS

    subgraph ENTITY["04 — PERSISTENT JAEGER INTELLIGENCE"]
        IDENTITY["Persistent Entity Identity<br/>Personality · Preferences · Relationships"]
        SELF["Self-Awareness<br/>Capabilities · Health · Available Resources"]
        EXEC["PRIMARY AGENT — JAEGER<br/>Executive Control · Decisions · Coordination"]
        CONTEXT["Context Compiler<br/>Relevant Memory · Skills · Current State"]
        COG["Cognition and Reasoning<br/>Interpret · Plan · Reflect · Decide"]

        IDENTITY --> EXEC
        SELF --> EXEC
        EXEC --> CONTEXT --> COG
    end

    EVENTS --> EXEC

    subgraph MEMORY["05 — MEMORY AND KNOWLEDGE"]
        HISTORY["Conversation and Session History"]
        EPISODE["Episodic Memory<br/>Experiences · Outcomes"]
        SEMANTIC["Semantic Memory<br/>Facts · Preferences · Relationships"]
        KNOWLEDGE["Knowledge Base<br/>Documents · Research · YouTube"]
        SKILLS["Procedural Memory<br/>Skills · Lessons · Playbooks"]
        RETRIEVAL["Memory Retrieval and Consolidation"]

        HISTORY & EPISODE & SEMANTIC & KNOWLEDGE & SKILLS --> RETRIEVAL
    end

    RETRIEVAL --> CONTEXT

    subgraph MODELS["06 — MODEL AND INFERENCE PLANE"]
        ROUTER["Model Router<br/>Capability · Availability · Cost · Quota"]
        CODEX["OpenAI / Codex"]
        GEMINI["Google / Gemini"]
        GROK["xAI / Grok"]
        LOCAL["Local Inference<br/>oMLX · Qwen"]
        OTHER["Additional Supported Providers"]
        ROUTER --> CODEX & GEMINI & GROK & LOCAL & OTHER
    end

    COG <-->|Inference| ROUTER

    COG --> DECIDE{"What is required?"}

    DECIDE -->|Conversation| RESPONSE
    DECIDE -->|Immediate action| AGENTLOOP
    DECIDE -->|Multi-step project| GOALS

    subgraph AUTONOMY["07 — DURABLE AUTONOMY AND PROJECT MANAGEMENT"]
        GOALS["Persistent Goals<br/>Objectives · Acceptance Criteria"]
        INIT["Initiative Engine<br/>Eligible Goal Selection"]
        ROUTINES["Routines · Scheduled Jobs<br/>Follow-ups · Check-backs"]
        SUP["Proposed Project Supervisor<br/>Reconcile unfinished work<br/>Maintain continuation"]
        CHECKPOINT["Durable Progress Checkpoints<br/>Next Action · Evidence · Blockers"]
        WATCH["Progress Watchdog<br/>Stalls · Recovery · Bounded Retries"]
        BOARD["Task Board<br/>Dependencies · Priority · Ownership"]
        DISPATCH["Task Board Dispatcher<br/>Eligibility · Capacity · Leases"]

        GOALS --> INIT
        INIT --> BOARD
        ROUTINES --> INIT
        GOALS -.-> SUP
        ROUTINES -.-> SUP
        SUP <-.-> CHECKPOINT
        WATCH -.-> SUP
        SUP -.-> BOARD
        BOARD --> DISPATCH
    end

    subgraph TEAM["08 — MULTI-AGENT ORCHESTRATION"]
        ASSIGN["Assignment Runtime<br/>Ownership · Limits · Continuation"]
        ORCH["Subagent Orchestrator<br/>Isolation · Mailbox · Worker Lifecycle"]
        RIVET["Systems Engineering"]
        VALE["Independent Verification"]
        FOLIO["Research"]
        TRACE["Defect Analysis"]
        CALIPER["Robotics"]
        LUMEN["Creative Production"]
        RUNNERS["Optional External Runners<br/>Hermes · Codex · Antigravity"]
        ASSIGN --> ORCH
        ORCH --> RIVET & VALE & FOLIO & TRACE
        ORCH --> CALIPER & LUMEN & RUNNERS
    end

    DISPATCH --> ASSIGN
    EXEC -->|Direct delegation| ASSIGN

    subgraph EXECUTION["09 — SHARED AGENT EXECUTION"]
        AGENTLOOP["Agent Execution Loop<br/>Reason · Propose · Observe · Iterate"]
        TOOLS["Tool Registry and Capability Discovery"]
        PREFLIGHT["Proposed Assignment Preflight<br/>Required Tools · Access · Budget"]
        GOVERNOR["Resource Governor<br/>Memory · Concurrency · Provider Limits"]
        AGENTLOOP --> TOOLS
        PREFLIGHT -.-> AGENTLOOP
        GOVERNOR --> AGENTLOOP
    end

    ORCH --> AGENTLOOP
    AGENTLOOP <-->|Model calls| ROUTER
    GOVERNOR --> DISPATCH

    subgraph AUTH["10 — AUTHORITY AND SAFETY"]
        POLICY{"Authority Kernel<br/>Is this action permitted?"}
        APPROVE["Owner Authorization"]
        STOP["Stop Controls<br/>Emergency Stop · Denial · Cancellation"]
        ALLOW["Authorized Tool Execution"]

        POLICY -->|Permitted| ALLOW
        POLICY -->|Requires approval| APPROVE
        APPROVE -->|Approved| ALLOW
        APPROVE -->|Rejected| STOP
        POLICY -->|Denied| STOP
    end

    TOOLS --> POLICY
    OWNER --> APPROVE
    OWNER --> STOP

    subgraph CAPABILITIES["11 — CAPABILITIES AND REAL-WORLD ACTIONS"]
        DEV["Software Engineering<br/>IDE · Git · Terminal · LSP · Testing"]
        INTERNET["Research and Browser<br/>Web · Search · MCP · APIs"]
        PERSONAL["Personal Operations<br/>Mail · Calendar · HomeKit · Apple"]
        BUSINESS["Business Operations<br/>Finance · Shopping · Travel"]
        STUDIO["Creative Studio<br/>YouTube · Video · Audio · Publishing"]
        ROBOT["Robotics and Embodiment<br/>Vision · Hardware · Motion"]
    end

    ALLOW --> DEV & INTERNET & PERSONAL
    ALLOW --> BUSINESS & STUDIO & ROBOT

    subgraph EXTERNAL["12 — EXTERNAL SYSTEMS AND INFRASTRUCTURE"]
        JROS["JROS<br/>Robot Operating System"]
        AETHER["Aether<br/>CAD · Simulation · Engineering"]
        NAS["NAS<br/>Media · Projects · Backups"]
        SERVICES["External Services<br/>Cloud · Apple · YouTube · Home"]
        MACHINES["Physical Hardware<br/>Droid · Robots · Sensors"]
    end

    ROBOT --> JROS --> MACHINES
    DEV --> AETHER
    DEV & STUDIO --> NAS
    PERSONAL & BUSINESS & INTERNET & STUDIO --> SERVICES
    MACHINES --> PERCEPTION

    subgraph VERIFY["13 — RESULTS, VERIFICATION AND LEARNING"]
        RECEIPTS["Execution Receipts<br/>Artifacts · Logs · Test Results"]
        VERIFYRESULT["Verification<br/>Expected Result vs Actual Result"]
        CONTRACT["Proposed Completion Contract<br/>Require Evidence Before Success"]
        OUTCOME{"Outcome?"}
        SUCCESS["Verified Success"]
        FAIL["Failed · Partial · Interrupted"]
        BLOCK["Blocked · Owner Input Required"]
        LEARN["Reflection and Learning<br/>Lessons · Skill Improvement"]

        RECEIPTS --> VERIFYRESULT
        VERIFYRESULT --> OUTCOME
        CONTRACT -.-> OUTCOME
        OUTCOME -->|Confirmed| SUCCESS
        OUTCOME -->|Incomplete| FAIL
        OUTCOME -->|Needs intervention| BLOCK
        SUCCESS --> LEARN
        FAIL --> LEARN
    end

    DEV & INTERNET & PERSONAL --> RECEIPTS
    BUSINESS & STUDIO & ROBOT --> RECEIPTS
    STOP --> BLOCK
    LEARN --> EPISODE & SKILLS
    RECEIPTS --> AGENTLOOP

    subgraph RECOVERY["14 — RECOVERY AND CONTINUATION"]
        WAKE["Reactive Wake Coordinator<br/>Worker Completion Notifications"]
        RESUME["Restart Resume Controller<br/>Assignment Recovery"]
        RECON["Board Result Reconciliation"]
        HEART["Proposed Deterministic Heartbeat<br/>No Model Required"]
        FINISH{"Proposed Goal Completion Gate<br/>All acceptance criteria verified?"}

        RESUME --> RECON
        HEART -.-> WATCH
        RECON -.-> SUP
        FINISH -.->|No| SUP
    end

    SUCCESS --> WAKE
    FAIL --> WAKE
    WAKE --> EXEC
    FAIL -.-> WATCH
    SUCCESS --> FINISH
    FINISH -.->|Yes| RESPONSE
    BLOCK --> RESPONSE

    subgraph STATE["15 — PERSISTENT STATE AND OBSERVABILITY"]
        DB["Embedded SQLite WAL<br/>Authoritative Structured State"]
        FILES["Workspace and Artifact Storage"]
        AUDIT["Event Journal · Audit Trail<br/>Usage · Diagnostics · Health"]
    end

    GOALS & BOARD & ASSIGN --> DB
    CHECKPOINT -.-> DB
    RETRIEVAL <--> DB
    RECEIPTS --> FILES & AUDIT
    EVENTS --> AUDIT
    DB --> RESUME
    AUDIT --> SELF

    RESPONSE["Owner Response<br/>Chat · Speech · Notifications · Reports"]
    RESPONSE --> GW

    classDef existing fill:#123c32,stroke:#32d296,color:#edfff8,stroke-width:2px
    classDef documented fill:#122d4e,stroke:#58a6ff,color:#edf6ff,stroke-width:1.5px
    classDef proposed fill:#493016,stroke:#f5a742,color:#fff3dc,stroke-width:2px,stroke-dasharray:5 3
    classDef external fill:#302049,stroke:#b58aff,color:#f6edff,stroke-width:1.5px
    classDef safety fill:#481e25,stroke:#ff667f,color:#fff1f3,stroke-width:2px
    classDef primary fill:#103e49,stroke:#39d8eb,color:#ffffff,stroke-width:3px

    class INIT,ROUTINES,BOARD,DISPATCH,ASSIGN,ORCH,WAKE,RESUME,RECON existing
    class MAC,IOS,WEB,CLI,VOICE,BODY,GW,SESSION,EVENTS,PERCEPTION,WORLD,ATTENTION,IDENTITY,SELF,CONTEXT,COG,HISTORY,EPISODE,SEMANTIC,KNOWLEDGE,SKILLS,RETRIEVAL,ROUTER,GOALS,AGENTLOOP,TOOLS,GOVERNOR,DEV,INTERNET,PERSONAL,BUSINESS,STUDIO,ROBOT,RECEIPTS,VERIFYRESULT,OUTCOME,SUCCESS,FAIL,BLOCK,LEARN,DB,FILES,AUDIT,RESPONSE,DECIDE,RIVET,VALE,FOLIO,TRACE,CALIPER,LUMEN,RUNNERS documented
    class SUP,CHECKPOINT,WATCH,PREFLIGHT,CONTRACT,HEART,FINISH proposed
    class CODEX,GEMINI,GROK,LOCAL,OTHER,JROS,AETHER,NAS,SERVICES,MACHINES external
    class POLICY,APPROVE,STOP,ALLOW safety
    class OWNER,EXEC primary
```

> **Note:** Solid arrows describe the logical architectural contract, not necessarily a direct call. Orange/dashed nodes represent proposed capabilities under design; blue nodes represent documented responsibilities requiring ongoing source-to-diagram verification. No path is certified live by this diagram alone.

---

## 2. Fundamental Architectural Principles

1. **JaegerAI is the platform; Jaeger is the default primary agent** (operators may customize the display identity locally via `~/.jaeger/identity.json`). Clients (`apps/macos`, `apps/ios`, `frontend/nexus`), model providers, temporary workers, and characters never own that identity.
2. **Model and surface independence:** Switching inference providers (Codex, Gemini, Grok, local oMLX/Ollama) or switching devices (Mac, iPhone, WebUI, CLI, Voice) must not change who the primary agent is, what it remembers, or which projects are active.
3. **One executive, not competing brains:** Any autonomous supervisor or continuation loop exists solely to ensure every authorized unfinished commitment has a valid execution path, a bounded retry, a documented blocker, or a terminal verified result. It must never invent unauthorized projects, override owner instructions, or bypass the Authority Kernel.
4. **The UI displays state, never owns it; models reason about state, never store it.** Clients must never write directly to Gateway SQLite.

---

## 3. One Authoritative Owner Per Fact

| Information / Fact | Authoritative Owner | Evidence / Boundary |
|---|---|---|
| Agent identity | Persistent entity identity (`~/.jaeger/identity.json`) | Contract; operator-owned |
| Owner profile & preferences | Owner profile and semantic memory | Contract |
| Conversation & session history | Gateway session store (`modular_gateway.sqlite3`) | Wired; cross-device parity verified |
| Long-term knowledge & skills | Memory (`jaeger-memory`) & Skills (`jaeger-skills`) | Contract; durable vs disposable prompt context |
| Current device & environment state | Worldview (`jaeger-worldview`) | Contract |
| Project objectives & goal checkpoints | Learning goal store, keyed by goal ID | Source trace 2 |
| Individual engineering tasks & dependencies | Task Board (`jaeger-orchestration.TaskBoard`) | Source trace 3 |
| Worker ownership & execution lifecycle | `AssignmentRuntime` vs `SubagentOrchestrator` (reconcile by IDs, not titles) | Construction traced; review-gate & wake coverage active |
| Model availability & routing | Provider registry (`jaeger-models`) | Wired |
| Model consumption & quotas | Usage / telemetry ledger (`model_telemetry.sqlite3`) | Wired |
| Resource capacity (32 GB budget) | `ResourceGovernor` (`OWNER_WORK > AWARENESS_SAFETY > IDLE_LIFE`) | Wired |
| Scheduled execution & check-backs | Scheduler, `RoutineStore`, `CheckBackStore` | Wired |
| Permission & safety decisions | Authority Kernel (`jaeger-authority`) | Policy decision before action; fail-closed |
| Execution evidence | Receipts and artifact store | Evidence after action; required before success |
| System activity & audit trail | Event fabric & audit journal (`jaeger-events`) | Wired |
| Module status & evidence ledger | Module status ledger (`jaeger-status`, `~/.jaeger/module_status.sqlite3`) | Append-only evidence; computed status (never hand-set) |
| Project continuation | Existing dispatcher / proposed project supervisor | Contract; must not bypass review or cancellation |
| Architecture specification | `docs/architecture/ARCHITECTURE.md` (this file) | Single source of truth |

---

## 4. Source Trace & Existing Components to Reuse

Paths below are relative to [Gateway runtime modules](../../packages/jaeger-gateway/src/jaeger_gateway/runtime_modules) unless linked. **Wired** means a call or binding exists in source; live certification still requires runtime receipts.

1. **Primary Turn — wired:** `turn_runner.py` constructs [AgentLoop](../../packages/jaeger-loop/src/jaeger_loop/loop.py) with the turn model, tool gate, memory, reliability, events, plan-mode, checkpoint middleware, and streaming. A model response alone is neither authorization nor durable state.
2. **Initiative — wired:** `runtime_bootstrap.py` binds a work-item provider and `autonomous_goal_step`. `companion_activity.py` gates evaluation; `autodream_coordinator.py` reads active learning goals, excludes running and board-owned IDs, and applies eligibility and burst limits.
3. **Board & Dispatch — wired:** `runtime_bootstrap.py` constructs `AssignmentRuntime`, `SubagentResumeController`, `TaskBoard`, `CheckBackStore`, `SubagentOrchestrator`, `ReactiveWakeCoordinator`, and `TaskBoardDispatcher`, and invokes `reconcile_board_results()`. `subsystem_supervisor.py` starts dispatch on startup.
4. **Shared spawn entry audit — ongoing:** Compare `assignment_coordinator.py`, `subagent_delegator.py`, `proactive_agenda.py`, and `autodream_coordinator.py` to keep assignment tracking, cancellation, budget, and recovery semantics unified.

### Reusable Components & Baseline Runtime Configuration (`runtime_bootstrap.py`)

| Existing Component | Responsibility | Direction |
|---|---|---|
| `InitiativeEngine` | Autonomous initiative evaluation | Retain |
| `RoutineStore` & `FollowUpStore` | Persistent routines & follow-ups | Retain |
| `AssignmentRuntime` | Worker assignment lifecycle | Extend |
| `SubagentResumeController` | Post-restart assignment recovery | Extend |
| `TaskBoard` & `CheckBackStore` | Durable work graph & scheduled check-backs | Retain / Extend |
| `SubagentOrchestrator` | Isolated specialist execution | Retain / Extend |
| `ReactiveWakeCoordinator` | Completion notifications & continuation | Extend |
| `TaskBoardDispatcher` | Deterministic eligible-task dispatch (8s poll, 25s lease grace) | Extend |
| `reconcile_board_results()` | Board result reconciliation | Extend |

| Baseline Setting | Value |
|---|---:|
| Maximum subagent workers | 4 |
| Maximum simultaneous board dispatches | 2 |
| Maximum assignment depth | 2 |
| Maximum assignment continuations | 4 |
| Dispatcher polling interval | 8 seconds |
| Dispatcher lease grace period | 25 seconds |

---

## 5. Autonomy Gap, Acceptance Criteria, and Donor Mapping

`list_open_goal_ids()` includes `waiting`, `ready`, `working`, `needs_person`, and `for_review` plus mapped source goals — a properly paused review can look like an idle project unless goal checkpoint, plan items, live assignments, capacity, and retry deadlines are inspected together.

**Required acceptance outcome:** Every authorized unfinished goal has one accountable execution route, a bounded retry, or a visible blocker. Regression coverage must exercise: waiting dependencies, review pauses, stale claims, simultaneous manual/background dispatch, missing tools, provider backoff, sleep/restart recovery, and owner stop — asserting zero duplicate side effects, zero replay of completed work, and zero unnecessary model calls on idle scans.

### Donor & Reference Architectural Destinations (References Only — No Competing Architectures)

| Donor / Reference | Architectural Destination |
|---|---|
| Hermes Agent | Worker recovery (`kanban_owner_recovery.py`), skills, execution lifecycle |
| OpenClaw | Scheduling, missed-job recovery, restart catch-up (`service.restart-catchup.test.ts`) |
| Paperclip | Project ownership and organizational coordination |
| OpenAI Symphony | Issue-driven engineering and work reconciliation |
| OpenCode | IDE execution and coding workflows |
| Temporal / LangGraph | Durable execution, checkpointing, and resumable workflows |
| MCP / ACP | Standardized tool integration and external agent interoperability |

---

## 6. Repository Folder Structure (Actual Current Layout)

Everything in `~/GitHub/JaegerAI` has one designated home. Runtime state, virtual environments (`~/.jaeger/venv`), and WebUI build outputs (`~/.cache/jaeger/web`) live **outside** the repository.

| Folder | Role | Status |
|---|---|---|
| `packages/jaeger-*` | 40 standalone, independently testable Python/UI packages. **All backend core and plumbing lives here.** | Active (enforced by `dev/tests/test_package_layering.py`) |
| `jaeger_ai/` | Thin top-level CLI/launcher and host wrappers (imports `packages/jaeger-*`; packages NEVER import `jaeger_ai`). | Active (thin shell only) |
| `frontend/nexus/` | Canonical WebUI (React/TypeScript). Do not add backend logic here. | Active |
| `apps/` | Native thin shells (`apps/macos`, `apps/ios`) projecting canonical Gateway state. | Active (thin shells) |
| `scripts/` | Build, verification, packaging, and developer automation scripts (`jaeger-build.py`, etc.). | Active |
| `dev/` | Benchmarks, verification harnesses, layering tests (`dev/tests/test_package_layering.py`), and developer docs. | Active |
| `docs/` | Authoritative specifications (`docs/architecture/ARCHITECTURE.md` is the single architecture source of truth), API registry, roadmaps, and evidence receipts. | Active |
| `extensions/` | Optional plugin extensions (e.g., OpenJarvis translators, browser axtree helpers). | Active (optional) |
| `skills/` | Built-in workspace skill definitions (`SKILL.md`). Runtime user/learned skills live in `~/.jaeger/skills/`. | Active |
| `tests/` | Repo-level integration/smoke tests spanning multiple packages. Package unit tests live inside `packages/jaeger-*/tests/`. | Active |
| `tools/` | Developer helper utilities and codegen scripts. | Active |
| `examples/` | Public example configs, character cards, and chassis manifests (zero personal data). | Active |
| `licenses/` | Third-party license notices and attribution files (MIT Nous Research for Hermes patterns, Apache-2.0 NOTICE for AetherStudio). | Active |
| `clients/` | Legacy/auxiliary client adapters. | Maintenance |
| `out/` | Local generated outputs (never committed as source). | Scratch / ignored |

---

## 7. Core Agent vs. Repo Plumbing

JaegerAI is structured around **one core agent** surrounded by **modular plumbing packages inside this repository**:

- **The Core Agent (`packages/jaeger-loop` + `packages/jaeger-contracts`):**
  - `packages/jaeger-contracts` defines zero-dependency SPI protocols (`ModelPort`, `ToolPort`, `MemoryPort`, `EventPort`, `CompletionVerdict`, wire envelopes). Every module plugs into the core through these contracts.
  - `packages/jaeger-loop` **is the Jaeger Agent core** (`AgentLoop`, `run_turn`, `TurnHarness`, convergence & loop-halt guards, quality gates, bounded retries, `VerificationReceipt`, and safety/cancel scopes).
  - *Historical note:* The old `packages/jaeger-agent` package was removed from the tree by the clean-slate modular baseline (`966fd4235`, 2026-11-25). Its last full copy is preserved in git history at `cca271904` ("archive: pre-clean-slate legacy monolith"), and its responsibilities were split into the standalone `packages/jaeger-*` modules, with the turn loop now in `packages/jaeger-loop`. The separate donor repo `~/GitHub/jaeger-module-agent` still holds a standalone `jaeger_agent` package. `dev/tests/test_package_layering.py` enforces that `packages/jaeger-agent` does not return.
- **The Control Plane Host (`packages/jaeger-gateway`):**
  - Single-fiber HTTP/WS/SSE server that wires the core agent (`jaeger-loop`) to the repo's plumbing modules, owns `InstanceLayout` under `~/.jaeger`, serves clients, and runs the Hermes compatibility adapter (`jaeger_gateway.compat.hermes`).
- **The Plumbing (`packages/jaeger-*`):**
  - Models & routing (`jaeger-models`), reliability & failover (`jaeger-reliability`), authority & sandboxing (`jaeger-authority`), tools (`jaeger-tools`), memory & learning (`jaeger-memory`), skills (`jaeger-skills`), orchestration & task board (`jaeger-orchestration`), cognition & AutoDream (`jaeger-cognition`), events (`jaeger-events`), checkpoints (`jaeger-checkpoints`), integrations (`jaeger-mcp`, `jaeger-acp`, `jaeger-lsp`, `jaeger-macos`, `jaeger-browser`, `jaeger-channels`, `jaeger-protocols`), evaluation (`jaeger-evals`), and optional domain/embodiment add-ons.
- **External Dependencies (Cannot Come From This Repo):**
  - Local Apple Silicon inference runtime (`oMLX` / `MLX` server binaries; Ollama is disallowed).
  - Cloud LLM subscription CLIs / OAuth endpoints (`codex`, `grok`, `agy-acp` / Antigravity, ChatGPT OAuth). Raw `GEMINI_API_KEY` and `OPENAI_API_KEY` remain archived and unwired.
  - OS services (macOS Accessibility/TCC, AppleEvents, LaunchAgents, optional hardware drivers).

---

## 8. Backend Module Catalog (40 Standalone Packages)

Standalone packages under `packages/jaeger-*` MUST NEVER import `jaeger_ai`, `jaeger_agent`, or `jaeger_os` (enforced by `dev/tests/test_package_layering.py`). All entries below reflect **actual current code**; planned boundaries are explicitly marked **(Planned)**.

### 8.1 Core Agent & Contracts

| Package (Folder) | Responsibility | Public Interface | Allowed `jaeger-*` Dependencies | Owned State under `~/.jaeger` |
|---|---|---|---|---|
| `packages/jaeger-contracts` | Zero-dependency SPI ports, wire envelopes, completion/receipt types, droid ports | `ports`, `types`, `wire`, `completion`, `droid_ports` | None | None |
| `packages/jaeger-loop` | **Core Agent:** `AgentLoop`, turn execution, bounded retries, loop-halt guard, verification receipts, quality gate | `AgentLoop`, `run_turn`, `TurnHarness`, `VerificationReceipt`, `verify_commands` | `contracts`, `events`, `lsp`, `models`, `tools`, `memory`, `reliability` | None (stateless core; state passed via ports) |
| `packages/jaeger-gateway` | Single-fiber control-plane server, `InstanceLayout`, turn wiring, WS/SSE streaming, Hermes compat API | `GatewayServer`, `Runtime`, `runtime_modules/*`, `routes_*`, `compat.hermes` | `acp`, `authority`, `channels`, `checkpoints`, `cognition`, `contracts`, `events`, `loop`, `lsp`, `macos`, `mcp`, `memory`, `models`, `orchestration`, `protocols`, `realtime`, `reliability`, `skills`, `status`, `tools`; optional `presenter`: `avatar`; `business`: `business`; `minecraft`: `embodiment-minecraft`; `personal-life`: `finance`, `shopping`, `travel`; `voice`: `kokoro-tts`, `whisper-stt`; `addons`: `avatar`, `choreography`, `droid`, `hardware`, `satellite`, `vision`, `wake`, `worldview`, `youtube`; `full`: `avatar`, `business`, `choreography`, `droid`, `embodiment-minecraft`, `finance`, `hardware`, `satellite`, `shopping`, `travel`, `vision`, `wake`, `worldview`, `youtube` | `modular_gateway.sqlite3`, `identity.json`, `model_routing.json`, `execution_mode.json`, `approval_mode.json`, `bot_roster.json`, `modules.json`, `vault.db`, `delivery_ledger.sqlite3`, `mobile_bridge.sqlite3`, `document_uploads.sqlite3`, `live_pages.sqlite3`, `rooms.sqlite3`, `webhooks.sqlite3`, `web_push.db`, `peer_links.db`, `run/` |

### 8.2 Core Plumbing

| Package (Folder) | Responsibility | Public Interface | Allowed `jaeger-*` Dependencies | Owned State under `~/.jaeger` |
|---|---|---|---|---|
| `packages/jaeger-authority` | Fail-closed `PolicyEngine`, approval modes, sandbox rules, secret/path inspectors | `PolicyEngine`, `AutonomyMode`, `ApprovalMode`, `HardwareSafetyInspector` | `contracts`, `events` | `authorized_grants.json`, `agent-safety/` |
| `packages/jaeger-reliability` | Error classification, failover decisions, storage/disk guards, soak monitor | `classify_error`, `ErrorDecision`, `StorageGuard`, `SoakMonitor` | `contracts` | `soak_monitor.sqlite3` |
| `packages/jaeger-events` | Replay-safe typed `EventBus` and frame-aligned `StreamingDeltaBatcher` | `EventBus`, `StreamingDeltaBatcher`, event types | `contracts` | In-memory / streamed (persisted via gateway store) |
| `packages/jaeger-checkpoints` | Shadow-Git workspace checkpoints, diffs, and 1-step rollback | `CheckpointManager` | `contracts` | `agent-undo-trash/`, checkpoint refs |
| `packages/jaeger-models` | Provider catalog, cloud CLI/OAuth adapters, `oMLX` residency/eviction, `PreflightGate`, `HybridRoutingConfig`, `ProviderFallbackChain`, `IntelligenceUsageManager` | `CliSubscriptionModel`, `OmlxModel`, `PreflightGate`, `ProviderFallbackChain`, `HybridRoutingConfig`, `IntelligenceUsageManager` | `contracts`, `reliability` | `model_telemetry.sqlite3`, `intelligence_usage.sqlite3`, `cloud_models.json`, `model_visibility.json` |
| `packages/jaeger-tools` | `ToolRegistry`, argument coercion/validation, sandboxed shell/file/web/browser tools, worktree pool | `ToolRegistry`, `ToolResult`, `web_search`, `browser_guard`, `browser_verify`, `WorktreePool` | `contracts`, `authority`, `lsp`, `macos` | `worktree_pool.sqlite3` (when active) |
| `packages/jaeger-memory` | SQLite WAL semantic/episodic memory, `LearningMemoryStore` (`learning_entries`, `persistent_goals`), compaction, PKM intake, wiki | `MemoryStore`, `LearningMemoryStore`, `ContextCompactor`, `UnifiedKnowledge`, `intake` | `contracts`, `authority`, `macos` | `jaeger_memory.sqlite3`, `learning_memory.sqlite3`, `memory_transparency.db`, `intake/`, `MEMORY.md`, `USER.md` |
| `packages/jaeger-skills` | Skill parsing, indexing, retrieval, linting, AST/credential guard, sandbox probe | `SkillStore`, `SkillIndex`, `retrieve_skills`, `SkillSandboxProbe`, `skills_guard` | `contracts` | `skills/` |
| `packages/jaeger-orchestration` | `AssignmentRuntime`, `SubagentOrchestrator`, `SubagentResumeController`, `TaskBoard`, `TaskBoardDispatcher`, `CheckBackStore`, `RoutineStore`, `ResourceGovernor`, `DeepResearchEngine`, `SelfImprovementPipeline` | `AssignmentRuntime`, `SubagentOrchestrator`, `TaskBoard`, `TaskBoardDispatcher`, `ResourceGovernor`, `DeepResearchEngine`, `SelfImprovementPipeline` | `contracts`, `events`, `loop`, `models` | `runtime.sqlite3`, `task_board.sqlite3`, `board.sqlite3`, `check_backs.sqlite3`, `bot_routines.sqlite3`, `mailboxes.sqlite3`, `workflows.sqlite3`, `self_improvement_pipeline.sqlite3`, `roadmaps.sqlite3` |
| `packages/jaeger-cognition` | 24/7 cognitive life loop, `WorldModel`, `CognitiveGraphEngine`, `InitiativeEngine`, `AutoDreamEngine`, routine learning | `WorldModel`, `CognitiveGraphEngine`, `InitiativeEngine`, `AutoDreamEngine` | `contracts`, `memory`, `orchestration` | `world_model.sqlite3`, `cognition_graph.sqlite3`, `cognition_initiative.sqlite3`, `cognition_autodream.sqlite3`, `owner_timeline.sqlite3`, `HEARTBEAT.md` |
| `packages/jaeger-status` | Authoritative module catalog, dependency graph, append-only evidence ledger, and computed maturity/health/impact/repair status | `ModuleCatalog`, `ModuleGraph`, `EvidenceLedger`, `ModuleStatusService`, `StatusEventIngestor` | `contracts` | `module_status.sqlite3` |

### 8.3 Integration & Verification Plumbing

| Package (Folder) | Responsibility | Public Interface | Allowed `jaeger-*` Dependencies | Owned State under `~/.jaeger` |
|---|---|---|---|---|
| `packages/jaeger-acp` | Agent Client Protocol (ACP) JSON-RPC stdio adapter | `AcpClient`, `AcpSession` | `models` | None |
| `packages/jaeger-mcp` | Fail-closed MCP client/server runtime & schema cache | `McpRuntime`, `McpPolicy` | `contracts`, `tools` | `mcp_servers.json`, `mcp_schema_cache.json` |
| `packages/jaeger-lsp` | Post-edit syntax, type, and lint diagnostics | `LspDiagnostics` | `contracts` | None |
| `packages/jaeger-macos` | Serialized AppleEvents/TCC bridges & approval-gated `ComputerUseController` | `ComputerUseController`, Mail/Calendar/Notes/Reminders bridges | `contracts` | `mail_steward/` |
| `packages/jaeger-browser` | Session-scoped browser automation host | Browser session API | None | None |
| `packages/jaeger-channels` | Multi-channel notification & messaging relay + pairing | `ChannelRelay`, `ChannelPairing` | `authority` | `channels.sqlite3`, `channel_pairing.sqlite3` |
| `packages/jaeger-protocols` | AG-UI, A2UI, ACP, and Hive protocol adapters | `ag_ui`, `a2ui`, `hive` | `contracts` | `hive/` (`hive_state.sqlite3`) |
| `packages/jaeger-evals` | Agent, creative, pressure, and maintenance benchmarks | `AgentBenchmark`, `CreativeBenchmark`, `PressureBenchmark` | `tools` | `benchmarks/` |

### 8.4 Optional Add-Ons (Devices, Embodiment, Presentation, Domain Features — Default OFF unless Enabled)

| Package (Folder) | Responsibility | Allowed `jaeger-*` Dependencies | Owned State under `~/.jaeger` |
|---|---|---|---|
| `packages/jaeger-droid` | Host Droid Mode (Insta360 gimbal, full-duplex voice, reflex, sensory gate) | `contracts`, `wake`; optional `voice`: `kokoro-tts` | `droid/`, `droid-speaker.npy` |
| `packages/jaeger-hardware` | JP01 robotics serial bus, L2 `EStopLatch`, `SafetySupervisorDaemon`, servos | `contracts` | `droid/estop.lock` |
| `packages/jaeger-vision` | Rolling frame buffer, `SharedCameraHub`, live vision reasoner | None | None (in-RAM bounded) |
| `packages/jaeger-wake` | Offline wake-word engine & room-standby gate | None | None |
| `packages/jaeger-realtime` | Ambient voice presence & `<ignore>/<reply>` speech gate | None | None |
| `packages/jaeger-whisper-stt` | Local Whisper STT slot engine | None | `models/` |
| `packages/jaeger-kokoro-tts` | Local Kokoro TTS slot engine | None | `models/` |
| `packages/jaeger-avatar` | 2D/3D VRM/GLB/Rive avatar backend & viseme sync | None | `avatars/`, `characters/` |
| `packages/jaeger-choreography` | Keyframe timelines & safety rehearsal validator | None | None |
| `packages/jaeger-satellite` | Edge MCU / ESP32-S3 Opus/PCM & serial/WS bridge | None | None |
| `packages/jaeger-embodiment-minecraft` | Headless Mineflayer bridge & Voyager skill library | None | `minecraft_embodiment.sqlite3`, `minecraft_skills.sqlite3` |
| `packages/jaeger-worldview` | Geospatial Worldview extension (currently fixture-backed) | None | None |
| `packages/jaeger-business` | Autonomous business team roles, spend caps, SOPs | None | `business.sqlite3` |
| `packages/jaeger-finance` | Personal finance ledger, budgets, recurring bills (fail-closed) | None | Finance SQLite (when enabled) |
| `packages/jaeger-shopping` | Price watchlist & warranty/return tracking (fail-closed) | None | Shopping SQLite (when enabled) |
| `packages/jaeger-travel` | Timezone-aware itineraries & packing lists | None | Travel SQLite (when enabled) |
| `packages/jaeger-youtube` | YouTube playlist KB, research packs, OTIO studio & media archive | None | `youtube_references.sqlite3`, `youtube_studio.sqlite3`, `media_archive.sqlite3`, `personal_feed.sqlite3` |
| `packages/jaeger-design-tokens` | Shared UI design tokens (TypeScript/CSS) | None | None |


### 8.5 Declared sibling edges and future `jaeger-contracts` port narrowing

Section 8 lists the sibling `jaeger-*` dependencies declared in each `packages/jaeger-*/pyproject.toml`, including required `dependencies` and `optional-dependencies`. `jaeger-gateway` is the composition root, so its required and optional sibling edges are composition wiring rather than candidates to hide behind a port.

These declared sibling edges are candidates to narrow down to `jaeger-contracts` ports in a future refactor. Each was checked against the current manifests:

- `jaeger-acp` -> `jaeger-models`
- `jaeger-authority` -> `jaeger-events`
- `jaeger-channels` -> `jaeger-authority`
- `jaeger-cognition` -> `jaeger-memory`, `jaeger-orchestration`
- `jaeger-droid` -> `jaeger-wake`; optional `voice`: `jaeger-kokoro-tts`
- `jaeger-evals` -> `jaeger-tools`
- `jaeger-loop` -> `jaeger-events`, `jaeger-lsp`, `jaeger-models`, `jaeger-tools`, `jaeger-memory`, `jaeger-reliability`
- `jaeger-mcp` -> `jaeger-tools`
- `jaeger-memory` -> `jaeger-authority`, `jaeger-macos`
- `jaeger-models` -> `jaeger-reliability`
- `jaeger-orchestration` -> `jaeger-events`, `jaeger-loop`, `jaeger-models`
- `jaeger-tools` -> `jaeger-authority`, `jaeger-lsp`, `jaeger-macos`

Edges that already target only `jaeger-contracts` are not listed. Packages with no declared sibling dependency are not listed.

---

## 9. Rules for Where New Code Goes & How Modules Are Replaced

1. **Where new code goes:**
   - Core turn behavior (retries, loop-halt, verification receipts, quality gates) → `packages/jaeger-loop`.
   - New cross-package interfaces/types → `packages/jaeger-contracts` first.
   - Model adapters, routing, preflight, failover → `packages/jaeger-models` (error classification in `packages/jaeger-reliability`).
   - Assignments, subagents, task board, recovery, deep research, self-improvement → `packages/jaeger-orchestration`.
   - Gateway HTTP/WS routes and runtime wiring → `packages/jaeger-gateway` (keep business logic in the domain package, not in route handlers).
   - Never add code to retired paths (`packages/jaeger-agent`, `packages/jaeger-os`, `jaeger_ai/core/gateway/`).
2. **How a module is replaced:**
   - Implement the replacement against the existing `packages/jaeger-contracts` SPI port (e.g., `ModelPort`, `ToolPort`, `MemoryPort`).
   - Wire the new implementation in `packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/runtime_bootstrap.py` behind a config flag or provider selector.
   - Run `dev/tests/test_package_layering.py` and the package's unit + integration tests before switching the default.
   - Never delete an existing Jaeger feature without archiving it first to `~/Desktop/Jaeger-removed-features-2026-11-16/<feature>/` with a `README.md` and an `INDEX.md` entry.
   - The Gateway owns [Market workflow activation](../WORKFLOW_MARKET.md). `workflow_catalog.py` maps optional native tool packs, HTTP routes and legacy aliases to plugin IDs. Installation alone grants no capability. Settings activates each installed entry through `PluginRuntime`. Keep shared identity, session, resource and approval services in the Gateway.
3. **Planned architectural work (clearly marked as Planned, not yet complete):**
   - **(Planned)** Continue lazy registration for droid, hardware and vision providers.
   - **(Planned)** Closing the end-to-end research → sandbox practice → independent verification → AutoDream skill-promotion loop (`D-03`/`D-04`).
   - **(Planned)** Live qualification of `ComputerUseController` (`A-05`) and realtime voice/screen presence (`jaeger-realtime` + `jaeger-droid`).
   - **(Planned)** Frontend/UI unification.

---

## 10. Documentation Layout, Enforcement & Non-Negotiables

```text
docs/architecture/
├── ARCHITECTURE.md          <- Single authoritative source of truth (this file)
├── PACKAGE_OWNERSHIP.md     <- Supplementary Owns vs. Must-Not-Own summary (defers to ARCHITECTURE.md)
├── CORE_MODULE_MAP.md       <- Supplementary deployment classification (defers to ARCHITECTURE.md)
├── TEST_ARCHITECTURE.md     <- Verification requirements
└── THREAT_MODEL.md          <- Security & authority boundaries
```

### Architecture Drift Guards
- Standalone packages cannot import legacy application internals (`dev/tests/test_package_layering.py`).
- Package READMEs and Section 8 allowed `jaeger-*` dependencies must match declared sibling dependencies (`dev/tests/test_architecture_docs_drift.py`, `scripts/check_architecture_docs_drift.py --check`).
- New persistent stores require an explicit ownership entry in Sections 3 and 8 above.
- New schedulers must justify why existing `TaskBoardDispatcher` / `RoutineStore` infrastructure is insufficient.
- New execution paths must pass through the shared `Authority Kernel` and `AgentLoop` / `SubagentOrchestrator` lifecycle contracts.
- Historical docs (`git show 66bca550d:docs/architecture/ARCHITECTURE.md`) are preserved in git history and must not present superseded module names (`packages/jaeger-agent`, removed `WorkState`) as current.

### Non-Negotiable Platform Requirements
- **Independent & Model-Independent:** Operates without requiring an external agent framework; inference providers are interchangeable. Cloud subscriptions are primary for the droid; local inference is MLX/oMLX only (no Ollama).
- **Persistent & Embedded:** SQLite WAL + in-process `asyncio`; zero mandatory Redis, RabbitMQ, Postgres, or Docker daemons.
- **Resource-Conscious & Offline-Capable:** Engineered for 32 GB Apple Silicon (`ResourceGovernor`, max 1 heavy local model resident at a time).
- **Multi-Agent, Verifiable & Recoverable:** Specialized workers cooperate under one executive, require verified evidence before declaring completion, and reconcile before replay after restarts.
- **Owner-Controlled & Fail-Closed:** External side effects, spending, publishing, and physical hardware motion require explicit owner approval or E-Stop release.
