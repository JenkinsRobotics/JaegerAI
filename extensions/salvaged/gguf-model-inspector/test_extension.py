"""Isolated pytest suite for extensions/salvaged/gguf-model-inspector."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import struct
from typing import Any

import pytest


class _StubContext:
    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = dict(config or {})
        self.tools: dict[str, Any] = {}
        self.hooks: dict[str, list[Any]] = {}
        self.slots: dict[tuple[str, str], Any] = {}

    def register_tool(self, name: str, handler: Any = None, **_kwargs: Any) -> None:
        self.tools[name] = handler

    def on(self, hook_name: str, callback: Any) -> None:
        self.hooks.setdefault(hook_name, []).append(callback)

    def register_slot(self, slot_type: str, name: str, impl: Any, **_kwargs: Any) -> None:
        self.slots[(slot_type, name)] = impl


def _load_module():
    entry = Path(__file__).parent / "extension.py"
    spec = importlib.util.spec_from_file_location("salvaged_gguf_test", str(entry))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _pack_str(text: str) -> bytes:
    raw = text.encode("utf-8")
    return struct.pack("<Q", len(raw)) + raw


def _build_synthetic_gguf(path: Path) -> Path:
    buf = bytearray()
    buf += b"GGUF"
    buf += struct.pack("<I", 3)   # version 3
    buf += struct.pack("<Q", 2)   # 2 tensors
    buf += struct.pack("<Q", 5)   # 5 KV entries

    # KV 1: general.architecture = "gemma" (type 8 = string)
    buf += _pack_str("general.architecture") + struct.pack("<I", 8) + _pack_str("gemma")
    # KV 2: general.name = "Synthetic-Gemma-Test"
    buf += _pack_str("general.name") + struct.pack("<I", 8) + _pack_str("Synthetic-Gemma-Test")
    # KV 3: gemma.context_length = 8192 (type 4 = uint32)
    buf += _pack_str("gemma.context_length") + struct.pack("<I", 4) + struct.pack("<I", 8192)
    # KV 4: gemma.block_count = 24
    buf += _pack_str("gemma.block_count") + struct.pack("<I", 4) + struct.pack("<I", 24)
    # KV 5: gemma.attention.head_count_kv = 4
    buf += _pack_str("gemma.attention.head_count_kv") + struct.pack("<I", 4) + struct.pack("<I", 4)

    # Tensor 1: tok_embd.weight [256, 512] Q4_K (type 12)
    buf += _pack_str("tok_embd.weight") + struct.pack("<I", 2) + struct.pack("<QQ", 256, 512) + struct.pack("<I", 12) + struct.pack("<Q", 0)
    # Tensor 2: output_norm.weight [512] F32 (type 0)
    buf += _pack_str("output_norm.weight") + struct.pack("<I", 1) + struct.pack("<Q", 512) + struct.pack("<I", 0) + struct.pack("<Q", 73728)

    path.write_bytes(bytes(buf))
    return path


def test_inspect_synthetic_gguf_file(tmp_path: Path) -> None:
    mod = _load_module()
    gguf_file = _build_synthetic_gguf(tmp_path / "model.gguf")
    report = mod.GGUFInspector().inspect_file(gguf_file)

    assert report["version"] == 3
    assert report["architecture"] == "gemma"
    assert report["model_name"] == "Synthetic-Gemma-Test"
    assert report["tensor_count"] == 2
    assert report["total_parameters"] == 256 * 512 + 512
    assert report["quantization_distribution"] == {"F32": 1, "Q4_K": 1}
    assert report["memory_estimate"]["fits_budget"] is True


def test_invalid_magic_rejected(tmp_path: Path) -> None:
    mod = _load_module()
    bad = tmp_path / "bad.gguf"
    bad.write_bytes(b"NOPE12345678")
    with pytest.raises(ValueError, match="Invalid GGUF magic"):
        mod.GGUFInspector().inspect_file(bad)


def test_memory_budget_fit_32gb() -> None:
    mod = _load_module()
    small = mod.GGUFInspector.estimate_memory(
        weight_bytes=5 * (1024**3), context_length=8192, layers=32, kv_heads=8, head_dim=128, ram_budget_gb=32.0
    )
    assert small["fits_budget"] is True

    huge = mod.GGUFInspector.estimate_memory(
        weight_bytes=28 * (1024**3), context_length=8192, layers=64, kv_heads=8, head_dim=128, ram_budget_gb=32.0
    )
    assert huge["fits_budget"] is False
    assert huge["headroom_gb"] < 0


def test_register_and_teardown(tmp_path: Path) -> None:
    mod = _load_module()
    gguf_file = _build_synthetic_gguf(tmp_path / "reg.gguf")
    ctx = _StubContext({"ram_budget_gb": 32.0})
    mod.register(ctx)
    assert "inspect_gguf_file" in ctx.tools
    assert "estimate_gguf_memory" in ctx.tools
    assert ("engine", "gguf-model-inspector") in ctx.slots
    assert "on_config_change" in ctx.hooks

    res = ctx.tools["inspect_gguf_file"]({"path": str(gguf_file)})
    assert res["architecture"] == "gemma"
    mod.teardown()
