# Nexus sidebar destination contract (backend deferred)

Use `gateway.destinations` only where no dedicated Jaeger method exists. If absent or a request rejects, show unavailable or the error; keep the last confirmed state. Do not retry mutations automatically.

| Client method | JSON POST route | Body |
| --- | --- | --- |
| `read(id, params?)` | `/v1/navigation/read` | `{id, params}` |
| `action(id, action, input?)` | `/v1/navigation/action` | `{id, action, input}` |

IDs and actions are strings, not URL fragments. Omitted objects default to `{}`. The existing RestClient handles origin and browser credentials. The server must authorize each operation, allowlist destinations/actions, validate inputs and omit secrets. Reads must not mutate state.

Return a 2xx JSON object with `ok: true` and destination-specific fields at the top level. The client returns that object unchanged. Callers validate the fields they consume. Confirm actions only after applying them.

Reserve HTTP 404/405/501 for missing capabilities. These or `supported: false`, `unsupported: true`, or `code`/`error` equal to `unsupported` reject with `DestinationUnsupportedError`. Other HTTP failures, missing confirmation, truthy errors and malformed responses reject with `GatewayHttpError`; transport errors propagate. Neither operation falls back to another route.
