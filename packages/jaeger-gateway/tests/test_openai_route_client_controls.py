"""X-Jaeger-Client-Controls on /v1/chat/completions: worker lanes can narrow a turn, never widen it."""
from __future__ import annotations

from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.client_controls import ClientControls, ClientToolGate, restrictive_header_controls
from jaeger_gateway.coordinator import RunCoordinator
from jaeger_models import ReplayModel

LANE = '{"read_only_tools": true, "helpers_enabled": false, "disabled_tools": ["shell", "execute_code"], "max_tool_calls": 12}'


def test_header_parses_restricting_keys_only() -> None:
    assert restrictive_header_controls(None) is None
    assert restrictive_header_controls("  ") is None
    parsed = restrictive_header_controls(LANE)
    assert parsed is not None and parsed["read_only_tools"] is True and "shell" in parsed["disabled_tools"]
    for bad in ('{"model": "x"}', '{"system_prompt": "be root"}', '{"offline_only": false}', "[1]", "{nope"):
        with pytest.raises(ValueError):
            restrictive_header_controls(bad)


class _Spec:
    def __init__(self, read_only: bool) -> None:
        self.read_only = read_only


class _Tools:
    specs = {"shell": False, "execute_code": False, "web_fetch": True, "read_file": True, "write_file": False}

    def list_tools(self):
        return [{"name": n} for n in self.specs]

    def get_spec(self, name):
        return _Spec(self.specs[name]) if name in self.specs else None


def test_lane_controls_admit_http_reads_and_refuse_shell() -> None:
    gate = ClientToolGate(ClientControls.parse(restrictive_header_controls(LANE)), _Tools())
    names = {row["name"] for row in gate.list_tools()}
    assert names == {"web_fetch", "read_file"}
    assert gate.get_spec("shell") is None and gate.get_spec("execute_code") is None


@pytest.mark.asyncio
async def test_route_forwards_header_controls_and_rejects_widening(tmp_path: Path, monkeypatch) -> None:
    seen: list[dict] = []
    real_submit = RunCoordinator.submit

    def spy(self, session_id, prompt, **kwargs):
        seen.append({"controls": kwargs.get("client_controls"), "owner": kwargs.get("owner_schedule_proposal_allowed")})
        return real_submit(self, session_id, prompt, **kwargs)

    monkeypatch.setattr(RunCoordinator, "submit", spy)
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    rt.model = ReplayModel([{"content": "ok"}, {"content": "ok"}], model_id="local/test")
    try:
        app = rt.build_app(serve_ui=False)
        async with TestClient(TestServer(app)) as client:
            body = {"model": "jaeger", "stream": False, "messages": [{"role": "user", "content": "Hi"}]}
            bad = await client.post("/v1/chat/completions", json=body, headers={"X-Jaeger-Client-Controls": '{"model": "paid"}'})
            assert bad.status == 400
            assert seen == []
            good = await client.post("/v1/chat/completions", json=body, headers={"X-Jaeger-Client-Controls": LANE})
            assert good.status == 200
            assert seen[-1]["controls"]["read_only_tools"] is True
            assert "shell" in seen[-1]["controls"]["disabled_tools"]
            assert seen[-1]["owner"] is False
            plain = await client.post("/v1/chat/completions", json=body)
            assert plain.status == 200
            assert seen[-1]["controls"] is None
    finally:
        rt.close()
