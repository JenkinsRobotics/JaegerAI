# Core agent

The agent loop, contracts, models, tools, policy, reliability, events and checkpoints.

[Module index](README.md) · [Docs index](../README.md)

## Data flow

1. The Gateway turn runner ([`packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/turn_runner.py`](../../packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/turn_runner.py)) builds the turn context, using [`packages/jaeger-gateway/src/jaeger_gateway/prompt_composer.py`](../../packages/jaeger-gateway/src/jaeger_gateway/prompt_composer.py) for the layered prompt, and starts the `jaeger-loop` agent loop.
2. [`packages/jaeger-loop/src/jaeger_loop/turn.py`](../../packages/jaeger-loop/src/jaeger_loop/turn.py) runs a single turn with per-turn budgets, evidence and middleware. [`packages/jaeger-loop/src/jaeger_loop/loop.py`](../../packages/jaeger-loop/src/jaeger_loop/loop.py) uses only contract ports for models, tools, memory, reliability and events.
3. Before an outgoing provider call, [`packages/jaeger-models/src/jaeger_models/preflight.py`](../../packages/jaeger-models/src/jaeger_models/preflight.py) checks provider cooldowns, the circuit breaker and budget limits.
4. Model tool proposals are normalized by [`packages/jaeger-loop/src/jaeger_loop/tool_calls.py`](../../packages/jaeger-loop/src/jaeger_loop/tool_calls.py). The authority kernel, [`packages/jaeger-authority/src/jaeger_authority/engine.py`](../../packages/jaeger-authority/src/jaeger_authority/engine.py), makes fail-closed policy decisions before actions. Read-only tool calls can run concurrently; mutating calls are serialized.
5. [`packages/jaeger-loop/src/jaeger_loop/quality_gate.py`](../../packages/jaeger-loop/src/jaeger_loop/quality_gate.py) inspects modified Python files before a turn completes, and [`packages/jaeger-loop/src/jaeger_loop/verification_receipt.py`](../../packages/jaeger-loop/src/jaeger_loop/verification_receipt.py) records runner-generated evidence separately from the model's own description. The Gateway tracks file changes with the checkpoints package ([`packages/jaeger-checkpoints/src/jaeger_checkpoints/shadow_manager.py`](../../packages/jaeger-checkpoints/src/jaeger_checkpoints/shadow_manager.py)).

## Failure modes & where to look

| Failure | Where to look |
| --- | --- |
| Model provider is rate-limited, out of credits, signed out or offline | Run `./jaeger model routing check --live`. Check [`packages/jaeger-models/src/jaeger_models/preflight.py`](../../packages/jaeger-models/src/jaeger_models/preflight.py) and [`packages/jaeger-models/src/jaeger_models/fallback_chain.py`](../../packages/jaeger-models/src/jaeger_models/fallback_chain.py). Transient failures retry only the single provider call: [`packages/jaeger-loop/src/jaeger_loop/auto_recovery.py`](../../packages/jaeger-loop/src/jaeger_loop/auto_recovery.py). |
| Turn hangs or never ends | [`packages/jaeger-loop/src/jaeger_loop/liveness.py`](../../packages/jaeger-loop/src/jaeger_loop/liveness.py) aborts wedged turns; [`packages/jaeger-loop/src/jaeger_loop/backstop.py`](../../packages/jaeger-loop/src/jaeger_loop/backstop.py) and [`packages/jaeger-loop/src/jaeger_loop/budget.py`](../../packages/jaeger-loop/src/jaeger_loop/budget.py) bound the turn; [`packages/jaeger-loop/src/jaeger_loop/interrupt.py`](../../packages/jaeger-loop/src/jaeger_loop/interrupt.py) handles cancellation. |
| Tool call is refused or behaves unexpectedly | Check policy in [`packages/jaeger-authority/src/jaeger_authority/engine.py`](../../packages/jaeger-authority/src/jaeger_authority/engine.py), approvals in [`packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/approval_policy.py`](../../packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/approval_policy.py), and tool dispatch in [`packages/jaeger-loop/src/jaeger_loop/safety.py`](../../packages/jaeger-loop/src/jaeger_loop/safety.py). List enabled tools with `./jaeger tools`. |
| Agent says work is done but evidence disagrees | Check [`packages/jaeger-loop/src/jaeger_loop/verification_receipt.py`](../../packages/jaeger-loop/src/jaeger_loop/verification_receipt.py) and the Live Work receipts served by [`packages/jaeger-gateway/src/jaeger_gateway/routes_work_live.py`](../../packages/jaeger-gateway/src/jaeger_gateway/routes_work_live.py). |
| Need to review or undo file changes | [`packages/jaeger-checkpoints/src/jaeger_checkpoints/shadow_manager.py`](../../packages/jaeger-checkpoints/src/jaeger_checkpoints/shadow_manager.py) provides shadow-Git checkpoints and rollback. |
| Unexpected error during a turn | Read `~/.jaeger/logs/gateway.log` and run `./jaeger doctor --json` and `./jaeger status`. |

