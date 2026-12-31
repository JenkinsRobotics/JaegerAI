"""Acceptance test asserting Avatar Home fast loop is strictly MLX/oMLX only (zero Ollama, zero ONNX)."""

from __future__ import annotations

import ast
from pathlib import Path

AVATAR_LOOP_DIR = Path(__file__).resolve().parents[2] / "src" / "jaeger_realtime" / "avatar_loop"


def test_avatar_loop_has_zero_ollama_or_onnx_imports_and_endpoints() -> None:
    py_files = sorted(AVATAR_LOOP_DIR.rglob("*.py"))
    assert py_files, f"No Python files found in {AVATAR_LOOP_DIR}"

    for path in py_files:
        src = path.read_text(encoding="utf-8")
        lowered = src.lower()
        assert "11434" not in lowered, f"Ollama port 11434 referenced in {path}"
        assert "api/chat" not in lowered, f"Ollama endpoint referenced in {path}"
        assert "api/generate" not in lowered, f"Ollama endpoint referenced in {path}"

        tree = ast.parse(src, filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    name = alias.name.lower()
                    assert "ollama" not in name, f"Ollama import {alias.name} in {path}"
                    assert "onnx" not in name, f"ONNX import {alias.name} in {path}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                mod = node.module.lower()
                assert "ollama" not in mod, f"Ollama import {node.module} in {path}"
                assert "onnx" not in mod, f"ONNX import {node.module} in {path}"
