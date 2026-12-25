"""Pure-stdlib GGUF v2/v3 Binary Metadata & 32 GB Memory Inspector extension.

Salvaged from ``jaeger-module-omni``:
- ``jaeger_omni_v2/gguf_read.py``

Refactored to 100% Python standard library (zero ``numpy`` or ``llama-cpp``
dependency). Inspects GGUF binary headers, KV metadata, tensor quantization
distributions, total parameter counts, and Apple Silicon 32 GB memory fit.
"""

from __future__ import annotations

from collections import Counter
import io
import logging
import math
from pathlib import Path
import struct
from typing import Any, BinaryIO, Mapping

logger = logging.getLogger(__name__)

_GGUF_MAGIC = b"GGUF"
_MAX_STRING_BYTES = 1024 * 1024  # 1 MiB safety cap for untrusted GGUF strings
_MAX_ARRAY_ITEMS_KEPT = 32

_SCALAR_FORMATS: dict[int, tuple[str, int]] = {
    0: ("<B", 1),   # UINT8
    1: ("<b", 1),   # INT8
    2: ("<H", 2),   # UINT16
    3: ("<h", 2),   # INT16
    4: ("<I", 4),   # UINT32
    5: ("<i", 4),   # INT32
    6: ("<f", 4),   # FLOAT32
    7: ("<?", 1),   # BOOL
    10: ("<Q", 8),  # UINT64
    11: ("<q", 8),  # INT64
    12: ("<d", 8),  # FLOAT64
}

GGML_TYPES: dict[int, str] = {
    0: "F32",
    1: "F16",
    2: "Q4_0",
    3: "Q4_1",
    6: "Q5_0",
    7: "Q5_1",
    8: "Q8_0",
    9: "Q8_1",
    10: "Q2_K",
    11: "Q3_K",
    12: "Q4_K",
    13: "Q5_K",
    14: "Q6_K",
    15: "Q8_K",
    30: "BF16",
}

# (elements_per_block, bytes_per_block)
GGML_BLOCK_LAYOUT: dict[str, tuple[int, int]] = {
    "F32": (1, 4),
    "F16": (1, 2),
    "BF16": (1, 2),
    "Q4_0": (32, 18),
    "Q4_1": (32, 20),
    "Q5_0": (32, 22),
    "Q5_1": (32, 24),
    "Q8_0": (32, 34),
    "Q8_1": (32, 36),
    "Q2_K": (256, 84),
    "Q3_K": (256, 110),
    "Q4_K": (256, 144),
    "Q5_K": (256, 176),
    "Q6_K": (256, 210),
    "Q8_K": (256, 292),
}


def _read_exact(stream: BinaryIO, n: int) -> bytes:
    data = stream.read(n)
    if len(data) != n:
        raise ValueError(f"Unexpected EOF in GGUF stream (wanted {n} bytes, got {len(data)}).")
    return data


def _read_u32(stream: BinaryIO) -> int:
    return int(struct.unpack("<I", _read_exact(stream, 4))[0])


def _read_u64(stream: BinaryIO) -> int:
    return int(struct.unpack("<Q", _read_exact(stream, 8))[0])


def _read_string(stream: BinaryIO) -> str:
    length = _read_u64(stream)
    if length > _MAX_STRING_BYTES:
        raise ValueError(f"GGUF string length {length} exceeds safety limit {_MAX_STRING_BYTES}.")
    return _read_exact(stream, length).decode("utf-8", "replace")


def _skip_value(stream: BinaryIO, vtype: int) -> None:
    if vtype == 8:
        length = _read_u64(stream)
        stream.seek(length, io.SEEK_CUR)
        return
    if vtype == 9:
        elem_type = _read_u32(stream)
        count = _read_u64(stream)
        if elem_type in _SCALAR_FORMATS:
            _, size = _SCALAR_FORMATS[elem_type]
            stream.seek(count * size, io.SEEK_CUR)
            return
        for _ in range(count):
            _skip_value(stream, elem_type)
        return
    if vtype in _SCALAR_FORMATS:
        _, size = _SCALAR_FORMATS[vtype]
        stream.seek(size, io.SEEK_CUR)
        return
    raise ValueError(f"Unsupported GGUF metadata value type: {vtype}")


def _read_value(stream: BinaryIO, vtype: int | None = None) -> Any:
    t = _read_u32(stream) if vtype is None else vtype
    if t == 8:
        return _read_string(stream)
    if t == 9:
        elem_type = _read_u32(stream)
        count = _read_u64(stream)
        sample: list[Any] = []
        keep = min(count, _MAX_ARRAY_ITEMS_KEPT)
        for _ in range(keep):
            sample.append(_read_value(stream, elem_type))
        rem = count - keep
        if rem > 0:
            if elem_type in _SCALAR_FORMATS:
                _, size = _SCALAR_FORMATS[elem_type]
                stream.seek(rem * size, io.SEEK_CUR)
            else:
                for _ in range(rem):
                    _skip_value(stream, elem_type)
        if count > _MAX_ARRAY_ITEMS_KEPT:
            return {"_array_length": count, "sample": sample}
        return sample
    if t in _SCALAR_FORMATS:
        fmt, size = _SCALAR_FORMATS[t]
        return struct.unpack(fmt, _read_exact(stream, size))[0]
    raise ValueError(f"Unsupported GGUF metadata value type: {t}")