## `jaeger-contracts`

**What it does.** Zero-dependency SPI ports, wire envelopes, completion, status and live-work types.

**Key entry points and files.**

- [`packages/jaeger-contracts/src/jaeger_contracts/__init__.py`](../../packages/jaeger-contracts/src/jaeger_contracts/__init__.py)
- [`packages/jaeger-contracts/src/jaeger_contracts/ports.py`](../../packages/jaeger-contracts/src/jaeger_contracts/ports.py)
- [`packages/jaeger-contracts/src/jaeger_contracts/wire.py`](../../packages/jaeger-contracts/src/jaeger_contracts/wire.py)
- [`packages/jaeger-contracts/src/jaeger_contracts/live_work.py`](../../packages/jaeger-contracts/src/jaeger_contracts/live_work.py)
- [`packages/jaeger-contracts/README.md`](../../packages/jaeger-contracts/README.md): package README.

**How it connects.** Foundation layer. Every other package may depend on it; it depends on no Jaeger package.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-contracts/tests
```

## `jaeger-loop`

**What it does.** Core agent loop: AgentLoop, middleware chain, turn state, cancellation and verification.

**Key entry points and files.**

- [`packages/jaeger-loop/src/jaeger_loop/__init__.py`](../../packages/jaeger-loop/src/jaeger_loop/__init__.py)
- [`packages/jaeger-loop/src/jaeger_loop/loop.py`](../../packages/jaeger-loop/src/jaeger_loop/loop.py)
- [`packages/jaeger-loop/src/jaeger_loop/turn.py`](../../packages/jaeger-loop/src/jaeger_loop/turn.py)
- [`packages/jaeger-loop/README.md`](../../packages/jaeger-loop/README.md): package README.

**How it connects.** Built on jaeger-contracts ports; the Gateway wires it into turns.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-loop/tests
```

## `jaeger-models`

**What it does.** Model catalog, provider adapters, hybrid routing, preflight and fallback.

**Key entry points and files.**

- [`packages/jaeger-models/src/jaeger_models/__init__.py`](../../packages/jaeger-models/src/jaeger_models/__init__.py)
- [`packages/jaeger-models/src/jaeger_models/router.py`](../../packages/jaeger-models/src/jaeger_models/router.py)
- [`packages/jaeger-models/src/jaeger_models/hybrid_routing.py`](../../packages/jaeger-models/src/jaeger_models/hybrid_routing.py)
- [`packages/jaeger-models/src/jaeger_models/providers.py`](../../packages/jaeger-models/src/jaeger_models/providers.py)
- [`packages/jaeger-models/src/jaeger_models/providers_ollama.py`](../../packages/jaeger-models/src/jaeger_models/providers_ollama.py)
- [`packages/jaeger-models/src/jaeger_models/omlx.py`](../../packages/jaeger-models/src/jaeger_models/omlx.py)
- [`packages/jaeger-models/src/jaeger_models/fallback_chain.py`](../../packages/jaeger-models/src/jaeger_models/fallback_chain.py)
- [`packages/jaeger-models/README.md`](../../packages/jaeger-models/README.md): package README.

