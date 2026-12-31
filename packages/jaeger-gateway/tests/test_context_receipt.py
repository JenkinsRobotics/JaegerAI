"""Gateway acceptance tests for per-turn context_receipt metadata and unified compiler callers."""

from __future__ import annotations

from pathlib import Path

from jaeger_gateway.prompt_composer import compose_direct_prompt
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_models.router import ReplayModel


def test_gateway_turn_persists_context_receipt_on_assistant_metadata(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        rt.model = ReplayModel([{"content": "A context receipt records prompt sections and token counts.", "tool_calls": []}])
        sid = rt.store.main_chat_session()["session_id"]
        rid, fut = rt.coordinator.submit(sid, "Explain what a context receipt is in one sentence.")
        res = fut.result(timeout=15)

        assert "context_receipt" in res
        receipt = res["context_receipt"]
        assert {"sections", "total_tokens", "policy"}.issubset(receipt.keys())
        assert receipt["policy"] == "standard"
        assert receipt["total_tokens"] > 0
        assert isinstance(receipt["sections"], list) and len(receipt["sections"]) >= 1

        msgs = rt.store.list_messages(sid)
        asst = next(m for m in reversed(msgs) if m["role"] == "assistant" and (m.get("metadata") or {}).get("request_id") == rid)
        stored_receipt = (asst.get("metadata") or {}).get("context_receipt")
        assert stored_receipt == receipt
    finally:
        rt.close()


def test_gateway_greeting_records_zero_tools_policy_receipt(tmp_path: Path) -> None:
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path)
    try:
        rt.model = ReplayModel([{"content": "Hey!", "tool_calls": []}])
        sid = rt.store.main_chat_session()["session_id"]
        _, fut = rt.coordinator.submit(sid, "hello")
        res = fut.result(timeout=15)
        assert res["context_receipt"]["policy"] == "greeting_zero_tools"
        assert rt.model.calls[-1]["kwargs"]["tools"] == []
    finally:
        rt.close()


def test_prompt_composer_uses_unified_prompt_compiler() -> None:
    compiled = compose_direct_prompt(
        prompt="hello",
        domains=("home_control",),
        active_tools=("desk_light",),
        capability_truth={"state": {"state_dir": "/tmp/s"}, "droid_ptz": {"installed": False}},
    )
    assert compiled.policy == "greeting_zero_tools"
    assert compiled.tools == ()
    assert "Live runtime truth:" in compiled.text
