"""Unit tests for the Hermes-calibrated differential oracle and live cross-surface alignment gate."""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_script(name: str):
    path = REPO_ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_differential_oracle_catches_missing_codable_field_and_type_drift() -> None:
    oracle = _load_script("hermes_differential_oracle")
    valid_row = {
        "id": "sess_1",
        "session_id": "sess_1",
        "resolved_id": "sess_1",
        "title": "Hello",
        "started_at": 1700000000.0,
        "last_active": 1700000100.0,
        "message_count": 2,
        "archived": False,
        "pinned": False,
        "profile": "default",
        "source": "local",
        "input_tokens": 100,
        "output_tokens": 50,
        "estimated_cost_usd": 0.01,
        "actual_cost_usd": 0.01,
        "billing_base_url": None,
    }
    assert oracle.validate_object_schema(valid_row, oracle.REQUIRED_IOS_SESSION_KEYS, label="sess") == []

    # Missing billing_base_url (exact historical iOS Codable decoding crash) MUST be caught.
    missing_billing = dict(valid_row)
    missing_billing.pop("billing_base_url")
    drifts = oracle.validate_object_schema(missing_billing, oracle.REQUIRED_IOS_SESSION_KEYS, label="sess")
    assert any(d["kind"] == "missing_key" and d["key"] == "billing_base_url" for d in drifts)

    # Bool masquerading as int MUST be caught.
    bad_type = {**valid_row, "message_count": True}
    drifts_t = oracle.validate_object_schema(bad_type, oracle.REQUIRED_IOS_SESSION_KEYS, label="sess")
    assert any(d["kind"] == "type_mismatch" and d["key"] == "message_count" for d in drifts_t)


def test_differential_oracle_catches_unallowlisted_hermes_contract_drift() -> None:
    oracle = _load_script("hermes_differential_oracle")
    hermes_cal = {
        "canonical_methods": {
            "prompt.submit": {"params": ["prompt", "voice_turn", "brand_new_hermes_param"], "result": []},
            "session.list": {"params": ["limit"], "result": []},
        },
        "server_requests": ["approval", "sudo", "brand_new_server_req"],
    }
    jaeger_cal = {
        "canonical_methods": {
            "prompt.submit": {"params": ["prompt", "voice_turn"], "result": []},
            "session.list": {"params": ["limit"], "result": []},
        },
        "phone_rpc_methods": [],
        "server_requests": ["approval"],
        "blocked_server_requests": ["sudo"],
    }
    drifts = oracle.diff_contracts(hermes_cal, jaeger_cal, allowlist={})
    keys = {(d["kind"], d["key"]) for d in drifts}
    assert ("missing_prompt_submit_param", "brand_new_hermes_param") in keys
    assert ("missing_server_request", "brand_new_server_req") in keys
    assert ("missing_server_request", "sudo") not in keys


def test_live_alignment_gate_catches_session_divergence_and_post_boot_tracebacks() -> None:
    gate = _load_script("live_alignment_gate")
    same = [{"session_id": "s1"}, {"session_id": "s2"}]
    assert gate.compare_session_lists(same, same, same) == []

    diverged = gate.compare_session_lists(
        [{"session_id": "s1"}, {"session_id": "s_internal"}],
        [{"session_id": "s1"}],
        [{"session_id": "s1"}],
    )
    assert len(diverged) == 1
    assert "only_web=['s_internal']" in diverged[0]

    log_sample = (
        "Traceback (most recent call last):\n"
        "  Old error before restart\n"
        "[jaeger-gateway] Modular API listening on http://127.0.0.1:33418\n"
        "INFO ok\n"
    )
    assert gate.scan_post_boot_tracebacks(log_sample) == []

    log_with_new_tb = log_sample + "Traceback (most recent call last):\n  RuntimeError: boom\n"
    tbs = gate.scan_post_boot_tracebacks(log_with_new_tb)
    assert len(tbs) == 1
    assert "RuntimeError: boom" in tbs[0]


def test_phone_params_accepts_hermes_client_hello_without_client_id() -> None:
    from jaeger_gateway.compat.hermes.phone_protocol import phone_params

    translated = phone_params(
        "client.hello",
        {
            "capabilities": ["hermes-gateway-v1"],
            "replay_epoch": "7",
            "session_epochs": {"sess_1": "7"},
            "session_profiles": {"sess_1": "default"},
            "watermarks": {"sess_1": 12},
        },
        device_id="iphone_device_hash",
    )
    assert translated == {
        "client_id": "iphone_device_hash",
        "source": "mobile",
        "authority_epoch": 7,
        "watermarks": {"sess_1": 12},
    }
