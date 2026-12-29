# jaeger-acp

## What it owns

Agent Client Protocol (ACP) v1 JSON-RPC 2.0 stdio server (exposing Jaeger to Zed, JetBrains, VS Code, and any ACP-conformant editor) plus supervised ACP stdio client adapter, login-shell PATH hydration, git worktree isolation & cross-agent fallback bridge.

## Key entrypoints

- `src/jaeger_acp/__init__.py`: package exports.
- `src/jaeger_acp/__main__.py`: `jaeger-acp` / `python -m jaeger_acp` stdio ACP server CLI.
- `src/jaeger_acp/server.py`: spec-conformant ACP v1 agent server (`JaegerAcpServer`).
- `src/jaeger_acp/server_backend.py`: pluggable `AcpAgentBackend` protocol and `GatewayAcpBackend` HTTP/SSE bridge.
- `src/jaeger_acp/server_store.py`: session state and optional disk persistence for `session/load` replay.
- `src/jaeger_acp/server_transport.py`: bidirectional async NDJSON JSON-RPC 2.0 stdio transport.
- `src/jaeger_acp/server_types.py`: ACP v1 constants, error codes, and schema-conformant payload builders.
- `src/jaeger_acp/client.py`: ACP stdio client (`AcpSession`).
- `src/jaeger_acp/bridge.py`: cross-agent fallback bridge (`AcpAgentBridge`).
- `src/jaeger_acp/worktree.py`: git worktree isolation (`AcpWorktreeManager`).
- `src/jaeger_acp/registry.py`: external ACP agent discovery and env scoping.
- `tests/`: package unit tests and ACP v1 JSON Schema conformance tests.
- `pyproject.toml`: package metadata, console script (`jaeger-acp`), and declared dependencies.

## Public API

Exported from `jaeger_acp` (`__all__`, 23 names): `JaegerAcpServer`, `GatewayAcpBackend`, `AcpSessionStore`, `StdioJsonRpcTransport`, `AcpSession`, `AcpAgentBridge`, `AcpWorktreeManager`, `discover_acp_agents`, and supporting types/helpers.

## Running the Jaeger ACP server

Launch command (when installed in `~/.jaeger/venv`):

```bash
~/.jaeger/venv/bin/jaeger-acp
```

Or directly via module entrypoint:

```bash
~/.jaeger/venv/bin/python -m jaeger_acp --gateway-url http://127.0.0.1:33418
```

All ACP JSON-RPC 2.0 traffic uses newline-delimited JSON on `stdin`/`stdout`; diagnostic logs are written strictly to `stderr`.

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `JAEGER_GATEWAY_URL` | `http://127.0.0.1:33418` | Base URL of the local Jaeger Gateway |
| `JAEGER_GATEWAY_TOKEN` | *(unset)* | Optional bearer token for authenticated gateway endpoints |
| `JAEGER_ACP_STATE_DIR` | *(unset, in-memory)* | Directory for persisting ACP sessions across restarts (`session/load`) |
| `JAEGER_ACP_LOG_LEVEL` | `WARNING` | Stderr log level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |

## Connecting editors

### Zed

Add Jaeger as a custom External Agent in `~/.config/zed/settings.json` (Zed reloads settings automatically; no restart required):

```json
{
  "agent_servers": {
    "Jaeger": {
      "type": "custom",
      "command": "/Users/<you>/.jaeger/venv/bin/python",
      "args": ["-m", "jaeger_acp"],
      "env": {
        "JAEGER_GATEWAY_URL": "http://127.0.0.1:33418",
        "JAEGER_ACP_STATE_DIR": "/Users/<you>/.jaeger/acp-sessions"
      }
    }
  }
}
```

Open the Zed Agent Panel and choose **Jaeger** from the new-thread menu. Streaming thoughts, tool calls, inline file diffs, permission prompts (`allow_once` / `allow_always` / `reject_once` / `reject_always`), mode switching (`ask` / `code` / `plan`), cancellation, and session resume (`session/load`) work over ACP v1.

### JetBrains IDEs (IntelliJ IDEA, PyCharm, WebStorm, CLion, etc.)

In JetBrains AI Chat, click the menu in the upper-right corner and choose **Add Custom Agent** to open `~/.jetbrains/acp.json`, then add Jaeger under `agent_servers`:

```json
{
  "default_mcp_settings": {},
  "agent_servers": {
    "Jaeger": {
      "command": "/Users/<you>/.jaeger/venv/bin/python",
      "args": ["-m", "jaeger_acp"],
      "env": {
        "JAEGER_GATEWAY_URL": "http://127.0.0.1:33418",
        "JAEGER_ACP_STATE_DIR": "/Users/<you>/.jaeger/acp-sessions"
      }
    }
  }
}
```

Select **Jaeger** from the AI Chat agent selector.

### VS Code (via `jaeger-tab`)

The standalone VS Code extension (`jenkins-robotics.jaeger-chat` / `jaeger-tab` in `~/GitHub/jaeger-chat`) currently connects directly to the Jaeger Gateway HTTP/SSE API. To connect VS Code through ACP instead of maintaining a separate transport:

1. Add an optional ACP stdio transport adapter in `jaeger-tab` that spawns `~/.jaeger/venv/bin/python -m jaeger_acp` with the workspace folder passed as `cwd` in `session/new`.
2. Advertise `clientCapabilities.fs` (`readTextFile` / `writeTextFile`) backed by `vscode.workspace.fs` so Jaeger can read/write unsaved editor buffers cleanly.
3. Map `session/update` notifications (`agent_message_chunk`, `agent_thought_chunk`, `tool_call`, `tool_call_update` diffs, `plan`) to the existing `jaeger-chat-ui` message stream, and map `session/request_permission` requests to the approval card.

*(Note: wiring `jaeger-tab` lives outside `packages/jaeger-acp` in `~/GitHub/jaeger-chat` and is tracked as an integration hook.)*

## Dependencies and boundaries

- Declared sibling packages (`pyproject.toml`): `jaeger-models`.
- Declared external packages: none.
- Sibling packages imported in source: `jaeger-models`.
- Imported but not declared in `pyproject.toml`: none.
- Must not import `jaeger_ai`, `jaeger_agent` or `jaeger_os` (`dev/tests/test_package_layering.py`).
- Do not import `jaeger_gateway`; the Gateway wires this package in (and `GatewayAcpBackend` talks to it strictly over HTTP/SSE).
- Package map and edit rules: root `ARCHITECTURE.md`.
