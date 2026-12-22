# Jaeger Modular Architecture (JMA) — 16 Domains & 35 Packages

Generated against `0.0.9-dev` commit `a1a2cbc7b`. Single source of truth: [`registry.json`](registry.json).
Total packages: **35** (**33** Python manifests + **2** non-Python packages: `jaeger-browser`, `jaeger-design-tokens`).
Total tracked API doors: **803** (**0** runtime-verified).

| Domain | Primary Packages | Doors | Registered / Handled / Referenced | Stubs |
| --- | --- | ---: | ---: | ---: |
| **Intelligence** | `jaeger-cognition`, `jaeger-loop`, `jaeger-models` | 18 | 17 | 0 |
| **Perception** | `jaeger-browser`, `jaeger-vision`, `jaeger-wake`, `jaeger-whisper-stt` | 12 | 8 | 0 |
| **Memory** | `jaeger-checkpoints`, `jaeger-memory` | 65 | 57 | 4 |
| **Learning** | `jaeger-evals` | 8 | 5 | 3 |
| **Communication** | `jaeger-channels`, `jaeger-protocols` | 43 | 33 | 9 |
| **Personality** | `jaeger-avatar`, `jaeger-kokoro-tts` | 46 | 27 | 1 |
| **Decision-making** | `jaeger-orchestration` | 53 | 5 | 42 |
| **Skills & Tools** | `jaeger-mcp`, `jaeger-skills`, `jaeger-tools` | 62 | 48 | 12 |
| **Automation** | `jaeger-reliability` | 21 | 18 | 1 |
| **Motor control** | `jaeger-choreography`, `jaeger-droid`, `jaeger-embodiment-minecraft` | 0 | 0 | 0 |
| **Hardware** | `jaeger-hardware`, `jaeger-macos` | 4 | 0 | 0 |
| **Interfaces** | `jaeger-acp`, `jaeger-design-tokens`, `jaeger-gateway`, `jaeger-lsp` | 307 | 166 | 8 |
| **Connectivity** | `jaeger-realtime`, `jaeger-satellite`, `jaeger-youtube` | 34 | 13 | 9 |
| **Storage** | `jaeger-contracts` | 71 | 54 | 5 |
| **Security** | `jaeger-authority` | 35 | 19 | 11 |
| **Observability** | `jaeger-business`, `jaeger-events` | 24 | 23 | 1 |

## Domain Notes

### Intelligence
- **Packages:** `jaeger-cognition`, `jaeger-loop`, `jaeger-models`
- **Doors (18):** honest_error: 1, registered: 17

### Perception
- **Packages:** `jaeger-browser`, `jaeger-vision`, `jaeger-wake`, `jaeger-whisper-stt`
- **Doors (12):** honest_error: 4, registered: 8

### Memory
- **Packages:** `jaeger-checkpoints`, `jaeger-memory`
- **Doors (65):** absent: 7, handled: 31, method_mismatch: 1, referenced_in_source: 2, registered: 24

### Learning
- **Packages:** `jaeger-evals`
- **Doors (8):** absent: 3, handled: 1, registered: 4

### Communication
- **Packages:** `jaeger-channels`, `jaeger-protocols`
- **Doors (43):** absent: 7, handled: 19, method_mismatch: 3, registered: 14

### Personality
- **Packages:** `jaeger-avatar`, `jaeger-kokoro-tts`
- **Doors (46):** absent: 4, handled: 6, registered: 21, unsupported: 15

### Decision-making
- **Packages:** `jaeger-orchestration`
- **Doors (53):** absent: 1, handled: 3, method_mismatch: 1, referenced_in_source: 1, registered: 1, unregistered: 46
- **Boundary note:** Owned by `jaeger-orchestration` (governor, routines, board, assignment runtime), enforced through `jaeger-authority` approval gates.

### Skills & Tools
- **Packages:** `jaeger-mcp`, `jaeger-skills`, `jaeger-tools`
- **Doors (62):** absent: 14, handled: 8, registered: 40

### Automation
- **Packages:** `jaeger-reliability`
- **Doors (21):** absent: 2, handled: 2, registered: 16, unsupported: 1

