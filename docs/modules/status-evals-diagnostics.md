# Status, evals and diagnostics

Computed module status, benchmarks and post-edit diagnostics.

[Module index](README.md) · [Docs index](../README.md)

## `jaeger-status`

**What it does.** Module catalog, dependency graph, evidence ledger and computed status.

**Key entry points and files.**

- [`packages/jaeger-status/src/jaeger_status/__init__.py`](../../packages/jaeger-status/src/jaeger_status/__init__.py)
- [`packages/jaeger-status/src/jaeger_status/service.py`](../../packages/jaeger-status/src/jaeger_status/service.py)
- [`packages/jaeger-status/src/jaeger_status/ledger.py`](../../packages/jaeger-status/src/jaeger_status/ledger.py)
- [`packages/jaeger-status/README.md`](../../packages/jaeger-status/README.md): package README.

**How it connects.** Computes module health from evidence; feeds status views and Live Work.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-status/tests
```

## `jaeger-evals`

**What it does.** Agent, creative, pressure and maintenance benchmarks.

**Key entry points and files.**

- [`packages/jaeger-evals/src/jaeger_evals/__init__.py`](../../packages/jaeger-evals/src/jaeger_evals/__init__.py)
- [`packages/jaeger-evals/src/jaeger_evals/agent_benchmark.py`](../../packages/jaeger-evals/src/jaeger_evals/agent_benchmark.py)
- [`packages/jaeger-evals/README.md`](../../packages/jaeger-evals/README.md): package README.

**How it connects.** Offline evaluation; ./jaeger verify evals runs the eval tier.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-evals/tests
```

## `jaeger-lsp`

**What it does.** Post-edit syntax, type and lint diagnostics.

**Key entry points and files.**

- [`packages/jaeger-lsp/src/jaeger_lsp/__init__.py`](../../packages/jaeger-lsp/src/jaeger_lsp/__init__.py)
- [`packages/jaeger-lsp/src/jaeger_lsp/diagnostics.py`](../../packages/jaeger-lsp/src/jaeger_lsp/diagnostics.py)
- [`packages/jaeger-lsp/src/jaeger_lsp/manager.py`](../../packages/jaeger-lsp/src/jaeger_lsp/manager.py)
- [`packages/jaeger-lsp/README.md`](../../packages/jaeger-lsp/README.md): package README.

**How it connects.** Checks edits after tools change files; does not mutate the workspace.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-lsp/tests
```

Layering rule: standalone packages never import `jaeger_ai`, `jaeger_agent` or `jaeger_os`, enforced by [`dev/tests/test_package_layering.py`](../../dev/tests/test_package_layering.py). See [ADR 0002](../adr/0002-package-layering-and-contracts-ports.md).
