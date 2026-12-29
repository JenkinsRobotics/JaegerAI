# Jaeger Modular Architecture (JMA) — 16 Domains & 40 Packages

Generated against `0.0.9-dev` commit `ac71cb1f6`. Single source of truth: [`registry.json`](registry.json).
Total packages: **40** (**38** Python manifests + **2** non-Python packages: `jaeger-browser`, `jaeger-design-tokens`).
Total tracked API doors: **803** (**663** runtime-verified).

| Domain | Primary Packages | Doors | Registered / Handled / Referenced | Stubs |
| --- | --- | ---: | ---: | ---: |
| **Intelligence** | `jaeger-cognition`, `jaeger-loop`, `jaeger-models` | 18 | 17 | 0 |
| **Perception** | `jaeger-browser`, `jaeger-vision`, `jaeger-wake`, `jaeger-whisper-stt` | 12 | 8 | 0 |
| **Memory** | `jaeger-checkpoints`, `jaeger-memory` | 65 | 65 | 4 |
| **Learning** | `jaeger-evals` | 8 | 8 | 3 |
| **Communication** | `jaeger-channels`, `jaeger-protocols` | 43 | 43 | 9 |
| **Personality** | `jaeger-avatar`, `jaeger-kokoro-tts` | 46 | 28 | 1 |
| **Decision-making** | `jaeger-orchestration` | 53 | 53 | 42 |
| **Skills & Tools** | `jaeger-mcp`, `jaeger-skills`, `jaeger-tools` | 62 | 62 | 12 |
| **Automation** | `jaeger-finance`, `jaeger-reliability`, `jaeger-shopping`, `jaeger-travel` | 21 | 21 | 1 |
| **Motor control** | `jaeger-choreography`, `jaeger-droid`, `jaeger-embodiment-minecraft` | 0 | 0 | 0 |
| **Hardware** | `jaeger-hardware`, `jaeger-macos` | 4 | 4 | 0 |
| **Interfaces** | `jaeger-acp`, `jaeger-design-tokens`, `jaeger-gateway`, `jaeger-lsp`, `jaeger-worldview` | 307 | 241 | 8 |
| **Connectivity** | `jaeger-realtime`, `jaeger-satellite`, `jaeger-youtube` | 34 | 16 | 9 |
| **Storage** | `jaeger-contracts` | 71 | 71 | 5 |
| **Security** | `jaeger-authority` | 35 | 21 | 11 |
| **Observability** | `jaeger-business`, `jaeger-events`, `jaeger-status` | 24 | 24 | 1 |

## Domain Notes

### Intelligence
- **Packages:** `jaeger-cognition`, `jaeger-loop`, `jaeger-models`
- **Doors (18):** honest_error: 1, registered: 17

### Perception
- **Packages:** `jaeger-browser`, `jaeger-vision`, `jaeger-wake`, `jaeger-whisper-stt`
- **Doors (12):** honest_error: 4, registered: 8

### Memory
- **Packages:** `jaeger-checkpoints`, `jaeger-memory`
- **Doors (65):** handled: 33, referenced_in_source: 7, registered: 25

### Learning
- **Packages:** `jaeger-evals`
- **Doors (8):** handled: 4, registered: 4

### Communication
- **Packages:** `jaeger-channels`, `jaeger-protocols`
- **Doors (43):** handled: 25, referenced_in_source: 1, registered: 17

### Personality
- **Packages:** `jaeger-avatar`, `jaeger-kokoro-tts`
- **Doors (46):** absent: 3, handled: 7, registered: 21, unsupported: 15

### Decision-making
- **Packages:** `jaeger-orchestration`
- **Doors (53):** handled: 3, referenced_in_source: 2, registered: 48
- **Boundary note:** Owned by `jaeger-orchestration` (governor, routines, board, assignment runtime), enforced through `jaeger-authority` approval gates.

### Skills & Tools
- **Packages:** `jaeger-mcp`, `jaeger-skills`, `jaeger-tools`
- **Doors (62):** handled: 20, referenced_in_source: 2, registered: 40

### Automation
- **Packages:** `jaeger-finance`, `jaeger-reliability`, `jaeger-shopping`, `jaeger-travel`
- **Doors (21):** handled: 4, referenced_in_source: 1, registered: 16

### Motor control
- **Packages:** `jaeger-choreography`, `jaeger-droid`, `jaeger-embodiment-minecraft`
- **Doors (0):** none

### Hardware
- **Packages:** `jaeger-hardware`, `jaeger-macos`
- **Doors (4):** referenced_in_source: 4

### Interfaces
- **Packages:** `jaeger-acp`, `jaeger-design-tokens`, `jaeger-gateway`, `jaeger-lsp`, `jaeger-worldview`
- **Doors (307):** absent: 10, handled: 90, honest_error: 16, policy_blocked: 12, referenced_in_source: 58, registered: 93, unsupported: 28

