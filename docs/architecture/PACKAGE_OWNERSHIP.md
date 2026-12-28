# JaegerAI Package Ownership Contract (`Owns` vs. `Must Not Own`)

> **Source of truth:** [ARCHITECTURE.md](ARCHITECTURE.md) is the single authoritative specification for repo structure, core agent vs. plumbing, and module ownership. This file is a supplementary quick-reference table covering all 40 `packages/jaeger-*` packages and thin client surfaces.

Enforces **JaegerTemplate Law 1** (*one copy of every truth*), **Law 2** (*nervous-system layering enforced in CI*), and **AetherStudio's One Canonical Engine** rule across JaegerAI.

## Core Agent & Contracts

| Package / Surface | Owns | Must Not Own |
| :--- | :--- | :--- |
| `packages/jaeger-contracts` | Pure zero-dependency SPI protocols (`ModelPort`, `ToolPort`, `MemoryPort`, `EventPort`, `ModuleStatusPort`), wire types, completion/receipt types, SI-unit dataclasses | Any runtime logic, I/O, or imports of other Jaeger packages |
| `packages/jaeger-loop` | **Core Agent:** `AgentLoop`, `run_turn`, `TurnHarness`, middleware chain, `DomainToolsetRouter`, `CancelScope`, loop-halt guard, `VerificationReceipt`, quality gate | Gateway HTTP routes, SQLite schemas, vendor hardware drivers |
| `packages/jaeger-gateway` | Canonical single-fiber control-plane server, `InstanceLayout` state root (`~/.jaeger`), `prompt_composer`, `diagnostics_service`, `multimodal_turn`, domain route modules, `compat.hermes` adapter | Duplicate UI state, legacy `jaeger_agent` / `jaeger_os` imports |

## Core Plumbing

| Package / Surface | Owns | Must Not Own |
| :--- | :--- | :--- |
| `packages/jaeger-authority` | Fail-closed `PolicyEngine`, `HardwareSafetyInspector`, approval modes, grant persistence (`authorized_grants.json`), macOS seatbelt sandbox rules | Tool implementations, UI presentation, model calls |
| `packages/jaeger-reliability` | Error classification (`classify_error`, `ErrorDecision`), failover decisions, `StorageGuard`, `SoakMonitor` (`soak_monitor.sqlite3`) | Model provider SDKs, HTTP route handlers |
| `packages/jaeger-events` | Replay-safe typed `EventBus`, `StreamingDeltaBatcher`, canonical event types | Direct SQLite persistence, UI rendering |
| `packages/jaeger-checkpoints` | Shadow-Git workspace checkpoints (`CheckpointManager`), diffs, 1-step rollback (`agent-undo-trash/`) | Agent turn loop, Gateway HTTP routes |
| `packages/jaeger-models` | `ModelPort` adapters, hybrid routing, cloud CLI/OAuth adapters, local MLX/oMLX residency & eviction (MLX/oMLX only; Ollama is disallowed), `PreflightGate`, `ProviderFallbackChain`, `IntelligenceUsageManager` | Prompt business rules, tool registries, UI state, Ollama runtime support |
| `packages/jaeger-tools` | `ToolRegistry`, argument coercion/validation, sandboxed shell/file/web/browser tools, `WorktreePool` | Policy bypasses, Gateway HTTP server |
| `packages/jaeger-memory` | SQLite WAL semantic/episodic memory (`jaeger_memory.sqlite3`), `LearningMemoryStore` (`learning_memory.sqlite3`), `ContextCompactor`, `UnifiedKnowledge`, PKM intake | HTTP endpoints, hardware state |
| `packages/jaeger-skills` | Skill parsing, indexing, retrieval (`SkillStore`, `SkillIndex`, `retrieve_skills`), AST/credential guard, `SkillSandboxProbe` | Gateway session store, direct model inference |
| `packages/jaeger-orchestration` | `AssignmentRuntime`, `SubagentOrchestrator`, `SubagentResumeController`, `TaskBoard`, `TaskBoardDispatcher`, `CheckBackStore`, `RoutineStore`, `ResourceGovernor`, `DeepResearchEngine`, `SelfImprovementPipeline` | Direct UI rendering, hardware drivers |
| `packages/jaeger-cognition` | 24/7 cognitive life loop, identity/owner model, `WorldModel`, `CognitiveGraphEngine`, `InitiativeEngine`, `AutoDreamEngine`, routine learning | Direct actuator dispatch, UI layout |
| `packages/jaeger-status` | Authoritative module catalog, dependency graph (`ModuleGraph`), append-only evidence ledger (`~/.jaeger/module_status.sqlite3`), computed maturity/health/impact/repair status (`ModuleStatusService`, `StatusEventIngestor`) | Hand-set `set_status` mutators, Gateway HTTP routing, `jaeger_ai` imports |

## Integration & Verification Plumbing

