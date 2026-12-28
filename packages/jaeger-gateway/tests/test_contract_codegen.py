"""Drift and strict-validation tests for canonical Pydantic->TypeScript contracts."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

from jaeger_gateway.contracts import (
    CANONICAL_METHODS,
    CANONICAL_WS_PATH,
    GATEWAY_EVENTS,
    PROTOCOL_VERSION,
    SERVER_REQUESTS,
    ContractValidationError,
    validate_event_payload,
    validate_method_params,
    validate_method_result,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
GEN_PATH = REPO_ROOT / "scripts" / "gen_gateway_contracts.py"

_SPEC = importlib.util.spec_from_file_location("jaeger_gen_gateway_contracts", GEN_PATH)
assert _SPEC is not None and _SPEC.loader is not None
gen_mod = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = gen_mod
_SPEC.loader.exec_module(gen_mod)
TS_OUT = gen_mod.DEFAULT_TS_OUT


def test_generated_typescript_contract_matches_python_byte_for_byte() -> None:
    assert TS_OUT.is_file(), f"Missing generated contract: {TS_OUT}"
    committed = TS_OUT.read_bytes()
    expected = gen_mod.render_typescript().encode("utf-8")
    assert b"\r\n" not in committed, "Generated TypeScript contract must use LF line endings"
    assert committed == expected, (
        "TypeScript wire contract drifted from Python Pydantic models. "
        "Regenerate with: python scripts/gen_gateway_contracts.py"
    )


def test_canonical_registries_have_required_stage1b_surface() -> None:
    assert PROTOCOL_VERSION == "jaeger-gateway-v1"
    assert CANONICAL_WS_PATH == "/v1/rpc/ws"
    ts_text = TS_OUT.read_text(encoding="utf-8")
    assert 'export const JAEGER_GATEWAY_WS_PATH = "/v1/rpc/ws" as const;' in ts_text
    assert "authority_epoch: number;" in ts_text
    for method in (
        "client.hello",
        "runtime.describe",
        "session.create",
        "session.resume",
        "session.list",
        "session.mutate",
        "session.events.since",
        "prompt.submit",
        "prompt.stop",
        "prompt.steer",
        "prompt.queue_replace",
        "request.respond",
    ):
        assert method in CANONICAL_METHODS
    assert {"approval.request", "clarify.request"} <= set(SERVER_REQUESTS)
    for event_name in (
        "gateway.ready",
        "message.delta",
        "message.complete",
        "tool.start",
        "tool.complete",
        "turn.state",
        "turn.recovery_wait",
        "request.open",
        "request.cancel",
        "session.updated",
        "scheduled.result",
    ):
        assert event_name in GATEWAY_EVENTS


def test_extra_forbid_rejects_unknown_params_with_field_path() -> None:
    with pytest.raises(ContractValidationError) as exc_info:
        validate_method_params(
            "prompt.submit",
            {"session_id": "s1", "input_id": "in1", "prompt": "hi", "typo_key": True},
        )
    assert exc_info.value.code == 4001
    assert "typo_key" in exc_info.value.field_path


def test_generation_fences_are_required_on_stop_steer_and_respond() -> None:
    # BUG-048: prompt.steer allows omitting execution_generation (targets active run),
    # while explicit non-positive generations are still rejected across stop/steer/respond.
    steered = validate_method_params("prompt.steer", {"session_id": "s1", "text": "hold on"})
    assert steered.execution_generation is None
    for method, payload in (
        ("prompt.stop", {"session_id": "s1"}),
        ("prompt.stop", {"session_id": "s1", "execution_generation": 0}),
        ("prompt.steer", {"session_id": "s1", "execution_generation": 0, "text": "hold on"}),
        ("prompt.steer", {"session_id": "s1", "execution_generation": -1, "text": "hold on"}),
        ("request.respond", {"prompt_id": "p1", "session_id": "s1", "execution_generation": 0}),
    ):
        with pytest.raises(ContractValidationError) as exc_info:
            validate_method_params(method, payload)
        assert exc_info.value.code == 4001
        assert "execution_generation" in exc_info.value.field_path


def test_unknown_method_and_explicit_null_round_trip() -> None:
    with pytest.raises(ContractValidationError) as exc_info:
        validate_method_params("does.not.exist", {})
    assert exc_info.value.code == -32601

    res = validate_method_result(
        "prompt.submit",
        {
            "admitted": True,
            "session_id": "s1",
            "input_id": "in1",
            "request_id": "req_1",
            "execution_generation": 2,
            "refusal_reason": None,
        },
    )
    dumped = res.model_dump(mode="json", exclude_none=False)
    assert "refusal_reason" in dumped and dumped["refusal_reason"] is None

    ev = validate_event_payload(
        "turn.recovery_wait",
        {
            "session_id": "s1",
            "request_id": "req_1",
            "execution_generation": 2,
            "cycle": 1,
            "total_cycles": 5,
            "wait_seconds": 15.0,
            "reason": "overloaded_529",
            "notice": "Provider temporarily unavailable — retrying in 15s (cycle 1/5)",
        },
    )
    assert ev.model_dump()["cycle"] == 1
