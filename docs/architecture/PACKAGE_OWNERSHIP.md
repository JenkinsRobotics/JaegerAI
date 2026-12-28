# JaegerAI Package Ownership Contract (`Owns` vs. `Must Not Own`)

> **Source of truth:** [ARCHITECTURE.md](ARCHITECTURE.md) is the single authoritative specification for repo structure, core agent vs. plumbing, and module ownership. This file is a supplementary quick-reference table.


Enforces **JaegerTemplate Law 1** (*one copy of every truth*), **Law 2** (*nervous-system layering enforced in CI*), and **AetherStudio's One Canonical Engine** rule across JaegerAI.

| Package / Surface | Owns | Must Not Own |
| :--- | :--- | :--- |
| `packages/jaeger-contracts` | Pure protocols, wire types, port interfaces, SI-unit dataclasses | Any runtime logic, I/O, or imports of other Jaeger packages |
| `packages/jaeger-authority` | Fail-closed policy engine, `HardwareSafetyInspector`, approval gates, sandbox rules | Tool implementations, UI presentation, model calls |
| `packages/jaeger-loop` | `AgentLoop`, middleware chain, `DomainToolsetRouter` (`<= 24` schemas/turn), `CancelScope`, turn compaction | Gateway HTTP routes, SQLite schemas, vendor hardware drivers |
| `packages/jaeger-evals` | Trajectory evaluators, compaction verifier, 60-case behavioral consistency eval suite | Production runtime state, model keys |
| `packages/jaeger-models` | `ModelPort` adapters, hybrid routing, local MLX/llama.cpp/Ollama residency | Prompt business rules, tool registries, UI state |
| `packages/jaeger-memory` | SQLite WAL state memory, FTS5 search, persistent learning, context compaction | HTTP endpoints, hardware state |
| `packages/jaeger-cognition` | Identity profile, owner model, world model, `SpatialScene` room landmarks, affect cues, initiative loop | Direct actuator dispatch, UI layout |
| `packages/jaeger-hardware` | Durable `EStopLatch`, `SafetySupervisorDaemon`, `DeviceRegistry`, `PowerManager`, `AnimatronicBustDriver`, `MobilityController`, `ServoCalibrationWizard` | LLM prompts, agent loop, `jaeger_ai` imports |
| `packages/jaeger-droid` | `NativeFullDuplexAudio`, `HostDroidEmbodiment` (gimbal gestures + predictive tracking), `DroidReflexController`, `HeadlessVoiceService`, `SleepAwareSupervisor`, `InterruptionCoordinator` | Gateway HTTP server, Studio UI state, `jaeger_ai` imports |
| `packages/jaeger-vision` | `RollingFrameBuffer`, `SharedCameraHub`, `CameraStream` auto-reconnect, `LiveVisionReasoner`, `PresenceSentry` | Gimbal motion actuation, audio playback |
| `packages/jaeger-wake` | Pre-STT offline wake-word engine (Sherpa-ONNX / OpenWakeWord) & room-standby gate | Full-turn Whisper STT, LLM routing |
| `packages/jaeger-choreography` | Chassis-agnostic keyframe timelines, BPM beat sequencer, `rehearse_clip()` static safety validator | Direct serial/USB drivers, cloud calls |
| `packages/jaeger-satellite` | Edge MCU / ESP32-S3 Opus/PCM & CRC32 serial/WS protocol, `ClosedLoopStallGuard`, `SatelliteRegistry` | Core Gateway session store, desktop UI |
| `packages/jaeger-macos` | Serialized `osascript` AppleEvents runner, TCC helpers, Mail/Calendar/Reminders/Notes/Messages/HomeKit/Contacts/Photos/Music bridges | Cross-platform business logic, agent loop |
| `packages/jaeger-gateway` | Canonical backend server, single `InstanceLayout` state root (`~/.jaeger`), `prompt_composer`, `diagnostics_service`, `multimodal_turn`, domain route modules | Duplicate UI state, legacy `jaeger_agent` / `jaeger_os` imports |
| `jaeger_ai/interfaces/{studio,nexus}` | Thin desktop/web presentation & macOS host-media bridge projecting canonical Gateway truth | Second copies of session/hardware truth, duplicate agent loops |
