"""Hardware acoustic full-duplex certification test (Matthew-present run on Mac Studio)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from jaeger_realtime.certify import run_hardware_certification
from jaeger_realtime.duplex_policy import default_cert_receipt_path, load_cert_receipt


@pytest.mark.asyncio
async def test_hardware_certification_never_fakes_pass_without_acoustic_probe(tmp_path: Path) -> None:
    out = tmp_path / "voice_duplex_hardware_cert.json"
    receipt = await run_hardware_certification(output_path=out)
    assert receipt["mode"] == "real"
    assert receipt["path"] == "acoustic"
    assert receipt["passed"] is False
    loaded, reason = load_cert_receipt(out)
    assert loaded is not None and reason == "certification_failed"


@pytest.mark.asyncio
async def test_hardware_certification_writes_valid_acoustic_receipt_with_probe(tmp_path: Path) -> None:
    out = tmp_path / "voice_duplex_hardware_cert.json"

    async def _probe(**_kw: object) -> dict[str, object]:
        return {
            "barge_in": {"passed": True, "median_ms": 180.0},
            "echo": {"passed": True, "self_interrupt_rate": 0.0},
            "multi_turn": {"passed": True, "passed_turns": 3, "total_turns": 3},
        }

    receipt = await run_hardware_certification(
        output_path=out,
        input_device="Mac Studio Microphone",
        output_device="Mac Studio Speakers",
        acoustic_probe=_probe,
    )
    assert receipt["passed"] is True
    assert receipt["mode"] == "real" and receipt["path"] == "acoustic"
    loaded, reason = load_cert_receipt(out)
    assert loaded is not None and reason == "certified"


@pytest.mark.asyncio
async def test_mac_studio_live_acoustic_hardware_certification() -> None:
    if os.environ.get("JAEGER_RUN_HARDWARE_DUPLEX_CERT") != "1":
        pytest.skip("Requires Matthew present at Mac Studio mic+speakers (set JAEGER_RUN_HARDWARE_DUPLEX_CERT=1)")
    out = default_cert_receipt_path()
    receipt = await run_hardware_certification(output_path=out)
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["mode"] == "real" and data["path"] == "acoustic"
    assert receipt["passed"] is True, "Acoustic hardware certification did not pass; full duplex stays OFF"
