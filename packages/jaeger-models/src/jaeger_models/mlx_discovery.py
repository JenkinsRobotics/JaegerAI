"""Dynamic oMLX and local MLX model discovery (no hardcoded model names).

Discovers available local Apple Silicon MLX models from:
1. A running oMLX server (/admin/api/models, /v1/models, and resident status),
2. The local oMLX models directory (~/.omlx/models), and
3. The local HuggingFace Hub MLX model cache (~/.cache/huggingface/hub).

MLX / oMLX only; never queries Ollama and never hardcodes model names.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from jaeger_models.omlx import (
    ResidencyProbeError,
    bare_local_model_id,
    list_omlx_models,
    list_resident_omlx_models,
    resolve_omlx_base_url,
)

logger = logging.getLogger(__name__)

DEFAULT_OMLX_MODELS_DIR = Path.home() / ".omlx" / "models"
DEFAULT_HF_CACHE_DIR = Path.home() / ".cache" / "huggingface" / "hub"

_VISION_TOKEN_RE = re.compile(r"(?:^|[-_/.:])(?:vl|vlm|vision|multimodal|omni)(?:$|[-_/.:])", re.IGNORECASE)
_VOICE_TOKEN_RE = re.compile(
    r"(?:^|[-_/.:])(?:tts|stt|asr|speech|audio|voice|omni|transcri\w*|tdt|whisper)(?:$|[-_/.:])",
    re.IGNORECASE,
)
_CODE_TOKEN_RE = re.compile(r"(?:^|[-_/.:])(?:coder|code|coding|fim)(?:$|[-_/.:])", re.IGNORECASE)
_NON_CHAT_ONLY_RE = re.compile(
    r"(?:^|[-_/.:])(?:tts|stt|asr|embed\w*|rerank\w*|tokenizer|diffusion|turbo|yolo|onnx|vad|transcri\w*|whisper|tdt)(?:$|[-_/.:])",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class DiscoveredMlxModel:
    """One dynamically discovered local oMLX or MLX model."""

    model_id: str
    raw_id: str
    source: str  # "omlx_server" | "omlx_dir" | "hf_cache"
    backend: str  # "omlx" | "mlx"
    capabilities: tuple[str, ...] = ("chat",)
    size_bytes: int | None = None
    resident: bool = False
    path: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_id": self.model_id,
            "raw_id": self.raw_id,
            "source": self.source,
            "backend": self.backend,
            "capabilities": list(self.capabilities),
            "size_bytes": self.size_bytes,
            "resident": self.resident,
            "path": self.path,
        }


@dataclass(frozen=True, slots=True)
class LocalMlxDiscoveryResult:
    """Aggregated result of querying oMLX server and scanning local MLX caches."""

    models: tuple[DiscoveredMlxModel, ...] = ()
    server_url: str = ""
    server_reachable: bool = False
    errors: tuple[str, ...] = ()
    sources_checked: tuple[str, ...] = field(default_factory=tuple)
    server_status: str = "unknown"  # "ok" | "auth_required" | "http_error" | "invalid_response" | "unreachable"
    server_http_status: int | None = None

    def select_for_task(self, task_kind: str) -> DiscoveredMlxModel | None:
        """Select the best discovered local model supporting task_kind."""
        tk = str(task_kind or "chat").strip().lower()
        candidates = [m for m in self.models if tk in m.capabilities]
        if not candidates and tk == "code":
            candidates = [m for m in self.models if "chat" in m.capabilities]
        if not candidates:
            return None
        source_rank = {"omlx_server": 0, "omlx_dir": 1, "hf_cache": 2}
        candidates.sort(
            key=lambda m: (
                0 if m.resident else 1,
                source_rank.get(m.source, 9),
                0 if tk in m.capabilities else 1,
                m.model_id,
            )
        )
        return candidates[0]

    def to_dict(self) -> dict[str, Any]:
        return {
            "server_url": self.server_url,
            "server_reachable": self.server_reachable,
            "sources_checked": list(self.sources_checked),
            "model_count": len(self.models),
            "models": [m.to_dict() for m in self.models],
            "errors": list(self.errors),
            "server_status": self.server_status,
            "server_http_status": self.server_http_status,
        }


def _read_json_mapping(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return dict(raw) if isinstance(raw, Mapping) else {}
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        logger.debug("Skipping unreadable JSON %s: %s", path, exc)
        return {}


def infer_mlx_capabilities(
    model_id: str,
    config: Mapping[str, Any] | None = None,
) -> tuple[str, ...]:
    """Infer supported task kinds (chat/code/vision/voice) from config metadata and generic tags."""
    cfg = config or {}
    caps: list[str] = []
    name = str(model_id or "").strip()
    archs = " ".join(str(a) for a in (cfg.get("architectures") or ()))
    model_type = str(cfg.get("model_type") or "")
    combined = f"{name}:{archs}:{model_type}".replace(" ", ":")

    has_vision = bool(cfg.get("vision_config")) or bool(_VISION_TOKEN_RE.search(combined))
    has_voice = bool(cfg.get("audio_config") or cfg.get("speech_config")) or bool(_VOICE_TOKEN_RE.search(combined))
    has_code = bool(_CODE_TOKEN_RE.search(combined))
    is_non_chat_only = (
        bool(_NON_CHAT_ONLY_RE.search(name) or _NON_CHAT_ONLY_RE.search(model_type))
        and not bool(cfg.get("text_config"))
    )

    if not is_non_chat_only:
        caps.append("chat")
        caps.append("code")
    elif has_code:
        caps.append("code")
    if has_vision:
        caps.append("vision")
    if has_voice:
        caps.append("voice")
    if not caps and not is_non_chat_only:
        caps.append("chat")
    return tuple(dict.fromkeys(caps))


def is_mlx_model_dir(model_dir: Path) -> bool:
    """Return True when model_dir contains an MLX-compatible config and weight files."""
    if not model_dir.is_dir():
        return False
    cfg_path = model_dir / "config.json"
    if not cfg_path.is_file():
        return False
    try:
        has_weights = any(
            entry.is_file() and entry.suffix.lower() in (".safetensors", ".npz") and entry.stat().st_size > 0
            for entry in model_dir.iterdir()
        )
    except OSError as exc:
        logger.debug("Cannot inspect MLX model directory %s: %s", model_dir, exc)
        return False
    # GGUF-only and weightless directories have no usable MLX weights.
    if not has_weights:
        return False
    cfg = _read_json_mapping(cfg_path)
    if any(k in cfg for k in ("quantization", "quantization_config", "mlx_version")):
        return True
    lower_path = str(model_dir).lower()
    return "mlx" in lower_path or "omlx" in lower_path


def _dir_size_bytes(directory: Path) -> int:
    total = 0
    try:
        for entry in directory.iterdir():
            if entry.is_file():
                total += entry.stat().st_size
    except OSError as exc:
        logger.debug("Could not stat model directory %s: %s", directory, exc)
    return total


def scan_omlx_models_dir(models_dir: Path | None = None) -> list[DiscoveredMlxModel]:
    """Scan the local oMLX models directory for installed MLX models."""
    root = Path(models_dir).expanduser() if models_dir is not None else DEFAULT_OMLX_MODELS_DIR
    if not root.is_dir():
        return []
    found: list[DiscoveredMlxModel] = []
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name.lower())
    except OSError as exc:
        logger.debug("Failed listing oMLX models dir %s: %s", root, exc)
        return []
    for entry in entries:
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        if is_mlx_model_dir(entry):
            cfg = _read_json_mapping(entry / "config.json")
            raw_id = entry.name
            found.append(
                DiscoveredMlxModel(
                    model_id=f"omlx:{raw_id}",
                    raw_id=raw_id,
                    source="omlx_dir",
                    backend="omlx",
                    capabilities=infer_mlx_capabilities(raw_id, cfg),
                    size_bytes=_dir_size_bytes(entry) or None,
                    resident=False,
                    path=str(entry),
                )
            )
    return found


def _latest_snapshot_dir(repo_dir: Path) -> Path | None:
    snap_root = repo_dir / "snapshots"
    if not snap_root.is_dir():
        return None
    try:
        snaps = [p for p in snap_root.iterdir() if p.is_dir()]
    except OSError as exc:
        logger.debug("Failed listing snapshots in %s: %s", snap_root, exc)
        return None
    if not snaps:
        return None
    snaps.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return snaps[0]


def scan_hf_mlx_cache(cache_dir: Path | None = None) -> list[DiscoveredMlxModel]:
    """Scan a HuggingFace Hub cache directory for locally cached MLX models."""
    root = Path(cache_dir).expanduser() if cache_dir is not None else DEFAULT_HF_CACHE_DIR
    if not root.is_dir():
        return []
    found: list[DiscoveredMlxModel] = []
    try:
        entries = sorted(root.iterdir(), key=lambda p: p.name.lower())
    except OSError as exc:
        logger.debug("Failed listing HF cache dir %s: %s", root, exc)
        return []
    for entry in entries:
        if not entry.is_dir() or not entry.name.startswith("models--"):
            continue
        parts = entry.name.split("--")
        if len(parts) < 3:
            continue
        repo_id = "/".join(parts[1:])
        if "gguf" in repo_id.lower():
            continue
        snap = _latest_snapshot_dir(entry)
        if snap is None or not is_mlx_model_dir(snap):
            continue
        cfg = _read_json_mapping(snap / "config.json")
        found.append(
            DiscoveredMlxModel(
                model_id=f"mlx:{repo_id}",
                raw_id=repo_id,
                source="hf_cache",
                backend="mlx",
                capabilities=infer_mlx_capabilities(repo_id, cfg),
                size_bytes=_dir_size_bytes(snap) or None,
                resident=False,
                path=str(snap),
            )
        )
    return found


def _norm_key(raw_id: str) -> str:
    bare = bare_local_model_id(raw_id)
    return bare.rsplit("/", 1)[-1].strip().lower()


def discover_local_mlx_models(
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    omlx_models_dir: Path | None = None,
    hf_cache_dir: Path | None = None,
    timeout_s: float = 2.5,
    include_cache: bool = True,
) -> LocalMlxDiscoveryResult:
    """Discover local MLX/oMLX models from live oMLX server and local caches."""
    server_url = resolve_omlx_base_url(base_url)
    errors: list[str] = []
    sources: list[str] = ["omlx_server"]
    by_key: dict[str, DiscoveredMlxModel] = {}

    resident_keys: set[str] = set()
    server_reachable = False
    server_status = "unreachable"
    server_http_status: int | None = None
    try:
        residents = list_resident_omlx_models(
            base_url=server_url, api_key=api_key, timeout_s=timeout_s, strict=True
        )
        server_reachable = True
        server_status = "ok"
        server_http_status = 200
        for row in residents:
            rid = str(row.get("id") or "").strip()
            if rid:
                resident_keys.add(_norm_key(rid))
    except ResidencyProbeError as exc:
        errors.append(f"omlx_residency_probe: {exc}")
        server_http_status = exc.status_code
        if exc.status_code is not None:
            # Any HTTP response proves that the server is reachable.
            server_reachable = True
            server_status = "auth_required" if exc.status_code in (401, 403) else "http_error"
        elif isinstance(exc.__cause__, ValueError):
            server_reachable = True
            server_status = "invalid_response"

    server_rows = list_omlx_models(base_url=server_url, api_key=api_key, timeout_s=timeout_s)
    if server_rows and server_status in ("unreachable", "http_error", "invalid_response"):
        server_reachable = True
        server_status = "ok"
        server_http_status = 200
    for row in server_rows:
        mid = str(row.get("id") or "").strip()
        if not mid or mid.lower().endswith((".gguf", ".ggml", ".onnx")):
            continue
        raw_id = bare_local_model_id(mid)
        key = _norm_key(raw_id)
        by_key[key] = DiscoveredMlxModel(
            model_id=mid if mid.startswith("omlx:") else f"omlx:{raw_id}",
            raw_id=raw_id,
            source="omlx_server",
            backend="omlx",
            capabilities=infer_mlx_capabilities(raw_id),
            size_bytes=row.get("size") if isinstance(row.get("size"), int) else None,
            resident=key in resident_keys,
        )

    if include_cache:
        sources.extend(("omlx_dir", "hf_cache"))
        for model in (*scan_omlx_models_dir(omlx_models_dir), *scan_hf_mlx_cache(hf_cache_dir)):
            key = _norm_key(model.raw_id)
            if key not in by_key:
                by_key[key] = model

    ordered = tuple(
        sorted(
            by_key.values(),
            key=lambda m: (0 if m.resident else 1, 0 if m.source == "omlx_server" else 1, m.model_id),
        )
    )
    return LocalMlxDiscoveryResult(
        models=ordered,
        server_url=server_url,
        server_reachable=server_reachable,
        errors=tuple(errors),
        sources_checked=tuple(sources),
        server_status=server_status,
        server_http_status=server_http_status,
    )
