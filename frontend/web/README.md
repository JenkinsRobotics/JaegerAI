# Jaeger WebUI

The browser workbench runs with an in-browser preview service. It uses mock chat, account, and terminal data and builds independently of JaegerAI.

```sh
bun install --frozen-lockfile
bun run typecheck
bun run build
bun run preview
```

The static build is in `apps/desktop/dist`. The frontend has its own build and dependencies. Jaeger Core installs and starts independently.

`apps/desktop/src/entry.ts` installs the preview transport before loading the UI. Account sign-in and billing show an unavailable dialog while the Jaeger services are disconnected.

## Gateway chat integration

Build with `VITE_JAEGER_GATEWAY_CHAT=1 bun run build` to connect chat to the canonical Jaeger Gateway WebSocket. Serve that build with a same-origin reverse proxy for `/v1/rpc/ws`, or use an isolated Gateway configured to serve the external static directory. The frontend does not select or start a Gateway automatically.

Session creation, history, message submission, streaming, and Stop use the Gateway in this mode. The Gateway owns session and execution state. The other workspace views still use preview data. Attachments, interactive approvals, session mutations, and other controls need separate integration before deployment.

Regenerate the frontend contract from the JaegerAI checkout after changing the Gateway protocol.

```sh
python scripts/gen_gateway_contracts.py --out frontend/web/apps/desktop/src/lib/jaeger-gateway-contract.generated.ts
```

Keep optional features behind the bundled plugin registration in `apps/desktop/src/contrib/plugins.ts`. The current baseline includes the main application routes and leaves Kanban and Radio disabled by default.
