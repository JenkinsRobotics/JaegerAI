"""Wave 3 verification: Gateway ACP Bridge wiring, discovery, routes & shared provider rest integration."""

from __future__ import annotations

import sys
from pathlib import Path

from jaeger_gateway.runtime import ModularGatewayRuntime


def test_runtime_wave3_acp_bridge_wiring(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path, portable_core=True)
    try:
        assert rt.acp_bridge is not None
        assert rt.acp_bridge._rests is rt.provider_rests

        # Discovery lists all 5 built-in ACP CLI adapters without crashing (no Hermes adapter: Jaeger
        # is independent of Hermes at runtime)
        agents = rt.acp_bridge.list_agents()
        agent_ids = {a["agent_id"] for a in agents}
        assert {"claude", "codex", "gemini", "opencode", "cursor"} <= agent_ids
        assert "hermes" not in agent_ids

        # Fake ACP echo script wired via command override executes cleanly through runtime's bridge
        fake = tmp_path / "echo_acp.py"
        fake.write_text(
            "import json, sys\n"
            "for ln in sys.stdin:\n"
            "  if not ln.strip(): continue\n"
            "  m = json.loads(ln); meth = m.get('method'); rid = m.get('id')\n"
            "  if meth == 'initialize': print(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'protocolVersion':1}}), flush=True)\n"
            "  elif meth == 'session/new': print(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'sessionId':'s1'}}), flush=True)\n"
            "  elif meth == 'session/prompt':\n"
            "    txt = m['params']['prompt'][0]['text']\n"
            "    print(json.dumps({'jsonrpc':'2.0','method':'session/update','params':{'update':{'text':'OK:' + txt}}}), flush=True)\n"
            "    print(json.dumps({'jsonrpc':'2.0','id':rid,'result':{'stopReason':'end_turn'}}), flush=True)\n"
            "  elif meth == 'session/close': break\n",
            encoding="utf-8",
        )
        rt.acp_bridge._overrides["codex"] = [sys.executable, str(fake)]
        res = rt.acp_bridge.run_prompt(agent_ids=["codex"], prompt="hello acp", thread_id="t1")
        assert res["ok"] is True
        assert res["result"]["content"] == "OK:hello acp"

        app = rt.build_app(serve_ui=False)
        route_paths = {r.resource.canonical for r in app.router.routes() if r.resource is not None}
        for path in ("/v1/acp/agents", "/v1/acp/discover", "/v1/acp/run"):
            assert path in route_paths
    finally:
        rt.close()