class GGUFInspector:
    """Reads GGUF v2/v3 headers, metadata, tensor tables, and estimates RAM fit."""

    def inspect_stream(
        self,
        stream: BinaryIO,
        *,
        file_size_bytes: int | None = None,
        max_tensors_listed: int = 64,
        ram_budget_gb: float = 32.0,
    ) -> dict[str, Any]:
        magic = _read_exact(stream, 4)
        if magic != _GGUF_MAGIC:
            raise ValueError(f"Invalid GGUF magic {magic!r}; expected b'GGUF'.")
        version = _read_u32(stream)
        tensor_count = _read_u64(stream)
        kv_count = _read_u64(stream)

        metadata: dict[str, Any] = {}
        for _ in range(kv_count):
            key = _read_string(stream)
            metadata[key] = _read_value(stream)

        quant_counts: Counter[str] = Counter()
        total_params = 0
        estimated_weight_bytes = 0
        tensors_preview: list[dict[str, Any]] = []

        for idx in range(tensor_count):
            name = _read_string(stream)
            n_dims = _read_u32(stream)
            dims = [_read_u64(stream) for _ in range(n_dims)]
            ggml_type_id = _read_u32(stream)
            offset = _read_u64(stream)
            qname = GGML_TYPES.get(ggml_type_id, f"UNKNOWN_{ggml_type_id}")
            quant_counts[qname] += 1

            elems = math.prod(dims) if dims else 0
            total_params += elems
            if qname in GGML_BLOCK_LAYOUT and elems > 0:
                per_block, block_bytes = GGML_BLOCK_LAYOUT[qname]
                blocks = math.ceil(elems / per_block)
                estimated_weight_bytes += blocks * block_bytes

            if idx < max_tensors_listed:
                tensors_preview.append(
                    {"name": name, "dims": dims, "quant": qname, "offset": offset}
                )

        alignment = int(metadata.get("general.alignment", 32) or 32)
        pos = stream.tell()
        data_offset = pos + (-pos) % alignment

        arch = str(metadata.get("general.architecture") or "unknown")
        model_name = str(metadata.get("general.name") or "")
        ctx_len = int(metadata.get(f"{arch}.context_length", 4096) or 4096)
        block_count = int(metadata.get(f"{arch}.block_count", 0) or 0)
        head_count_kv = int(
            metadata.get(f"{arch}.attention.head_count_kv")
            or metadata.get(f"{arch}.attention.head_count")
            or 0
        )
        embed_len = int(metadata.get(f"{arch}.embedding_length", 0) or 0)
        head_count = int(metadata.get(f"{arch}.attention.head_count", 0) or 0)
        head_dim = (embed_len // head_count) if (embed_len > 0 and head_count > 0) else 128

        mem = self.estimate_memory(
            weight_bytes=file_size_bytes if (file_size_bytes and file_size_bytes > estimated_weight_bytes) else estimated_weight_bytes,
            context_length=min(ctx_len, 8192),
            layers=block_count,
            kv_heads=head_count_kv,
            head_dim=head_dim,
            ram_budget_gb=ram_budget_gb,
        )

        return {
            "version": version,
            "architecture": arch,
            "model_name": model_name,
            "tensor_count": tensor_count,
            "kv_count": kv_count,
            "total_parameters": total_params,
            "quantization_distribution": dict(sorted(quant_counts.items())),
            "data_offset": data_offset,
            "metadata_keys": sorted(metadata.keys()),
            "metadata_summary": {
                k: v for k, v in metadata.items()
                if k.startswith("general.") or k.startswith(f"{arch}.")
            },
            "tensors_preview": tensors_preview,
            "memory_estimate": mem,
        }

    def inspect_file(self, path: str | Path, *, ram_budget_gb: float = 32.0) -> dict[str, Any]:
        target = Path(path).expanduser().resolve()
        if not target.is_file():
            raise FileNotFoundError(f"GGUF file not found: {target}")
        size = target.stat().st_size
        with target.open("rb") as fh:
            report = self.inspect_stream(fh, file_size_bytes=size, ram_budget_gb=ram_budget_gb)
        report["path"] = str(target)
        report["file_size_bytes"] = size
        return report

    @staticmethod
    def estimate_memory(
        *,
        weight_bytes: int,
        context_length: int = 8192,
        layers: int = 32,
        kv_heads: int = 8,
        head_dim: int = 128,
        kv_bytes_per_elem: int = 2,
        runtime_overhead_gb: float = 1.5,
        ram_budget_gb: float = 32.0,
        safe_ceiling_ratio: float = 0.72,
    ) -> dict[str, Any]:
        """Estimate model + KV-cache unified memory footprint vs Apple Silicon budget."""
        weights_gb = max(0.0, float(weight_bytes) / (1024.0**3))
        kv_bytes = 2 * max(0, int(layers)) * max(0, int(kv_heads)) * max(0, int(head_dim)) * max(0, int(context_length)) * max(1, int(kv_bytes_per_elem))
        kv_gb = kv_bytes / (1024.0**3)
        total_gb = weights_gb + kv_gb + max(0.0, float(runtime_overhead_gb))
        safe_ceiling_gb = max(1.0, float(ram_budget_gb) * float(safe_ceiling_ratio))
        return {
            "weights_gb": round(weights_gb, 3),
            "kv_cache_gb": round(kv_gb, 3),
            "runtime_overhead_gb": round(float(runtime_overhead_gb), 3),
            "estimated_total_gb": round(total_gb, 3),
            "ram_budget_gb": round(float(ram_budget_gb), 2),
            "safe_ceiling_gb": round(safe_ceiling_gb, 2),
            "fits_budget": total_gb <= safe_ceiling_gb,
            "headroom_gb": round(safe_ceiling_gb - total_gb, 3),
        }


_INSPECTOR = GGUFInspector()
_STATE: dict[str, Any] = {"inspections": 0, "estimates": 0, "config": {}}


def _handle_inspect(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    args = arguments or {}
    path = str(args.get("path") or "").strip()
    if not path:
        raise ValueError("path is required.")
    ram_budget_gb = float(args.get("ram_budget_gb", _STATE["config"].get("ram_budget_gb", 32.0)))
    _STATE["inspections"] += 1
    return _INSPECTOR.inspect_file(path, ram_budget_gb=ram_budget_gb)


def _handle_estimate(arguments: Mapping[str, Any] | None) -> dict[str, Any]:
    args = arguments or {}
    _STATE["estimates"] += 1
    return _INSPECTOR.estimate_memory(
        weight_bytes=int(args.get("weight_bytes", 0)),
        context_length=int(args.get("context_length", 8192)),
        layers=int(args.get("layers", 32)),
        kv_heads=int(args.get("kv_heads", 8)),
        head_dim=int(args.get("head_dim", 128)),
        ram_budget_gb=float(args.get("ram_budget_gb", _STATE["config"].get("ram_budget_gb", 32.0))),
    )


def _on_config_change(payload: Mapping[str, Any] | None) -> dict[str, Any]:
    if isinstance(payload, Mapping):
        _STATE["config"] = dict(payload)
    return {"engine": "gguf-model-inspector", "ram_budget_gb": _STATE["config"].get("ram_budget_gb", 32.0)}


def register(ctx: Any) -> None:
    """Register GGUF model inspector tools, hook, and engine slot."""
    _STATE["config"] = dict(getattr(ctx, "config", {}) or {})
    ctx.register_tool(
        "inspect_gguf_file",
        _handle_inspect,
        description="Inspect a local GGUF v2/v3 file's header, KV metadata, tensor quantization mix, parameter count, and 32 GB Apple Silicon RAM fit.",
        parameters={
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to a local .gguf file."},
                "ram_budget_gb": {"type": "number", "description": "Total unified memory budget in GB (default 32.0)."},
            },
            "required": ["path"],
        },
        read_only=True,
    )
    ctx.register_tool(
        "estimate_gguf_memory",
        _handle_estimate,
        description="Estimate unified memory footprint (weights + KV cache + runtime overhead) against a RAM budget.",
        parameters={
            "type": "object",
            "properties": {
                "weight_bytes": {"type": "integer", "description": "Model weight size in bytes."},
                "context_length": {"type": "integer", "description": "Target context window length."},
                "layers": {"type": "integer", "description": "Transformer layer count."},
                "kv_heads": {"type": "integer", "description": "Key-value attention head count."},
                "head_dim": {"type": "integer", "description": "Attention head dimension."},
                "ram_budget_gb": {"type": "number", "description": "Total unified memory budget in GB (default 32.0)."},
            },
            "required": ["weight_bytes"],
        },
        read_only=True,
    )
    if hasattr(ctx, "on"):
        ctx.on("on_config_change", _on_config_change)
    if hasattr(ctx, "register_slot"):
        ctx.register_slot(
            "engine",
            "gguf-model-inspector",
            _INSPECTOR,
            priority=80,
            description="Pure-stdlib GGUF v2/v3 metadata, quantization, and 32 GB Apple Silicon memory inspector.",
            capabilities=("gguf_header", "tensor_quant_audit", "ram_budget_fit"),
        )


def teardown() -> None:
    """Reset in-memory counters and config."""
    _STATE["inspections"] = 0
    _STATE["estimates"] = 0
    _STATE["config"] = {}
