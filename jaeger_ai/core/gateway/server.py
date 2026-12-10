"""LaunchAgent-compatible entrypoint: ``python -m jaeger_ai.core.gateway.server``."""

from __future__ import annotations

import asyncio
import sys

from jaeger_gateway import ModularGatewayRuntime, create_gateway_app, serve_modular_gateway
from jaeger_gateway.runtime_modules.instance_lock import GatewayAlreadyRunningError


def main() -> int:
    try:
        asyncio.run(serve_modular_gateway())
    except GatewayAlreadyRunningError as exc:
        print(f"[jaeger-gateway] {exc}", file=sys.stderr, flush=True)
        # Return 0 so launchd (`KeepAlive.SuccessfulExit=false`) stops cleanly instead of crash-looping.
        return 0
    return 0


__all__ = ["ModularGatewayRuntime", "create_gateway_app", "main", "serve_modular_gateway"]

if __name__ == "__main__":
    raise SystemExit(main())
