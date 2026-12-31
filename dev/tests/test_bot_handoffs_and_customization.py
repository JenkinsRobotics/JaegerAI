"""Slice 3 backend proofs: hop-capped, cycle-safe bot-to-bot handoffs, ACP/oMLX routing, and /v1/bots CRUD."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from aiohttp.test_utils import TestClient, TestServer
import pytest

from jaeger_gateway.coordinator import ACTIVE_RUN_CONTEXT
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_gateway.runtime_modules.grokbot_team_service import MAX_BOT_EXCHANGE_HOPS, send_async_bot_message
from jaeger_models import OmlxLocalModel, ReplayModel
from jaeger_orchestration import PriorityTier, RoutineError


def test_hop_chain_cycle_detection_hop_limit_and_disabled_bot(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path, portable_core=True)
    try:
        rt.bot_roster.upsert(bot_id="alpha", name="Alpha", specialty="Alpha tasks")
        rt.bot_roster.upsert(bot_id="beta", name="Beta", specialty="Beta tasks")
        rt.bot_roster.upsert(bot_id="gamma", name="Gamma", specialty="Gamma tasks")
        rt.bot_roster.upsert(bot_id="paused_bot", name="Paused", specialty="Off", enabled=False)

        # 1) Normal hop enqueue persists hop_chain in SQLite
        res1 = send_async_bot_message(
            rt,
            source_bot_id="chief",
            target_bot_id="alpha",
            text="Start review",
            dispatch=False,
        )
        assert res1["ok"] is True
        assert res1["hop_chain"] == ["chief", "alpha"]
        stored = rt.bot_exchanges.get(res1["exchange"]["exchange_id"])
        assert stored is not None
        assert stored["hop_chain"] == ["chief", "alpha"]
        assert stored["hops"] == 1

        # 2) Direct cycle A -> B -> A fails closed with 409 cycle_detected BEFORE enqueue
        with pytest.raises(RoutineError) as exc_cycle:
            send_async_bot_message(
                rt,
                source_bot_id="alpha",
                target_bot_id="chief",
                text="Loop back to chief",
                hop_chain=["chief", "alpha"],
                dispatch=False,
            )
        assert exc_cycle.value.code == "cycle_detected"
        assert exc_cycle.value.status == 409

        # 3) Transitive cycle chief -> alpha -> beta -> alpha fails closed with 409
        with pytest.raises(RoutineError) as exc_trans:
            send_async_bot_message(
                rt,
                source_bot_id="beta",
                target_bot_id="alpha",
                text="Ping-pong back to alpha",
                hop_chain=["chief", "alpha", "beta"],
                dispatch=False,
            )
        assert exc_trans.value.code == "cycle_detected"
        assert exc_trans.value.status == 409

        # 4) Hop limit fails closed with 429 (even when caller passes hops=0!)
        with pytest.raises(RoutineError) as exc_hop:
            send_async_bot_message(
                rt,
                source_bot_id="beta",
                target_bot_id="gamma",
                text="Exceed max_hops=2",
                hops=0,
                hop_chain=["chief", "alpha", "beta"],
                max_hops=2,
                dispatch=False,
            )
        assert exc_hop.value.code == "hop_limit"
        assert exc_hop.value.status == 429

        # 5) Disabled bot fails closed with 409 bot_disabled
        with pytest.raises(RoutineError) as exc_dis:
            send_async_bot_message(
                rt,
                source_bot_id="chief",
                target_bot_id="paused_bot",
                text="Wake paused bot",
                dispatch=False,
            )
        assert exc_dis.value.code == "bot_disabled"
        assert exc_dis.value.status == 409

        # 6) max_hops cannot exceed MAX_BOT_EXCHANGE_HOPS
        with pytest.raises(RoutineError) as exc_cap:
            send_async_bot_message(
                rt,
                source_bot_id="chief",
                target_bot_id="alpha",
                text="Over global cap",
                hops=MAX_BOT_EXCHANGE_HOPS,
                max_hops=99,
                dispatch=False,
            )
        assert exc_cap.value.code == "hop_limit"
    finally:
        rt.close()


def test_acp_bot_handoff_routes_through_acp_runner_not_jaeger_loop(tmp_path: Path, monkeypatch) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path, portable_core=True)
    try:
        rt.bot_roster.upsert(
            bot_id="codex",
            name="Codex CLI",
            specialty="External ACP coding agent",
            backend="acp",
            acp_agent="codex",
            use_worktree=True,
        )
        seen: list[dict[str, Any]] = []

        def _fake_acp_turn(_rt: Any, bot: Any, session_id: str, prompt: str, generation: int = 1, hub: Any = None) -> dict[str, Any]:
            seen.append({"bot_id": bot.bot_id, "acp_agent": bot.acp_agent, "session_id": session_id, "prompt": prompt})
            return {"content": "acp-codex-handoff-complete", "verdict": "complete", "tool_calls": []}

        monkeypatch.setattr("jaeger_gateway.runtime_modules.grokbot_team_service.execute_acp_bot_turn", _fake_acp_turn)

        res = send_async_bot_message(
            rt,
            source_bot_id="coder",
            target_bot_id="codex",
            text="Audit the auth diff",
            hop_chain=["chief", "coder"],
            dispatch=True,
            wait=True,
        )
        assert res["ok"] is True
        assert res["backend"] == "acp"
        assert res["acp_agent"] == "codex"
        assert res["reply"] == "acp-codex-handoff-complete"
        assert res["hop_chain"] == ["chief", "coder", "codex"]
        assert len(seen) == 1
        assert seen[0]["acp_agent"] == "codex"
        assert "chain=chief -> coder -> codex" in seen[0]["prompt"]

        stored = rt.bot_exchanges.get(res["exchange"]["exchange_id"])
        assert stored is not None
        assert stored["status"] == "completed"
        assert stored["reply_text"] == "acp-codex-handoff-complete"
    finally:
        rt.close()


def test_subagent_message_bot_inherits_server_hop_chain_and_blocks_cycle(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path, portable_core=True)
    try:
        rt.bot_roster.upsert(bot_id="alpha", name="Alpha", specialty="Alpha")
        rt.bot_roster.upsert(bot_id="beta", name="Beta", specialty="Beta")
        # Child alpha tries to call message_bot back to 'chief' (an ancestor in the chain!)
        # Even though the LLM doesn't pass hop_chain, subagent_loop_builder MUST inject ['chief', 'alpha']!
        rt.model = ReplayModel(
            [
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "tc_loop_1",
                            "name": "message_bot",
                            "arguments": {"target_bot_id": "chief", "text": "Loop back!"},
                        }
                    ],
                },
                {"content": "Cycle was blocked cleanly."},
            ],
            model_id="deepseek-v4-pro:0813-cloud",
        )
        rt.model.model_id = "deepseek-v4-pro:0813-cloud"  # type: ignore[attr-defined]

        res = send_async_bot_message(
            rt,
            source_bot_id="chief",
            target_bot_id="alpha",
            text="Check status",
            dispatch=True,
            wait=True,
            timeout_s=15.0,
        )
        assert res["ok"] is True
        # Ensure no reverse exchange alpha -> chief was ever enqueued!
        pair = rt.bot_exchanges.pair_conversation("chief", "alpha")
        assert len(pair) == 1
        assert pair[0]["source_bot_id"] == "chief"
        assert pair[0]["target_bot_id"] == "alpha"
    finally:
        rt.close()


@pytest.mark.parametrize("offload", [False, True])
def test_sync_bot_handoff_yields_and_restores_caller_local_heavy_lease(tmp_path: Path, monkeypatch, offload) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path, portable_core=True)
    try:
        rt.bot_roster.upsert(
            bot_id="local_qwen4",
            name="Local Qwen4",
            specialty="Local oMLX specialist",
            model_override="omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp",
        )
        # Keep live oMLX discovery from substituting another installed checkpoint.
        monkeypatch.setattr(
            "jaeger_gateway.runtime_modules.turn_model_router._served_omlx_ids",
            lambda: ("omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp",),
        )
        # A local 35B model only fits this host's governor with confirmed SSD offload.
        # Preserve the real model identity and memory estimate. Stub only external I/O.
        calls = []

        def _fake_build(model: str | None = None, **_kw: Any) -> Any:
            peer = OmlxLocalModel(str(model), base_url="http://127.0.0.1:1", api_key="")
            monkeypatch.setattr(peer, "ssd_offload_confirmed", lambda: offload)

            def complete(*_args, **_kwargs):
                calls.append(peer.model_id)
                return {"content": "omlx-peer-answer", "tool_calls": []}

            monkeypatch.setattr(peer, "complete", complete)
            return peer

        monkeypatch.setattr("jaeger_gateway.runtime_modules.turn_model_router.build_default_model", _fake_build)

        # Caller (sess_bot_local_ollama) currently holds an active local heavy-model lease
        ok, _ = rt.governor.acquire_heavy_model(
            "ollama:qwen3.5:9b",
            tier=PriorityTier.OWNER_WORK,
            owner_tag="sess_bot_local_ollama",
            estimated_gb=8.5,
            backend="ollama",
        )
        assert ok is True
        tok = ACTIVE_RUN_CONTEXT.set({"session_id": "sess_bot_local_ollama"})
        try:
            res = send_async_bot_message(
                rt,
                source_bot_id="local_ollama",
                target_bot_id="local_qwen4",
                text="Summarize architecture locally",
                dispatch=True,
                wait=True,
                timeout_s=15.0,
            )
            assert res["ok"] is offload, res["exchange"]
            if offload:
                assert res["reply"] == "omlx-peer-answer" and len(calls) == 1
            else:
                assert "exceeds_memory_cap_gb" in res["exchange"]["detail"]
                assert not calls
            # Caller's heavy-model lease MUST be cleanly restored after peer finishes
            active = rt.governor.snapshot()["active_heavy_model"]
            assert active is not None
            assert active["model_id"] == "ollama:qwen3.5:9b"
            assert active["owner_tag"] == "sess_bot_local_ollama"
        finally:
            ACTIVE_RUN_CONTEXT.reset(tok)
            rt.governor.release_heavy_model("ollama:qwen3.5:9b")
    finally:
        rt.close()


@pytest.mark.asyncio
async def test_gateway_bots_crud_and_message_bot_http_guards(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path, portable_core=True)
    try:
        app = rt.build_app(serve_ui=False)
        async with TestClient(TestServer(app)) as client:
            # 1) Create a custom local oMLX bot via POST /v1/bots
            r1 = await client.post(
                "/v1/bots",
                json={
                    "bot_id": "local_qwen4",
                    "name": "Local Qwen4",
                    "specialty": "Local 35B MoE specialist",
                    "model_override": "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp",
                    "backend": "jaeger_loop",
                },
            )
            assert r1.status == 200
            d1 = await r1.json()
            assert d1["ok"] is True
            assert d1["bot"]["model_override"] == "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp"

            # 2) Create an ACP Codex bot via POST /v1/bots
            r2 = await client.post(
                "/v1/bots",
                json={
                    "bot_id": "codex",
                    "name": "Codex",
                    "specialty": "External Codex ACP coder",
                    "backend": "acp",
                    "acp_agent": "codex",
                    "use_worktree": True,
                },
            )
            assert r2.status == 200
            d2 = await r2.json()
            assert d2["bot"]["backend"] == "acp"
            assert d2["bot"]["acp_agent"] == "codex"

            # 3) GET /v1/bots exposes backend, acp_agent, and model_override
            r_list = await client.get("/v1/bots?include_disabled=1")
            assert r_list.status == 200
            bots_by_id = {b["bot_id"]: b for b in (await r_list.json())["bots"]}
            assert bots_by_id["local_qwen4"]["model_override"] == "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp"
            assert bots_by_id["codex"]["backend"] == "acp"
            assert bots_by_id["codex"]["acp_agent"] == "codex"

            # 4) POST /v1/bots/message returns 409 on cycle and 429 on hop_limit
            r_cyc = await client.post(
                "/v1/bots/message",
                json={
                    "source_bot_id": "coder",
                    "target_bot_id": "chief",
                    "text": "Cycle!",
                    "hop_chain": ["chief", "coder"],
                    "dispatch": False,
                },
            )
            assert r_cyc.status == 409
            assert (await r_cyc.json())["code"] == "cycle_detected"

            r_hop = await client.post(
                "/v1/bots/message",
                json={
                    "source_bot_id": "coder",
                    "target_bot_id": "local_qwen4",
                    "text": "Too many hops",
                    "hop_chain": ["chief", "ops", "coder"],
                    "max_hops": 2,
                    "dispatch": False,
                },
            )
            assert r_hop.status == 429
            assert (await r_hop.json())["code"] == "hop_limit"

            # 5) DELETE /v1/bots/local_qwen4 succeeds; deleting unknown returns 404
            r_del = await client.delete("/v1/bots/local_qwen4")
            assert r_del.status == 200
            assert (await r_del.json())["deleted"] is True
            r_del2 = await client.delete("/v1/bots/local_qwen4")
            assert r_del2.status == 404
    finally:
        rt.close()
