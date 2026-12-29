# Jaeger module guides

One guide per major domain. Together they cover all 40 packages under `packages/`. Each package also keeps its own generated README, for example [jaeger-loop](../../packages/jaeger-loop/README.md); the package map is in the root [ARCHITECTURE.md](../../ARCHITECTURE.md), and ownership rules are in [PACKAGE_OWNERSHIP.md](../architecture/PACKAGE_OWNERSHIP.md).

Start with [Getting started](../getting-started.md) if you have not installed Jaeger yet. Decisions behind the structure are recorded in the [ADR index](../adr/README.md).

| Guide | Domain | Packages |
| --- | --- | --- |
| [Core agent](core-agent.md) | The agent loop, contracts, models, tools, policy, reliability, events and checkpoints. | `jaeger-contracts`, `jaeger-loop`, `jaeger-models`, `jaeger-tools`, `jaeger-authority`, `jaeger-reliability`, `jaeger-events`, `jaeger-checkpoints` |
| [Gateway and API](gateway.md) | The single control-plane server that every client talks to. | `jaeger-gateway` |
| [Voice and realtime](voice-realtime.md) | Wake word, speech-to-text, text-to-speech, voice presence and Droid Mode. | `jaeger-realtime`, `jaeger-wake`, `jaeger-whisper-stt`, `jaeger-kokoro-tts`, `jaeger-droid` |
| [Memory, skills and knowledge](memory-knowledge.md) | Persistent memory, skill playbooks and the YouTube knowledge base. | `jaeger-memory`, `jaeger-skills`, `jaeger-youtube` |
| [Orchestration and cognition](orchestration-cognition.md) | Subagents, task boards, Live Work, and background cognition. | `jaeger-orchestration`, `jaeger-cognition` |
| [UI, tokens and host bridges](ui-and-host.md) | Design tokens, browser runtime, avatar and the macOS host adapter, plus the client surfaces. | `jaeger-design-tokens`, `jaeger-browser`, `jaeger-avatar`, `jaeger-macos` |
| [Status, evals and diagnostics](status-evals-diagnostics.md) | Computed module status, benchmarks and post-edit diagnostics. | `jaeger-status`, `jaeger-evals`, `jaeger-lsp` |
| [Integrations and protocols](integrations.md) | ACP, MCP, protocol adapters and messaging channels. | `jaeger-acp`, `jaeger-mcp`, `jaeger-protocols`, `jaeger-channels` |
| [Embodiment, hardware and vision](embodiment-hardware.md) | Robotics hardware, cameras, choreography, satellites, Minecraft and Worldview. | `jaeger-hardware`, `jaeger-vision`, `jaeger-choreography`, `jaeger-satellite`, `jaeger-embodiment-minecraft`, `jaeger-worldview` |
| [Personal and business domains](personal-domains.md) | Optional, approval-gated domain add-ons. | `jaeger-business`, `jaeger-finance`, `jaeger-shopping`, `jaeger-travel` |

Packages covered: 40 of 40.

Related: [Getting started](../getting-started.md), [ADRs](../adr/README.md), [Methods adopted](../architecture/METHODS-ADOPTED.md), [architecture specification](../architecture/ARCHITECTURE.md).
