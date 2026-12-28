# Core module refactor map

> **Source of truth:** [ARCHITECTURE.md](ARCHITECTURE.md) is the single authoritative specification for repo structure, core agent vs. plumbing, and module ownership. This file is a supplementary deployment summary.


Package names below use the `jaeger-` prefix. This is the intended deployment boundary aligned with [ARCHITECTURE.md Section 8](ARCHITECTURE.md#8-backend-module-catalog-40-standalone-packages); see [the master 0.0.9 → 0.1.0 Roadmap](../ROADMAP.md) and the [16-domain JMA package index](../api/domains.md) for the authoritative breakdown of all 40 `jaeger-*` packages. Several add-on packages are currently hard dependencies of the Gateway. An installed wheel does not mean its capabilities are enabled.

| Classification | Packages |
|---|---|
| Core agent & contracts | contracts, gateway, loop |
| Core plumbing | authority, checkpoints, cognition, events, memory, models, orchestration, reliability, skills, status, tools |
| Integration & verification plumbing | acp, browser, channels, evals, lsp, macos, mcp, protocols |
| Optional add-ons | avatar, business, choreography, design-tokens, droid, embodiment-minecraft, finance, hardware, kokoro-tts, realtime, satellite, shopping, travel, vision, wake, whisper-stt, worldview, youtube |

Move optional startup and public routes out of the shared embodiment bootstrap as each feature gets a real lifecycle. The OS-level E-Stop authority remains available independently of optional Droid controls. Keep the existing ResourceGovernor as the authority for model admission. Native and Nexus/Studio compatibility paths can be removed when no supported consumers remain. The working tree’s separate guest-profile work and scratch directories are outside this migration.

## WebUI contract

The same-origin browser uses the generated `jaeger-gateway-v1` contract over `/v1/rpc/ws`.

| Surface | Gateway operation |
|---|---|
| Discovery and reconnection | `client.hello`, `runtime.describe`, `session.events.since` |
| Chat and history | `session.list`, `session.create`, `session.resume`, `session.mutate` |
| Turns and attachments | `prompt.submit` with stable `input_id` and typed `attachments`, `prompt.stop`, `prompt.steer`, `prompt.queue_replace` with execution-generation fencing |
| Approvals | `request.open`, `request.cancel`, `request.respond`. The Gateway currently handles approval decisions. Clarification responses still need a runtime handler. |
| Models and settings | `/v1/models`, `/v1/models/providers`, `/v1/models/select`, `/v1/models/routing`, `/v1/identity`, `/v1/memory/facts`, `/v1/permissions/rules`, `/v1/diagnostics` |
| Agents and connections | `/v1/bots`, `/v1/acp/agents`, `/v1/tools`, `/v1/skills`, `/v1/mcp/servers`, `/v1/channels/status` |
| Library and routines | `/v1/artifacts`, `/v1/artifacts/file`, `/v1/sessions/{session_id}/jobs` |
| Notifications and extensions | Canonical request events, persisted approval listings, `GET /v1/extensions`, `PUT /v1/extensions/{id}`, and `runtime.describe` |

Missing endpoints surface as errors in live mode. The preview entry is the only consumer of mock REST and WebSocket data.

## Extension state

The Gateway owns the extension manifest and persisted enablement. Its manifest exposes `id`, `label`, `description`, `default_enabled`, `installed`, `enabled`, `healthy`, `routes`, `tools`, and `detail`. The mutation accepts an explicit boolean `enabled` and returns the current manifest after applying the change. Unimplemented or unavailable extensions cannot be enabled. A frontend contribution mounts only after the Gateway confirms enablement and unmounts when the extension is disabled. Enabling an extension never authorizes a hardware action, external side effect, or E-Stop release.

## Hermes Agent v1 findings

The reference checkout was at tag `v1.0.0` (`2e0157dd`). Jaeger already has a bounded fallback chain, a per-provider cooldown registry, and a Gateway execution-generation fence. Extend these through the existing provider, loop, and Gateway interfaces while retaining one run owner.

| Priority | Behavior to adopt | Jaeger change and proof |
|---|---|---|
| 1 | [Fallback-chain readiness checks](https://github.com/NousResearch/hermes-agent/blob/v1.0.0/hermes_cli/fallback_check.py) | Extend the existing fallback chain and provider telemetry with a read-only readiness report for every route. Distinguish missing credentials, unsupported transport, context limits and rate limits. Keep inference probes opt-in and respect the configured cost and model residency policy. |
| 2 | [Provider stream attempt fencing](https://github.com/NousResearch/hermes-agent/blob/v1.0.0/agent/stream_single_writer.py) | Add an attempt token below the existing execution-generation fence. Verify a timed-out provider's late chunks cannot append after fallback starts, including reasoning and tool-call fragments. Keep one canonical execution record. |
| 3 | [Batch tool-call normalization](https://github.com/NousResearch/hermes-agent/blob/v1.0.0/agent/tool_call_batches.py) | Normalize at provider ingress before persisting the newly received assistant turn. Test stable IDs and schema shapes over parallel calls, malformed arguments, duplicate IDs, and transport changes. Keep each call on Jaeger's existing authority path. |
| 4 | [Durable subagent continuation](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.0) | Extend the existing ACP dispatch outcome and Gateway run journal with a continuation receipt. Verify a child can be resumed in its original worktree across restart. Surface ambiguous external tool outcomes for review before retry. |

Use one compatibility suite across MLX/oMLX local servers, OpenAI-compatible APIs, and Anthropic (Ollama is disallowed). Start with recorded provider frames for timeouts, truncated streams, and parallel tool calls. Qualify individual providers with opt-in live runs that assert the requested model answered, the persisted transcript is complete, and each tool side effect ran once. Browser reconnect tests cover Gateway admission and replay. Provider qualification has its own gate.