### Connectivity
- **Packages:** `jaeger-realtime`, `jaeger-satellite`, `jaeger-youtube`
- **Doors (34):** honest_error: 18, registered: 16

### Storage
- **Packages:** `jaeger-contracts`
- **Doors (71):** handled: 15, referenced_in_source: 14, registered: 42
- **Boundary note:** Shared schemas/ports live in `jaeger-contracts`; SQLite WAL persistence is currently distributed across `jaeger-memory`, `jaeger-checkpoints`, and `jaeger-gateway/store.py`.

### Security
- **Packages:** `jaeger-authority`
- **Doors (35):** absent: 1, handled: 4, honest_error: 3, registered: 17, unsupported: 10
- **Boundary note:** Owned by `jaeger-authority` (fail-closed policy engine, sandboxes, privacy/redaction, destructive-command detectors) with gateway auth/vault modules in `jaeger-gateway`.

### Observability
- **Packages:** `jaeger-business`, `jaeger-events`, `jaeger-status`
- **Doors (24):** handled: 1, registered: 23

## Package Dependency Edges (Declared `pyproject.toml`)

- `jaeger_acp` -> `jaeger_models` (Interfaces -> Intelligence)
- `jaeger_authority` -> `jaeger_contracts` (Security -> Storage)
- `jaeger_authority` -> `jaeger_events` (Security -> Observability)
- `jaeger_channels` -> `jaeger_authority` (Communication -> Security)
- `jaeger_checkpoints` -> `jaeger_contracts` (Memory -> Storage)
- `jaeger_cognition` -> `jaeger_contracts` (Intelligence -> Storage)
- `jaeger_cognition` -> `jaeger_memory` (Intelligence -> Memory)
- `jaeger_cognition` -> `jaeger_orchestration` (Intelligence -> Decision-making)
- `jaeger_droid` -> `jaeger_contracts` (Motor control -> Storage)
- `jaeger_droid` -> `jaeger_wake` (Motor control -> Perception)
- `jaeger_evals` -> `jaeger_tools` (Learning -> Skills & Tools)
- `jaeger_events` -> `jaeger_contracts` (Observability -> Storage)
- `jaeger_hardware` -> `jaeger_contracts` (Hardware -> Storage)
- `jaeger_loop` -> `jaeger_contracts` (Intelligence -> Storage)
- `jaeger_loop` -> `jaeger_events` (Intelligence -> Observability)
- `jaeger_loop` -> `jaeger_lsp` (Intelligence -> Interfaces)
- `jaeger_loop` -> `jaeger_memory` (Intelligence -> Memory)
- `jaeger_loop` -> `jaeger_models` (Intelligence -> Intelligence)
- `jaeger_loop` -> `jaeger_reliability` (Intelligence -> Automation)
- `jaeger_loop` -> `jaeger_tools` (Intelligence -> Skills & Tools)
- `jaeger_lsp` -> `jaeger_contracts` (Interfaces -> Storage)
- `jaeger_macos` -> `jaeger_contracts` (Hardware -> Storage)
- `jaeger_mcp` -> `jaeger_contracts` (Skills & Tools -> Storage)
- `jaeger_mcp` -> `jaeger_tools` (Skills & Tools -> Skills & Tools)
- `jaeger_memory` -> `jaeger_authority` (Memory -> Security)
- `jaeger_memory` -> `jaeger_contracts` (Memory -> Storage)
- `jaeger_memory` -> `jaeger_macos` (Memory -> Hardware)
- `jaeger_models` -> `jaeger_contracts` (Intelligence -> Storage)
- `jaeger_models` -> `jaeger_reliability` (Intelligence -> Automation)
- `jaeger_orchestration` -> `jaeger_contracts` (Decision-making -> Storage)
- `jaeger_orchestration` -> `jaeger_events` (Decision-making -> Observability)
- `jaeger_orchestration` -> `jaeger_loop` (Decision-making -> Intelligence)
- `jaeger_orchestration` -> `jaeger_models` (Decision-making -> Intelligence)
- `jaeger_protocols` -> `jaeger_contracts` (Communication -> Storage)
- `jaeger_reliability` -> `jaeger_contracts` (Automation -> Storage)
- `jaeger_skills` -> `jaeger_contracts` (Skills & Tools -> Storage)
- `jaeger_status` -> `jaeger_contracts` (Observability -> Storage)
- `jaeger_tools` -> `jaeger_authority` (Skills & Tools -> Security)
- `jaeger_tools` -> `jaeger_contracts` (Skills & Tools -> Storage)
- `jaeger_tools` -> `jaeger_lsp` (Skills & Tools -> Interfaces)
- `jaeger_tools` -> `jaeger_macos` (Skills & Tools -> Hardware)
