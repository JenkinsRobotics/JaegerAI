"""An unavailable admin catalog must never justify a smaller resident model budget."""

import io
import logging

import pytest
from jaeger_models import omlx


@pytest.mark.parametrize("failure", ["TimeoutError", "JSONDecodeError"])
def test_offload_probe_reports_sanitized_failure_and_keeps_full_estimate(monkeypatch, caplog, failure):
    def probe(request, *, timeout):
        if failure == "TimeoutError":
            raise TimeoutError("sensitive timeout detail")
        return io.BytesIO(b"sensitive invalid catalog")

    monkeypatch.setattr(omlx, "_urlopen", probe)
    mid = "omlx:mlx-community/Qwen4-35B-A3B-oQ3e-mtp"
    model = omlx.OmlxLocalModel(mid, base_url="http://127.0.0.1:8000", api_key="sensitive key")
    with caplog.at_level(logging.WARNING, logger=omlx.__name__):
        assert omlx.estimate_local_model_gb(mid, model=model) == 31.0
    assert "SSD offload" in caplog.text and failure in caplog.text
    assert "sensitive" not in caplog.text
    assert "127.0.0.1" not in caplog.text
    assert "Traceback" not in caplog.text
