"""CB-011: self_health local-model check targets oMLX/MLX, not Ollama."""

from __future__ import annotations

from pathlib import Path

from jaeger_gateway import ModularGatewayRuntime
from jaeger_gateway.runtime_modules import health_restart_service as health


def test_self_health_reports_omlx_not_ollama(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        health,
        "_probe_local_model_health",
        lambda: {
            "omlx_ok": False,
            "mlx_available": False,
            "local_model_ok": False,
            "omlx_base_url": "http://127.0.0.1:8000",
            "resident_count": 0,
            "detail": "",
        },
    )
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    try:
        report = health.self_health(rt, action="diagnose")
    finally:
        closer = getattr(rt, "close", None)
        if callable(closer):
            closer()

    assert report["omlx_ok"] is False
    assert report["mlx_available"] is False
    assert report["local_model_ok"] is False
    assert report["ollama_ok"] is False
    codes = [issue["code"] for issue in report["issues"]]
    assert "omlx_unreachable" in codes
    assert "ollama_unreachable" not in codes
    summaries = " ".join(issue["summary"] for issue in report["issues"])
    assert "Ollama" not in summaries
    assert "oMLX" in summaries


def test_self_health_accepts_in_process_mlx_when_omlx_is_down(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        health,
        "_probe_local_model_health",
        lambda: {
            "omlx_ok": False,
            "mlx_available": True,
            "local_model_ok": True,
            "omlx_base_url": "http://127.0.0.1:8000",
            "resident_count": 0,
            "detail": "",
        },
    )
    rt = ModularGatewayRuntime(state_dir=tmp_path / "state", workspace=tmp_path / "ws")
    try:
        report = health.self_health(rt, action="diagnose")
    finally:
        closer = getattr(rt, "close", None)
        if callable(closer):
            closer()

    codes = [issue["code"] for issue in report["issues"]]
    assert "omlx_unreachable" not in codes
    assert report["mlx_available"] is True
    assert report["local_model_ok"] is True
    assert report["ollama_ok"] is True