### Motor control
- **Packages:** `jaeger-choreography`, `jaeger-droid`, `jaeger-embodiment-minecraft`
- **Doors (0):** none

### Hardware
- **Packages:** `jaeger-hardware`, `jaeger-macos`
- **Doors (4):** absent: 4

### Interfaces
- **Packages:** `jaeger-acp`, `jaeger-design-tokens`, `jaeger-gateway`, `jaeger-lsp`
- **Doors (307):** absent: 56, handled: 69, honest_error: 16, method_mismatch: 7, policy_blocked: 12, referenced_in_source: 13, registered: 84, unregistered: 2, unsupported: 48

### Connectivity
- **Packages:** `jaeger-realtime`, `jaeger-satellite`, `jaeger-youtube`
- **Doors (34):** honest_error: 12, method_mismatch: 9, registered: 13

### Storage
- **Packages:** `jaeger-contracts`
- **Doors (71):** absent: 16, handled: 11, method_mismatch: 1, referenced_in_source: 2, registered: 41
- **Boundary note:** Shared schemas/ports live in `jaeger-contracts`; SQLite WAL persistence is currently distributed across `jaeger-memory`, `jaeger-checkpoints`, and `jaeger-gateway/store.py`.

### Security
- **Packages:** `jaeger-authority`
- **Doors (35):** absent: 9, handled: 3, honest_error: 2, method_mismatch: 2, registered: 16, unsupported: 3
- **Boundary note:** Owned by `jaeger-authority` (fail-closed policy engine, sandboxes, privacy/redaction, destructive-command detectors) with gateway auth/vault modules in `jaeger-gateway`.

### Observability
- **Packages:** `jaeger-business`, `jaeger-events`
- **Doors (24):** absent: 1, registered: 23

## Package Dependency Edges (Declared `pyproject.toml`)

- `jaeger_authority` -> `jaeger_contracts` (Security -> Storage)
- `jaeger_checkpoints` -> `jaeger_contracts` (Memory -> Storage)
- `jaeger_cognition` -> `jaeger_contracts` (Intelligence -> Storage)
- `jaeger_droid` -> `jaeger_contracts` (Motor control -> Storage)
- `jaeger_events` -> `jaeger_contracts` (Observability -> Storage)
- `jaeger_hardware` -> `jaeger_contracts` (Hardware -> Storage)
- `jaeger_loop` -> `jaeger_contracts` (Intelligence -> Storage)
- `jaeger_loop` -> `jaeger_events` (Intelligence -> Observability)
- `jaeger_loop` -> `jaeger_memory` (Intelligence -> Memory)
- `jaeger_loop` -> `jaeger_models` (Intelligence -> Intelligence)
- `jaeger_loop` -> `jaeger_reliability` (Intelligence -> Automation)
- `jaeger_loop` -> `jaeger_tools` (Intelligence -> Skills & Tools)
- `jaeger_lsp` -> `jaeger_contracts` (Interfaces -> Storage)
- `jaeger_macos` -> `jaeger_contracts` (Hardware -> Storage)
- `jaeger_mcp` -> `jaeger_contracts` (Skills & Tools -> Storage)
- `jaeger_memory` -> `jaeger_authority` (Memory -> Security)
- `jaeger_memory` -> `jaeger_contracts` (Memory -> Storage)
- `jaeger_memory` -> `jaeger_macos` (Memory -> Hardware)
- `jaeger_models` -> `jaeger_contracts` (Intelligence -> Storage)
- `jaeger_orchestration` -> `jaeger_contracts` (Decision-making -> Storage)
- `jaeger_orchestration` -> `jaeger_events` (Decision-making -> Observability)
- `jaeger_orchestration` -> `jaeger_loop` (Decision-making -> Intelligence)
- `jaeger_protocols` -> `jaeger_contracts` (Communication -> Storage)
- `jaeger_reliability` -> `jaeger_contracts` (Automation -> Storage)
- `jaeger_skills` -> `jaeger_contracts` (Skills & Tools -> Storage)
- `jaeger_tools` -> `jaeger_authority` (Skills & Tools -> Security)
- `jaeger_tools` -> `jaeger_contracts` (Skills & Tools -> Storage)
