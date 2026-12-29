# Integrations and protocols

ACP, MCP, protocol adapters and messaging channels.

[Module index](README.md) · [Docs index](../README.md)

## `jaeger-acp`

**What it does.** Agent Client Protocol stdio client, worktree isolation and bridge.

**Key entry points and files.**

- [`packages/jaeger-acp/src/jaeger_acp/__init__.py`](../../packages/jaeger-acp/src/jaeger_acp/__init__.py)
- [`packages/jaeger-acp/src/jaeger_acp/client.py`](../../packages/jaeger-acp/src/jaeger_acp/client.py)
- [`packages/jaeger-acp/src/jaeger_acp/bridge.py`](../../packages/jaeger-acp/src/jaeger_acp/bridge.py)
- [`packages/jaeger-acp/README.md`](../../packages/jaeger-acp/README.md): package README.

**How it connects.** Connects editor agents; ./jaeger acp continuation inspects an interrupted ACP run.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-acp/tests
```

## `jaeger-mcp`

**What it does.** MCP client/server runtime, policy and schema cache.

**Key entry points and files.**

- [`packages/jaeger-mcp/src/jaeger_mcp/__init__.py`](../../packages/jaeger-mcp/src/jaeger_mcp/__init__.py)
- [`packages/jaeger-mcp/src/jaeger_mcp/client.py`](../../packages/jaeger-mcp/src/jaeger_mcp/client.py)
- [`packages/jaeger-mcp/src/jaeger_mcp/server.py`](../../packages/jaeger-mcp/src/jaeger_mcp/server.py)
- [`packages/jaeger-mcp/README.md`](../../packages/jaeger-mcp/README.md): package README.

**How it connects.** Fail-closed MCP access; unapproved tool execution is refused.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-mcp/tests
```

## `jaeger-protocols`

**What it does.** AG-UI, A2UI, ACP and Hive protocol adapters.

**Key entry points and files.**

- [`packages/jaeger-protocols/src/jaeger_protocols/__init__.py`](../../packages/jaeger-protocols/src/jaeger_protocols/__init__.py)
- [`packages/jaeger-protocols/src/jaeger_protocols/interop.py`](../../packages/jaeger-protocols/src/jaeger_protocols/interop.py)
- [`packages/jaeger-protocols/src/jaeger_protocols/hive.py`](../../packages/jaeger-protocols/src/jaeger_protocols/hive.py)
- [`packages/jaeger-protocols/README.md`](../../packages/jaeger-protocols/README.md): package README.

**How it connects.** Translates external agent protocols to Gateway contracts.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-protocols/tests
```

## `jaeger-channels`

**What it does.** Multi-channel messaging relay and pairing.

**Key entry points and files.**

- [`packages/jaeger-channels/src/jaeger_channels/__init__.py`](../../packages/jaeger-channels/src/jaeger_channels/__init__.py)
- [`packages/jaeger-channels/src/jaeger_channels/relay.py`](../../packages/jaeger-channels/src/jaeger_channels/relay.py)
- [`packages/jaeger-channels/src/jaeger_channels/pairing.py`](../../packages/jaeger-channels/src/jaeger_channels/pairing.py)
- [`packages/jaeger-channels/README.md`](../../packages/jaeger-channels/README.md): package README.

**How it connects.** ./jaeger channels status or setup connects Telegram, Discord, Slack or iMessage.

**How to test it.** From the repository root:

```bash
~/.jaeger/venv/bin/python -B -m pytest --import-mode=importlib packages/jaeger-channels/tests
```

Layering rule: standalone packages never import `jaeger_ai`, `jaeger_agent` or `jaeger_os`, enforced by [`dev/tests/test_package_layering.py`](../../dev/tests/test_package_layering.py). See [ADR 0002](../adr/0002-package-layering-and-contracts-ports.md).
