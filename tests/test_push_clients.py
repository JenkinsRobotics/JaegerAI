"""Tests for scripts/push-clients.py URL validation and CLI behavior."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "push-clients.py"
SPEC = importlib.util.spec_from_file_location("push_clients", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
push_clients = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(push_clients)


def test_validate_gateway_url_accepts_tailscale_https_and_loopback() -> None:
    assert push_clients.validate_gateway_url("https://your-mac.example.ts.net:8445") == (
        "https://your-mac.example.ts.net:8445"
    )
    assert push_clients.validate_gateway_url("http://127.0.0.1:33418") == "http://127.0.0.1:33418"
    assert push_clients.validate_gateway_url("http://localhost:8790") == "http://localhost:8790"


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "http://your-mac.example.ts.net:8445",
        "https://user:pass@your-mac.example.ts.net:8445",
        "file:///etc/passwd",
        "ftp://example.com",
    ],
)
def test_validate_gateway_url_rejects_insecure_or_malformed(bad_url: str) -> None:
    with pytest.raises(ValueError):
        push_clients.validate_gateway_url(bad_url)
