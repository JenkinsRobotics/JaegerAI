# JaegerAI — Master System Architecture

> **Classification:** Single authoritative master topology and ownership contract (`Target: JaegerAI 0.1.0+`).
> **Scope:** Committed platform architecture and source-traced boundaries. For product scope see [PRODUCT](../PRODUCT.md) and [operating rules](../../AGENTS.md). Security and verification details belong in [THREAT_MODEL](THREAT_MODEL.md), [TEST_ARCHITECTURE](TEST_ARCHITECTURE.md), [PACKAGE_OWNERSHIP](PACKAGE_OWNERSHIP.md), and [CORE_MODULE_MAP](CORE_MODULE_MAP.md). Update this specification when a boundary changes; do not fork competing master diagrams in feature guides.

---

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

## 6. Package Inventory (39 Standalone Packages)

Tracked directories under `packages/` (client roots: `apps/macos`, `apps/ios`, `frontend/nexus`). Standalone packages under `packages/jaeger-*` MUST NEVER import `jaeger_ai`, `jaeger_agent`, or `jaeger_os` (enforced by `dev/tests/test_package_layering.py`).

- **Turn & Contracts (9):** [gateway](../../packages/jaeger-gateway), [loop](../../packages/jaeger-loop), [authority](../../packages/jaeger-authority), [contracts](../../packages/jaeger-contracts), [events](../../packages/jaeger-events), [protocols](../../packages/jaeger-protocols), [checkpoints](../../packages/jaeger-checkpoints), [reliability](../../packages/jaeger-reliability), [evals](../../packages/jaeger-evals)
- **Reasoning & Work (6):** [cognition](../../packages/jaeger-cognition), [memory](../../packages/jaeger-memory), [models](../../packages/jaeger-models), [orchestration](../../packages/jaeger-orchestration), [skills](../../packages/jaeger-skills), [worldview](../../packages/jaeger-worldview)
- **Tools & Integrations (7):** [acp](../../packages/jaeger-acp), [browser](../../packages/jaeger-browser), [channels](../../packages/jaeger-channels), [lsp](../../packages/jaeger-lsp), [macos](../../packages/jaeger-macos), [mcp](../../packages/jaeger-mcp), [tools](../../packages/jaeger-tools)
- **Devices & Presentation (12):** [avatar](../../packages/jaeger-avatar), [choreography](../../packages/jaeger-choreography), [design-tokens](../../packages/jaeger-design-tokens), [droid](../../packages/jaeger-droid), [embodiment-minecraft](../../packages/jaeger-embodiment-minecraft), [hardware](../../packages/jaeger-hardware), [kokoro-tts](../../packages/jaeger-kokoro-tts), [realtime](../../packages/jaeger-realtime), [satellite](../../packages/jaeger-satellite), [vision](../../packages/jaeger-vision), [wake](../../packages/jaeger-wake), [whisper-stt](../../packages/jaeger-whisper-stt)
- **Domain Features (5):** [business](../../packages/jaeger-business), [finance](../../packages/jaeger-finance), [shopping](../../packages/jaeger-shopping), [travel](../../packages/jaeger-travel), [youtube](../../packages/jaeger-youtube)

---

## 7. Documentation Layout, Enforcement & Non-Negotiables

```text
docs/architecture/
├── ARCHITECTURE.md          <- Single master specification (this file)
├── PACKAGE_OWNERSHIP.md     <- Package ownership & layering
├── CORE_MODULE_MAP.md       <- Source-code mapping
├── TEST_ARCHITECTURE.md     <- Verification requirements
└── THREAT_MODEL.md          <- Security & authority boundaries
```

### Architecture Drift Guards
- Standalone packages cannot import legacy application internals (`dev/tests/test_package_layering.py`).
- New persistent stores require an explicit ownership entry in Section 3 above.
- New schedulers must justify why existing `TaskBoardDispatcher` / `RoutineStore` infrastructure is insufficient.
- New execution paths must pass through the shared `Authority Kernel` and `AgentLoop` / `SubagentOrchestrator` lifecycle contracts.
- Historical docs (`git show 66bca550d:docs/architecture/ARCHITECTURE.md`) are preserved in git history and must not present superseded module names (`packages/jaeger-agent`, removed `WorkState`) as current.

### Non-Negotiable Platform Requirements
- **Independent & Model-Independent:** Operates without requiring an external agent framework; inference providers are interchangeable.
- **Persistent & Embedded:** SQLite WAL + in-process `asyncio`; zero mandatory Redis, RabbitMQ, Postgres, or Docker daemons.
- **Resource-Conscious & Offline-Capable:** Engineered for 32 GB Apple Silicon (`ResourceGovernor`, max 1 heavy local model resident at a time).
- **Multi-Agent, Verifiable & Recoverable:** Specialized workers cooperate under one executive, require verified evidence before declaring completion, and reconcile before replay after restarts.
- **Owner-Controlled & Fail-Closed:** External side effects, spending, publishing, and physical hardware motion require explicit owner approval or E-Stop release.
