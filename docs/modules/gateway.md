# Gateway and API

The single control-plane server that every client talks to.

[Module index](README.md) · [Docs index](../README.md)

## Data flow

1. The Gateway starts from `./jaeger start` (see [`jaeger_ai/cli.py`](../../jaeger_ai/cli.py)). It takes a single-instance lock per state directory ([`packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/instance_lock.py`](../../packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/instance_lock.py)), and [`packages/jaeger-gateway/src/jaeger_gateway/server.py`](../../packages/jaeger-gateway/src/jaeger_gateway/server.py) composes the modular packages through [`packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/runtime_bootstrap.py`](../../packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/runtime_bootstrap.py).
2. Nexus, the Mac app and the CLI connect to the loopback Gateway on port 33418 by default. Browser users sign in through [`packages/jaeger-gateway/src/jaeger_gateway/web_login.py`](../../packages/jaeger-gateway/src/jaeger_gateway/web_login.py). Chat, session and approval requests use HTTP routes or the canonical WebSocket `/v1/rpc/ws` in [`packages/jaeger-gateway/src/jaeger_gateway/routes_canonical_ws.py`](../../packages/jaeger-gateway/src/jaeger_gateway/routes_canonical_ws.py), which authorizes each method.
3. Chat turns go to [`packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/turn_runner.py`](../../packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/turn_runner.py), which runs the core agent (see [core agent](core-agent.md#data-flow)). Conversation and session history is stored in `modular_gateway.sqlite3` under the state directory.
4. Responses and tool activity stream back through [`packages/jaeger-gateway/src/jaeger_gateway/stream.py`](../../packages/jaeger-gateway/src/jaeger_gateway/stream.py), which supports SSE replay from a `Last-Event-ID` cursor. Live Work is served separately by the owner-only `GET /v1/work/live` route in [`packages/jaeger-gateway/src/jaeger_gateway/routes_work_live.py`](../../packages/jaeger-gateway/src/jaeger_gateway/routes_work_live.py).

## Failure modes & where to look

| Failure | Where to look |
| --- | --- |
| Gateway does not start or stops during startup | `~/.jaeger/logs/gateway.log`; if startup deadlocked, `~/.jaeger/logs/gateway-startup-watchdog.log` holds thread stacks written by [`packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/startup_watchdog.py`](../../packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/startup_watchdog.py). Check the lock in [`packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/instance_lock.py`](../../packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/instance_lock.py) for a second Gateway on the same state directory. |
| Clients show the Gateway as offline | Run `./jaeger status`, `./jaeger doctor --json` and `./jaeger stack status`, and check `GET /health` on port 33418. |
| Browser gets 401 or returns to sign-in | [`packages/jaeger-gateway/src/jaeger_gateway/web_login.py`](../../packages/jaeger-gateway/src/jaeger_gateway/web_login.py); reset the web login with `./jaeger web-password`. |
| Gateway serves no WebUI or a stale one | [`jaeger_ai/webui.py`](../../jaeger_ai/webui.py) locates the build under `~/.cache/jaeger/web`. Rebuild with [`scripts/build-webui.py`](../../scripts/build-webui.py). |
| Live updates stop or miss events | [`packages/jaeger-gateway/src/jaeger_gateway/stream.py`](../../packages/jaeger-gateway/src/jaeger_gateway/stream.py) for SSE replay; [`packages/jaeger-gateway/src/jaeger_gateway/routes_work_live.py`](../../packages/jaeger-gateway/src/jaeger_gateway/routes_work_live.py) returns 403 without owner or diagnostics access and 503 when the Live Work feed is not initialized. |
| Wrong state directory or unclear hardware status | [`packages/jaeger-gateway/src/jaeger_gateway/diagnostics_service.py`](../../packages/jaeger-gateway/src/jaeger_gateway/diagnostics_service.py); run `./jaeger config` to inspect active paths. |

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