**How it connects.** Implements the contracts ModelPort. See ADR 0004 for the cloud-default and local-model decision.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-models/tests
```

## `jaeger-tools`

**What it does.** Tool registry, editors, repo map, worktrees and sandboxed shell.

**Key entry points and files.**

- [`packages/jaeger-tools/src/jaeger_tools/__init__.py`](../../packages/jaeger-tools/src/jaeger_tools/__init__.py)
- [`packages/jaeger-tools/src/jaeger_tools/tool_registry.py`](../../packages/jaeger-tools/src/jaeger_tools/tool_registry.py)
- [`packages/jaeger-tools/src/jaeger_tools/registry.py`](../../packages/jaeger-tools/src/jaeger_tools/registry.py)
- [`packages/jaeger-tools/README.md`](../../packages/jaeger-tools/README.md): package README.

**How it connects.** Implements the contracts ToolPort; runs under jaeger-authority policy.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-tools/tests
```

## `jaeger-authority`

**What it does.** Fail-closed PolicyEngine, inspectors and sandbox backends.

**Key entry points and files.**

- [`packages/jaeger-authority/src/jaeger_authority/__init__.py`](../../packages/jaeger-authority/src/jaeger_authority/__init__.py)
- [`packages/jaeger-authority/src/jaeger_authority/engine.py`](../../packages/jaeger-authority/src/jaeger_authority/engine.py)
- [`packages/jaeger-authority/src/jaeger_authority/sandbox.py`](../../packages/jaeger-authority/src/jaeger_authority/sandbox.py)
- [`packages/jaeger-authority/README.md`](../../packages/jaeger-authority/README.md): package README.

**How it connects.** Decides whether a tool call or side effect may run; approval and security policy are protected areas.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-authority/tests
```

## `jaeger-reliability`

**What it does.** Error classification, failover, tool-call repair and storage guard.

**Key entry points and files.**

- [`packages/jaeger-reliability/src/jaeger_reliability/__init__.py`](../../packages/jaeger-reliability/src/jaeger_reliability/__init__.py)
- [`packages/jaeger-reliability/src/jaeger_reliability/engine.py`](../../packages/jaeger-reliability/src/jaeger_reliability/engine.py)
- [`packages/jaeger-reliability/src/jaeger_reliability/errors.py`](../../packages/jaeger-reliability/src/jaeger_reliability/errors.py)
- [`packages/jaeger-reliability/README.md`](../../packages/jaeger-reliability/README.md): package README.

**How it connects.** Used by the loop and Gateway to classify failures and choose recovery.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-reliability/tests
```

## `jaeger-events`

**What it does.** Typed EventBus, streaming delta batcher and telemetry.

**Key entry points and files.**

- [`packages/jaeger-events/src/jaeger_events/__init__.py`](../../packages/jaeger-events/src/jaeger_events/__init__.py)
- [`packages/jaeger-events/src/jaeger_events/bus.py`](../../packages/jaeger-events/src/jaeger_events/bus.py)
- [`packages/jaeger-events/src/jaeger_events/batcher.py`](../../packages/jaeger-events/src/jaeger_events/batcher.py)
- [`packages/jaeger-events/README.md`](../../packages/jaeger-events/README.md): package README.

**How it connects.** Carries typed events between packages; the Gateway streams them to clients.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-events/tests
```

## `jaeger-checkpoints`

**What it does.** Shadow-Git workspace checkpoints, diffs and rollback.

**Key entry points and files.**

- [`packages/jaeger-checkpoints/src/jaeger_checkpoints/__init__.py`](../../packages/jaeger-checkpoints/src/jaeger_checkpoints/__init__.py)
- [`packages/jaeger-checkpoints/src/jaeger_checkpoints/shadow_manager.py`](../../packages/jaeger-checkpoints/src/jaeger_checkpoints/shadow_manager.py)
- [`packages/jaeger-checkpoints/README.md`](../../packages/jaeger-checkpoints/README.md): package README.

**How it connects.** Lets agent edits be reviewed and rolled back without touching the user's Git history.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-checkpoints/tests
```

Layering rule: standalone packages never import `jaeger_ai`, `jaeger_agent` or `jaeger_os`, enforced by [`dev/tests/test_package_layering.py`](../../dev/tests/test_package_layering.py). See [ADR 0002](../adr/0002-package-layering-and-contracts-ports.md).
