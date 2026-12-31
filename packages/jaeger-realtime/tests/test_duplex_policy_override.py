"""Acceptance tests: force flags ignored in production; software loopback receipts rejected."""

from __future__ import annotations

import json
from pathlib import Path

from jaeger_realtime.duplex_policy import load_cert_receipt, resolve_duplex_mode


def test_force_flag_ignored_in_production_and_never_certifies(tmp_path: Path) -> None:
    missing = tmp_path / "voice_duplex_hardware_cert.json"
    prod_decision = resolve_duplex_mode(
        receipt_path=missing,
        module_enabled=True,
        env={"JAEGER_VOICE_DUPLEX_MODE": "full_duplex"},
    )
    assert prod_decision.mode == "half_duplex"
    assert prod_decision.certified is False

    dev_decision = resolve_duplex_mode(
        receipt_path=missing,
        module_enabled=True,
        env={"JAEGER_ENV": "dev", "JAEGER_VOICE_DUPLEX_MODE": "full_duplex"},
    )
    assert dev_decision.mode == "full_duplex"
    assert dev_decision.certified is False


def test_software_loopback_receipt_does_not_enable_full_duplex(tmp_path: Path) -> None:
    loopback = tmp_path / "voice_duplex_hardware_cert.json"
    loopback.write_text(json.dumps({"mode": "real", "passed": True}), encoding="utf-8")
    _, reason = load_cert_receipt(loopback)
    assert reason.startswith("certification_not_acoustic_hardware")

    dec = resolve_duplex_mode(receipt_path=loopback, module_enabled=True, env={})
    assert dec.mode == "half_duplex"
    assert dec.certified is False


def test_hardware_acoustic_receipt_plus_module_enabled_turns_on_full_duplex(tmp_path: Path) -> None:
    hw = tmp_path / "voice_duplex_hardware_cert.json"
    hw.write_text(
        json.dumps({
            "mode": "real",
            "path": "acoustic",
            "input_device": "Mac Studio Microphone",
            "output_device": "Mac Studio Speakers",
            "barge_in": {"passed": True},
            "echo": {"passed": True},
            "multi_turn": {"passed": True},
            "passed": True,
        }),
        encoding="utf-8",
    )
    dec_off = resolve_duplex_mode(receipt_path=hw, module_enabled=False, env={})
    assert dec_off.mode == "half_duplex"
    assert dec_off.reason == "module_disabled"

    dec_on = resolve_duplex_mode(receipt_path=hw, module_enabled=True, env={})
    assert dec_on.mode == "full_duplex"
    assert dec_on.certified is True