| Package / Surface | Owns | Must Not Own |
| :--- | :--- | :--- |
| `packages/jaeger-acp` | Agent Client Protocol (ACP) JSON-RPC stdio adapter (`AcpClient`, `AcpSession`) | Gateway session store, authority policy |
| `packages/jaeger-mcp` | Fail-closed MCP client/server runtime (`McpRuntime`, `McpPolicy`) & schema cache (`mcp_servers.json`, `mcp_schema_cache.json`) | Unapproved tool execution, UI state |
| `packages/jaeger-lsp` | Post-edit syntax, type, and lint diagnostics (`LspDiagnostics`) | Workspace mutations, agent loop |
| `packages/jaeger-macos` | Serialized `osascript` AppleEvents runner, TCC helpers, approval-gated `ComputerUseController`, Mail/Calendar/Reminders/Notes/Messages/HomeKit/Contacts/Photos/Music bridges | Cross-platform business logic, agent loop |
| `packages/jaeger-browser` | Session-scoped browser automation host | Gateway auth, agent turn loop |
| `packages/jaeger-channels` | Multi-channel notification & messaging relay + pairing (`ChannelRelay`, `ChannelPairing`, `channels.sqlite3`) | Primary agent identity, model routing |
| `packages/jaeger-protocols` | AG-UI, A2UI, ACP, and Hive protocol adapters (`hive_state.sqlite3`) | Core Gateway session store, UI layout |
| `packages/jaeger-evals` | Agent, creative, pressure, and maintenance benchmarks (`AgentBenchmark`, `CreativeBenchmark`, `PressureBenchmark`) | Production runtime state, model keys |

## Optional Add-Ons (Default OFF Unless Enabled)

| Package / Surface | Owns | Must Not Own |
| :--- | :--- | :--- |
| `packages/jaeger-droid` | Host Droid Mode (`NativeFullDuplexAudio`, `HostDroidEmbodiment`, `DroidReflexController`, `HeadlessVoiceService`, `SleepAwareSupervisor`, `InterruptionCoordinator`) | Gateway HTTP server, UI state, `jaeger_ai` imports |
| `packages/jaeger-hardware` | Durable `EStopLatch` (`droid/estop.lock`), `SafetySupervisorDaemon`, JP01 serial bus, `DeviceRegistry`, `PowerManager`, `AnimatronicBustDriver`, `MobilityController` | LLM prompts, agent loop, `jaeger_ai` imports |
| `packages/jaeger-vision` | `RollingFrameBuffer`, `SharedCameraHub`, `CameraStream` auto-reconnect, `LiveVisionReasoner`, `PresenceSentry` | Gimbal motion actuation, audio playback |
| `packages/jaeger-wake` | Pre-STT offline wake-word engine & room-standby gate | Full-turn Whisper STT, LLM routing |
| `packages/jaeger-realtime` | Ambient voice presence & `<ignore>/<reply>` speech gate | Primary session store, authority policy |
| `packages/jaeger-whisper-stt` | Local Whisper STT slot engine | LLM routing, Gateway HTTP server |
| `packages/jaeger-kokoro-tts` | Local Kokoro neural TTS slot engine | LLM routing, Gateway HTTP server |
| `packages/jaeger-avatar` | 2D/3D VRM/GLB/Rive avatar backend & viseme sync (`avatars/`, `characters/`) | Primary agent authority, Gateway session store |
| `packages/jaeger-choreography` | Chassis-agnostic keyframe timelines, BPM beat sequencer, `rehearse_clip()` static safety validator | Direct serial/USB drivers, cloud calls |
| `packages/jaeger-satellite` | Edge MCU / ESP32-S3 Opus/PCM & CRC32 serial/WS protocol, `ClosedLoopStallGuard`, `SatelliteRegistry` | Core Gateway session store, desktop UI |
| `packages/jaeger-embodiment-minecraft` | Headless Mineflayer bridge & Voyager skill library (`minecraft_embodiment.sqlite3`, `minecraft_skills.sqlite3`) | Core agent loop, Gateway auth |
| `packages/jaeger-worldview` | Geospatial Worldview extension (currently fixture-backed) | Core Gateway session store, unrelated domain state |
| `packages/jaeger-business` | Autonomous business team roles, spend caps, SOPs (`business.sqlite3`) | Unapproved spending, Gateway auth |
| `packages/jaeger-finance` | Personal finance ledger, budgets, recurring bills (fail-closed) | Unapproved external transactions, Gateway auth |
| `packages/jaeger-shopping` | Price watchlist & warranty/return tracking (fail-closed) | Unapproved purchases, Gateway auth |
| `packages/jaeger-travel` | Timezone-aware itineraries & packing lists | Unapproved bookings, Gateway auth |
| `packages/jaeger-youtube` | YouTube playlist KB, research packs, OTIO studio & media archive (`youtube_references.sqlite3`, `youtube_studio.sqlite3`, `media_archive.sqlite3`) | Unapproved publishing, core agent loop |
| `packages/jaeger-design-tokens` | Shared UI design tokens (TypeScript/CSS) | Backend runtime logic, Python dependencies |

## Thin Client Surfaces

| Package / Surface | Owns | Must Not Own |
| :--- | :--- | :--- |
| `frontend/nexus/` | Canonical Nexus WebUI (React/TypeScript) projecting canonical Gateway state over same-origin HTTP/WS | Second copies of session/hardware truth, direct SQLite access, backend business logic |
| `apps/{macos,ios}` | Thin native macOS and iOS client shells projecting canonical Gateway state and host media bridges | Second copies of session/hardware truth, duplicate agent loops, direct SQLite writes |
