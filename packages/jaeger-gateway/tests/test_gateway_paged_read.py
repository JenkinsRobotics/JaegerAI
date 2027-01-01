"""Verify the real Gateway file tool, read budget and final answer together."""
import re

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_models import ReplayModel


class PageReader(ReplayModel):
    """Issue one tool call per page and compute the answer only from tool outputs."""

    def complete(self, messages, **kwargs):
        if self._queue and kwargs.get("tools", True):
            return super().complete(messages, **kwargs)
        evidence = "\n".join(str(m.get("content")) for m in messages if m["role"] == "tool")
        values = [int(n) for n in re.findall(r"page-value=(\d+)", evidence)]
        return {"content": f"Read {len(values)} pages. Total {sum(values)}."}


@pytest.mark.asyncio
async def test_authenticated_nine_page_read_synthesizes_all_values(tmp_path, monkeypatch):
    monkeypatch.setenv("JAEGER_DISABLE_ALL_OPTIONAL_WORKERS", "1")
    monkeypatch.delenv("JAEGER_MAX_STEPS", raising=False)
    monkeypatch.delenv("JAEGER_MAX_TOOL_CALLS", raising=False)
    contents = "".join(f"page-value={i}\n" + "padding\n" * 19 for i in range(1, 10))
    (tmp_path / "pages.txt").write_text(contents)
    rt = ModularGatewayRuntime(workspace=tmp_path, state_dir=tmp_path / "state")
    try:
        rt.model = PageReader([
            {"content": "", "tool_calls": [{
                "id": f"page-{i}", "name": "read_file",
                "arguments": {"path": "pages.txt", "offset": i * 20 + 1, "limit": 20},
            }]} for i in range(9)
        ])
        sid = rt.store.main_chat_session()["session_id"]
        auth = GatewayAuthPolicy(tokens={"fixture-owner": "owner:loopback"})
        async with TestClient(TestServer(rt.build_app(auth=auth))) as client:
            result = await client.post(
                f"/v1/sessions/{sid}/runs",
                headers={"Authorization": "Bearer fixture-owner"},
                json={"prompt": "Read pages.txt in nine 20-line pages with read_file and sum all page values.",
                      "request_id": "nine-pages", "wait": True},
            )
            assert result.status == 200, await result.text()
            assert (await result.json())["result"]["content"] == "Read 9 pages. Total 45."
            assert rt.store.list_messages(sid)[-1]["content"] == "Read 9 pages. Total 45."
    finally:
        rt.close()
