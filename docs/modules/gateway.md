# Gateway and API

The single control-plane server that every client talks to.

[Module index](README.md) · [Docs index](../README.md)

## `jaeger-gateway`

**What it does.** HTTP/WS/SSE control plane, auth, sessions, turn wiring and the Hermes compatibility adapter.

**Key entry points and files.**

- [`packages/jaeger-gateway/src/jaeger_gateway/__init__.py`](../../packages/jaeger-gateway/src/jaeger_gateway/__init__.py)
- [`packages/jaeger-gateway/src/jaeger_gateway/server.py`](../../packages/jaeger-gateway/src/jaeger_gateway/server.py)
- [`packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/runtime_bootstrap.py`](../../packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/runtime_bootstrap.py)
- [`packages/jaeger-gateway/src/jaeger_gateway/routes_work_live.py`](../../packages/jaeger-gateway/src/jaeger_gateway/routes_work_live.py)
- [`packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/adapter.py`](../../packages/jaeger-gateway/src/jaeger_gateway/compat/hermes/adapter.py)
- [`packages/jaeger-gateway/SETTINGS.md`](../../packages/jaeger-gateway/SETTINGS.md)
- [`packages/jaeger-gateway/README.md`](../../packages/jaeger-gateway/README.md): package README.

**How it connects.** Top of the backend: composes the other packages. Must stay thin; routes delegate to domain packages. Listens on 127.0.0.1:33418 by default.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-gateway/tests
```

Layering rule: standalone packages never import `jaeger_ai`, `jaeger_agent` or `jaeger_os`, enforced by [`dev/tests/test_package_layering.py`](../../dev/tests/test_package_layering.py). See [ADR 0002](../adr/0002-package-layering-and-contracts-ports.md).
