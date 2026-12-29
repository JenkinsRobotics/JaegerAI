# Personal and business domains

Optional, approval-gated domain add-ons.

[Module index](README.md) · [Docs index](../README.md)

## `jaeger-business`

**What it does.** Business team roles, budgets and approval gates.

**Key entry points and files.**

- [`packages/jaeger-business/src/jaeger_business/__init__.py`](../../packages/jaeger-business/src/jaeger_business/__init__.py)
- [`packages/jaeger-business/src/jaeger_business/team.py`](../../packages/jaeger-business/src/jaeger_business/team.py)
- [`packages/jaeger-business/README.md`](../../packages/jaeger-business/README.md): package README.

**How it connects.** Optional domain; spending needs approval.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-business/tests
```

## `jaeger-finance`

**What it does.** Personal finance ledger, budgets and bill alerts.

**Key entry points and files.**

- [`packages/jaeger-finance/src/jaeger_finance/__init__.py`](../../packages/jaeger-finance/src/jaeger_finance/__init__.py)
- [`packages/jaeger-finance/src/jaeger_finance/store.py`](../../packages/jaeger-finance/src/jaeger_finance/store.py)
- [`packages/jaeger-finance/src/jaeger_finance/analyzer.py`](../../packages/jaeger-finance/src/jaeger_finance/analyzer.py)
- [`packages/jaeger-finance/README.md`](../../packages/jaeger-finance/README.md): package README.

**How it connects.** Optional domain; fails closed on external transactions.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-finance/tests
```

## `jaeger-shopping`

**What it does.** Price watchlist and warranty/return ledger.

**Key entry points and files.**

- [`packages/jaeger-shopping/src/jaeger_shopping/__init__.py`](../../packages/jaeger-shopping/src/jaeger_shopping/__init__.py)
- [`packages/jaeger-shopping/src/jaeger_shopping/store.py`](../../packages/jaeger-shopping/src/jaeger_shopping/store.py)
- [`packages/jaeger-shopping/src/jaeger_shopping/monitor.py`](../../packages/jaeger-shopping/src/jaeger_shopping/monitor.py)
- [`packages/jaeger-shopping/README.md`](../../packages/jaeger-shopping/README.md): package README.

**How it connects.** Optional domain; fails closed on purchases.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-shopping/tests
```

## `jaeger-travel`

**What it does.** Itineraries and packing lists.

**Key entry points and files.**

- [`packages/jaeger-travel/src/jaeger_travel/__init__.py`](../../packages/jaeger-travel/src/jaeger_travel/__init__.py)
- [`packages/jaeger-travel/src/jaeger_travel/planner.py`](../../packages/jaeger-travel/src/jaeger_travel/planner.py)
- [`packages/jaeger-travel/src/jaeger_travel/store.py`](../../packages/jaeger-travel/src/jaeger_travel/store.py)
- [`packages/jaeger-travel/README.md`](../../packages/jaeger-travel/README.md): package README.

**How it connects.** Optional domain; bookings need approval.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-travel/tests
```

Layering rule: standalone packages never import `jaeger_ai`, `jaeger_agent` or `jaeger_os`, enforced by [`dev/tests/test_package_layering.py`](../../dev/tests/test_package_layering.py). See [ADR 0002](../adr/0002-package-layering-and-contracts-ports.md).
