# Orchestration and cognition

Subagents, task boards, Live Work, and background cognition.

[Module index](README.md) · [Docs index](../README.md)

## `jaeger-orchestration`

**What it does.** Subagents, assignments, task board, routines, resource governor and the Live Work snapshot.

**Key entry points and files.**

- [`packages/jaeger-orchestration/src/jaeger_orchestration/__init__.py`](../../packages/jaeger-orchestration/src/jaeger_orchestration/__init__.py)
- [`packages/jaeger-orchestration/src/jaeger_orchestration/orchestrator.py`](../../packages/jaeger-orchestration/src/jaeger_orchestration/orchestrator.py)
- [`packages/jaeger-orchestration/src/jaeger_orchestration/task_board.py`](../../packages/jaeger-orchestration/src/jaeger_orchestration/task_board.py)
- [`packages/jaeger-orchestration/src/jaeger_orchestration/live_work.py`](../../packages/jaeger-orchestration/src/jaeger_orchestration/live_work.py)
- [`packages/jaeger-orchestration/README.md`](../../packages/jaeger-orchestration/README.md): package README.

**How it connects.** Owns multi-agent work and builds the Live Work snapshot served by the Gateway (ADR 0005).

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-orchestration/tests
```

## `jaeger-cognition`

**What it does.** World model, identity and owner model, life loop and AutoDream.

**Key entry points and files.**

- [`packages/jaeger-cognition/src/jaeger_cognition/__init__.py`](../../packages/jaeger-cognition/src/jaeger_cognition/__init__.py)
- [`packages/jaeger-cognition/src/jaeger_cognition/life_loop.py`](../../packages/jaeger-cognition/src/jaeger_cognition/life_loop.py)
- [`packages/jaeger-cognition/src/jaeger_cognition/world_model.py`](../../packages/jaeger-cognition/src/jaeger_cognition/world_model.py)
- [`packages/jaeger-cognition/README.md`](../../packages/jaeger-cognition/README.md): package README.

**How it connects.** Background cognition under the resource governor; never dispatches actuators directly.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-cognition/tests
```

Layering rule: standalone packages never import `jaeger_ai`, `jaeger_agent` or `jaeger_os`, enforced by [`dev/tests/test_package_layering.py`](../../dev/tests/test_package_layering.py). See [ADR 0002](../adr/0002-package-layering-and-contracts-ports.md).
