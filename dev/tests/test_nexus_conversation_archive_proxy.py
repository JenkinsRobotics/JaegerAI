"""Exercise the actual Nexus upload proxy without starting models or audio."""
import asyncio
import io
import json
import threading
from types import SimpleNamespace
from urllib.request import Request
from zipfile import ZipFile

import pytest
from aiohttp import ClientSession
from aiohttp.test_utils import TestServer

from jaeger_ai.interfaces.nexus.serve import Screen, _NexusHTTPServer
from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub
from jaeger_gateway.server import create_gateway_app


@pytest.mark.asyncio
async def test_nexus_multipart_free_archive_stream_roundtrip(tmp_path):
    store = GatewayStore(tmp_path / "gateway.sqlite")
    hub = SessionEventHub()
    runtime = RunCoordinator(store=store, hub=hub, executor=lambda *_: {})
    app = create_gateway_app(store=store, hub=hub, coordinator=runtime)
    payload = io.BytesIO()
    with ZipFile(payload, "w") as archive:
        archive.writestr("conversations.json", json.dumps([{"id": "fixture", "title": "Round trip", "mapping": {}}]))
        # Span more than one proxy chunk.
        archive.writestr("padding.dat", b"x" * (300 * 1024))

    async with TestServer(app) as gateway, ClientSession() as client:
        screen = Screen.__new__(Screen)
        gateway_url = str(gateway.make_url("/")).rstrip("/")
        screen.bridge = SimpleNamespace(gw=SimpleNamespace(
            url=gateway_url, _req=lambda *_: Request(gateway_url, headers={"Authorization": "Bearer not-for-archive"})))
        with _NexusHTTPServer(("127.0.0.1", 0), screen._handler()) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                origin = f"http://127.0.0.1:{server.server_port}"
                url = origin + "/workspace-api/v1/conversation-archive"
                headers = {"Origin": origin, "X-Jaeger-Import": "1", "Content-Type": "application/zip"}
                attacked = await client.post(url + "/preview", data=payload.getvalue(),
                                             headers=headers | {"Origin": "http://other.ts.net"})
                assert attacked.status == 403
                forwarded = await client.get(url + "/search", headers=headers | {"Tailscale-User-Login": "owner@example.org"})
                assert forwarded.status == 403
                preview = await client.post(url + "/preview", data=payload.getvalue(), headers=headers)
                assert preview.status == 200, await preview.text()
                audit = await preview.json()
                assert audit["conversations"] == 1
                receipt = await client.post(url + "/import", data=payload.getvalue(),
                                            headers=headers | {"X-Jaeger-Export-SHA256": audit["sha256"]})
                assert (await receipt.json())["added"] == 1
                hits = await client.get(url + "/search", headers=headers)
                assert (await hits.json())["results"][0]["title"] == "Round trip"
            finally:
                await asyncio.to_thread(server.shutdown)
                worker.join(timeout=2)
