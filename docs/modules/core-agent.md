# Core agent

The agent loop, contracts, models, tools, policy, reliability, events and checkpoints.

[Module index](README.md) · [Docs index](../README.md)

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
