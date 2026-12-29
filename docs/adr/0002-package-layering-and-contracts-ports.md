# 0002. Package layering and jaeger-contracts ports

- **Status:** Accepted
- **Date:** Packages folded into one repo on 2026-11-23 (`f8078d56f`); layering ratchet and contracts split on 2026-11-24 (`1952c2e96`); clean-slate modular baseline on 2026-11-25 (`966fd4235`).
- **Sources:** root [`ARCHITECTURE.md`](../../ARCHITECTURE.md) §2; [`AGENTS.md`](../../AGENTS.md) Golden Rule 2; [`docs/architecture/PACKAGE_OWNERSHIP.md`](../architecture/PACKAGE_OWNERSHIP.md); git history.

## Context

A single large runtime made boundaries hard to see and easy to cross. Jaeger needed packages that can be built, tested and replaced on their own.

## Decision

The backend is 40 standalone packages under `packages/jaeger-*`. `jaeger-contracts` is the zero-dependency foundation of SPI ports (`ModelPort`, `ToolPort`, `StateMemoryPort`, `EventBusPort`, `PolicyPort`, `SandboxPort`, `EmbodimentPort` and others) and wire types. Higher layers depend on contracts. The Gateway sits on top and composes the others; packages expose ports and do not import the Gateway. Standalone packages never import `jaeger_ai`, `jaeger_agent` or `jaeger_os`.

## Consequences

- Layering is enforced by [`dev/tests/test_package_layering.py`](../../dev/tests/test_package_layering.py).
- Sibling `jaeger-*` dependencies must be declared in each package's `pyproject.toml`; the docs drift check compares those declarations with the package READMEs and Section 8 of the architecture specification.
- The Gateway must stay thin: routes delegate to domain packages, and shared types go in `jaeger-contracts`.
- File-size and health limits are ratcheted by [`scripts/check_health.py`](../../scripts/check_health.py).

## Evidence in the code

- [`packages/jaeger-contracts/src/jaeger_contracts/ports.py`](../../packages/jaeger-contracts/src/jaeger_contracts/ports.py)
- [Module guides](../modules/README.md)
