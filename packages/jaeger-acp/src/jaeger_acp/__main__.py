"""CLI entrypoint for running the Jaeger ACP v1 stdio agent server."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import sys
from pathlib import Path

from .server import JaegerAcpServer
from .server_backend import GatewayAcpBackend
from .server_store import AcpSessionStore


async def _run_stdio_server(server: JaegerAcpServer) -> None:
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    reader_protocol = asyncio.StreamReaderProtocol(reader)
    await loop.connect_read_pipe(lambda: reader_protocol, sys.stdin.buffer)

    writer_transport, writer_protocol = await loop.connect_write_pipe(
        asyncio.streams.FlowControlMixin,
        sys.stdout.buffer,
    )
    writer = asyncio.StreamWriter(writer_transport, writer_protocol, reader, loop)
    try:
        await server.serve_streams(reader, writer)
    finally:
        writer.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="jaeger-acp",
        description="Run Jaeger as an Agent Client Protocol (ACP v1) stdio JSON-RPC 2.0 server.",
    )
    parser.add_argument(
        "--gateway-url",
        default=os.environ.get("JAEGER_GATEWAY_URL", "http://127.0.0.1:33418"),
        help="Base URL of the local Jaeger Gateway (default: http://127.0.0.1:33418).",
    )
    parser.add_argument(
        "--state-dir",
        default=os.environ.get("JAEGER_ACP_STATE_DIR", ""),
        help="Optional directory for persisting ACP sessions across restarts.",
    )
    parser.add_argument(
        "--log-level",
        default=os.environ.get("JAEGER_ACP_LOG_LEVEL", "WARNING"),
        help="Logging level sent to stderr (default: WARNING).",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(
        stream=sys.stderr,
        level=getattr(logging, str(args.log_level).upper(), logging.WARNING),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    state_path = Path(args.state_dir).expanduser() if args.state_dir else None
    backend = GatewayAcpBackend(gateway_url=args.gateway_url)
    store = AcpSessionStore(state_dir=state_path)
    server = JaegerAcpServer(backend=backend, store=store)
    asyncio.run(_run_stdio_server(server))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
