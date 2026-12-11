# Jaeger WebUI

The default build is the live browser client. It connects on the Gateway origin and uses `/v1/rpc/ws` and `/v1/*`. The Gateway owns sessions, model routing, authority, and extension state.

Use `./install.sh --profile full` from the repository root to build into the external Jaeger cache. Then run `./jaeger start` and `./jaeger open`. `./install.sh --profile core` and `./jaeger core` provide a backend-only profile.

For source verification:

```sh
bun run typecheck
bun run test
bun run build --outDir "$HOME/.cache/jaeger/web-check"
```

Use `VITE_JAEGER_PREVIEW=1` to build the standalone preview. Live builds omit the preview entry and do not fall back to mock data when a Gateway endpoint fails.

From the repository root, regenerate the browser wire contract after changing the Gateway contract:

```sh
python scripts/gen_gateway_contracts.py --out frontend/web/apps/desktop/src/lib/jaeger-gateway-contract.generated.ts
```
