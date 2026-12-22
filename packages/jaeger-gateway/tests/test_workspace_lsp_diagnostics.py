"""Unit tests for `/v1/workspace/lsp/diagnostics` backed by `jaeger-lsp`."""

from __future__ import annotations

from pathlib import Path
import pytest

from jaeger_gateway.routes_workspace import _payload
from jaeger_gateway.tool_workspace import ToolWorkspace


def test_workspace_lsp_diagnostics_reports_clean_and_broken_python(tmp_path: Path) -> None:
    ws = ToolWorkspace(tmp_path)
    good = tmp_path / "good.py"
    good.write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    res_good = _payload("lsp/diagnostics", {"path": str(good)}, ws, None)
    assert res_good["ok"] is True
    assert res_good["language"] == "python"
    assert res_good["error_count"] == 0

    bad = tmp_path / "bad.py"
    bad.write_text("def broken(:\n    pass\n", encoding="utf-8")
    res_bad = _payload("lsp/diagnostics", {"path": str(bad)}, ws, None)
    assert res_bad["ok"] is False
    assert res_bad["error_count"] >= 1
    assert res_bad["diagnostics"][0]["line"] == 1


def test_workspace_lsp_diagnostics_blocks_disallowed_paths(tmp_path: Path) -> None:
    ws = ToolWorkspace(tmp_path)
    secret = tmp_path / ".env"
    secret.write_text("SECRET=1\n", encoding="utf-8")
    with pytest.raises(PermissionError):
        _payload("lsp/diagnostics", {"path": str(secret)}, ws, None)
