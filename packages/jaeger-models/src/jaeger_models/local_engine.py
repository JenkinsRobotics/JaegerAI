"""Native in-process Apple Silicon MLX & universal GGUF chat engines for jaeger-models.

Eliminates any hard requirement on the external Ollama app:
- On Apple Silicon Macs, :class:`MlxLocalModel` runs ``mlx-lm`` natively in unified
  Metal memory (~15-35% faster than llama.cpp/Ollama on the same 4-bit weights).
- Everywhere (macOS Metal, Linux, Windows, CPU/GPU), :class:`LlamaCppChatModel` runs
  ``.gguf`` models directly in-process via ``llama-cpp-python``.
- Enforces Jaeger's 32 GB Apple Silicon budget: at most **1 heavy local chat model**
  is resident in memory at a time (swapping models cleanly unloads the previous one).
"""

from __future__ import annotations

import gc
import importlib.util
import json
import os
import platform
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence

from jaeger_contracts import ModelProfile

from .providers import _emit_delta, _normalize_messages_for_openai, _to_openai_tools
import logging

logger = logging.getLogger(__name__)

__all__ = [
    "BUILTIN_ON_DEVICE_CATALOG",
    "LlamaCppChatModel",
    "MlxLocalModel",
    "discover_local_models",
    "install_local_model",
    "is_apple_silicon",
    "list_resident_local_models",
    "mlx_available",
    "on_device_runtime_info",
    "resolve_gguf_path",
    "resolve_mlx_source",
    "unload_resident_local_model",
]

_SAFE_DIR_RE = re.compile(r"[^A-Za-z0-9._-]+")

# Curated, verified open-weights models that run 100% inside Jaeger (no Ollama required).
BUILTIN_ON_DEVICE_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "mlx:mlx-community/Qwen3-8B-4bit",
        "label": "Qwen 3 8B",
        "runtime": "mlx",
        "provider": "local_mlx",
        "hf_repo": "mlx-community/Qwen3-8B-4bit",
        "size_gb": 4.8,
        "min_ram_gb": 12,
        "tags": ["Apple Silicon", "Everyday", "Recommended"],
        "description": "Fast, sharp everyday assistant tuned for Apple Silicon unified memory.",
    },
    {
        "id": "mlx:mlx-community/Qwen2.5-Coder-7B-Instruct-4bit",
        "label": "Qwen 2.5 Coder 7B",
        "runtime": "mlx",
        "provider": "local_mlx",
        "hf_repo": "mlx-community/Qwen2.5-Coder-7B-Instruct-4bit",
        "size_gb": 4.3,
        "min_ram_gb": 10,
        "tags": ["Apple Silicon", "Coding", "Fast"],
        "description": "Crisp local coding & refactoring model running natively on Apple Metal.",
    },
    {
        "id": "mlx:mlx-community/Ministral-3-3B-Instruct-2512-4bit",
        "label": "Ministral 3 3B (2512)",
        "runtime": "mlx",
        "provider": "local_mlx",
        "hf_repo": "mlx-community/Ministral-3-3B-Instruct-2512-4bit",
        "size_gb": 2.0,
        "min_ram_gb": 6,
        "tags": ["Apple Silicon", "Ultra-Fast", "Compact"],
        "description": "Instant Apache-2.0 replies and summaries for compact Apple Silicon Macs.",
    },
    {
        "id": "mlx:mlx-community/Ministral-3-14B-Instruct-2512-4bit",
        "label": "Ministral 3 14B (2512)",
        "runtime": "mlx",
        "provider": "local_mlx",
        "hf_repo": "mlx-community/Ministral-3-14B-Instruct-2512-4bit",
        "size_gb": 8.5,
        "min_ram_gb": 16,
        "tags": ["Apple Silicon", "Multimodal", "Vision", "Writing", "Reasoning"],
        "description": "Apache-2.0 multimodal text and vision default on 16 GB+ Apple Silicon Macs.",
    },
    {
        "id": "gguf:Qwen_Qwen3-1.7B-Q4_K_M",
        "label": "Qwen 3 1.7B (GGUF)",
        "runtime": "gguf",
        "provider": "local_gguf",
        "hf_repo": "bartowski/Qwen_Qwen3-1.7B-GGUF",
        "hf_filename": "Qwen_Qwen3-1.7B-Q4_K_M.gguf",
        "size_gb": 1.2,
        "min_ram_gb": 4,
        "tags": ["Universal", "Ultra-Fast", "Compact"],
        "description": "Tiny cross-platform GGUF that runs smoothly on any laptop.",
    },
    {
        "id": "gguf:gemma-4-E4B-it-Q4_K_M",
        "label": "Gemma 4 E4B (GGUF)",
        "runtime": "gguf",
        "provider": "local_gguf",
        "hf_repo": "unsloth/gemma-4-E4B-it-GGUF",
        "hf_filename": "gemma-4-E4B-it-Q4_K_M.gguf",
        "size_gb": 5.0,
        "min_ram_gb": 10,
        "tags": ["Universal", "Everyday"],
        "description": "Balanced universal GGUF for private offline chat on any machine.",
    },
)


def is_apple_silicon() -> bool:
    return platform.system() == "Darwin" and platform.machine().lower() in ("arm64", "aarch64")


def mlx_available() -> bool:
    return is_apple_silicon() and importlib.util.find_spec("mlx_lm") is not None


def _llamacpp_available() -> bool:
    return importlib.util.find_spec("llama_cpp") is not None


def _default_state_dir(state_dir: Path | str | None = None) -> Path:
    if state_dir is not None:
        return Path(state_dir).expanduser()
    env_dir = os.environ.get("JAEGER_STATE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / ".jaeger"


def _human_label_from_id(raw: str) -> str:
    clean = raw.split(":", 1)[-1].split("/")[-1]
    clean = re.sub(r"[-_](?:Q4_K_M|Q8_0|Q4_0|4bit|8bit|Instruct|it)$", "", clean, flags=re.IGNORECASE)
    clean = clean.replace("_", " ").replace("-", " ")
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean or raw


def _dir_size_bytes(path: Path) -> int:
    total = 0
    try:
        for p in path.rglob("*"):
            if p.is_file() and not p.is_symlink():
                total += p.stat().st_size
    except OSError:
        pass
    return total


_NON_CHAT_HINTS = (
    "whisper",
    "kokoro",
    "f5-tts",
    "orpheus",
    "bark",
    "chatterbox",
    "embed",
    "rerank",
    "bge-",
    "e5-",
    "nomic-embed",
    "clip",
    "siglip",
)


def _is_chat_mlx_dir(repo_id: str, path: Path) -> bool:
    low = repo_id.lower()
    if any(hint in low for hint in _NON_CHAT_HINTS):
        return False
    return (path / "config.json").is_file() and (
        (path / "tokenizer_config.json").is_file() or (path / "tokenizer.json").is_file()
    )


def _is_chat_gguf(path: Path) -> bool:
    low = path.name.lower()
    if not low.endswith(".gguf"):
        return False
    if low.startswith(("mmproj-", "jevos-", "jevos_")):
        return False
    if "jevos" in path.parent.name.lower():
        return False
    try:
        return path.stat().st_size > 50_000_000  # skip tiny helper/projector files
    except OSError:
        return False


def discover_local_models(state_dir: Path | str | None = None) -> list[dict[str, Any]]:
    """Discover ready on-device MLX & GGUF chat models (zero Ollama required)."""
    root = _default_state_dir(state_dir) / "models"
    found: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    # 1. Native MLX models under <state_dir>/models/mlx/*
    mlx_dir = root / "mlx"
    if mlx_dir.is_dir():
        for sub in sorted(mlx_dir.iterdir()):
            if not sub.is_dir():
                continue
            if not (sub / "config.json").is_file():
                continue
            meta_file = sub / ".jaeger_repo.json"
            repo_id = sub.name
            if meta_file.is_file():
                try:
                    repo_id = str(json.loads(meta_file.read_text(encoding="utf-8")).get("repo_id") or repo_id)
                except (OSError, ValueError):
                    pass
            if not _is_chat_mlx_dir(repo_id, sub):
                continue
            model_id = f"mlx:{repo_id}"
            if model_id in seen_ids:
                continue
            seen_ids.add(model_id)
            sz = _dir_size_bytes(sub)
            found.append({
                "id": model_id,
                "label": _human_label_from_id(repo_id),
                "provider": "local_mlx",
                "runtime": "mlx",
                "size": sz,
                "size_gb": round(sz / (1024 ** 3), 2) if sz else None,
                "path": str(sub),
                "is_cloud": False,
            })

    # 2. Cached MLX models already in HuggingFace hub cache (~/.cache/huggingface/hub)
    hf_hub = Path.home() / ".cache" / "huggingface" / "hub"
    if is_apple_silicon() and hf_hub.is_dir():
        for repo_dir in sorted(hf_hub.glob("models--mlx-community--*")):
            snaps = repo_dir / "snapshots"
            if not snaps.is_dir():
                continue
            snap_dirs = [p for p in snaps.iterdir() if p.is_dir() and (p / "config.json").is_file()]
            if not snap_dirs:
                continue
            parts = repo_dir.name.split("--", 2)
            if len(parts) != 3:
                continue
            repo_id = f"{parts[1]}/{parts[2]}"
            if not _is_chat_mlx_dir(repo_id, snap_dirs[0]):
                continue
            model_id = f"mlx:{repo_id}"
            if model_id in seen_ids:
                continue
            seen_ids.add(model_id)
            blobs = repo_dir / "blobs"
            sz = _dir_size_bytes(blobs) if blobs.is_dir() else _dir_size_bytes(snap_dirs[0])
            found.append({
                "id": model_id,
                "label": _human_label_from_id(repo_id),
                "provider": "local_mlx",
                "runtime": "mlx",
                "size": sz,
                "size_gb": round(sz / (1024 ** 3), 2) if sz else None,
                "path": str(snap_dirs[0]),
                "is_cloud": False,
            })

    # 3. Native GGUF chat models under <state_dir>/models/**
    if root.is_dir():
        for gguf in sorted(root.rglob("*.gguf")):
            if not _is_chat_gguf(gguf):
                continue
            model_id = f"gguf:{gguf.stem}"
            if model_id in seen_ids:
                continue
            seen_ids.add(model_id)
            sz = gguf.stat().st_size
            found.append({
                "id": model_id,
                "label": _human_label_from_id(gguf.stem),
                "provider": "local_gguf",
                "runtime": "gguf",
                "size": sz,
                "size_gb": round(sz / (1024 ** 3), 2),
                "path": str(gguf),
                "is_cloud": False,
            })

    return found


def resolve_gguf_path(slug_or_path: str, state_dir: Path | str | None = None) -> Path:
    raw = (slug_or_path or "").strip()
    if raw.startswith("gguf:"):
        raw = raw.split(":", 1)[1].strip()
    cand = Path(raw).expanduser()
    if cand.is_file():
        return cand.resolve()
    root = _default_state_dir(state_dir) / "models"
    if root.is_dir():
        low = raw.lower()
        for gguf in root.rglob("*.gguf"):
            if gguf.stem.lower() == low or gguf.name.lower() == low:
                return gguf.resolve()
    raise FileNotFoundError(f"Local GGUF model not found: {slug_or_path}")


def resolve_mlx_source(repo_or_path: str, state_dir: Path | str | None = None) -> str:
    raw = (repo_or_path or "").strip()
    if raw.startswith("mlx:"):
        raw = raw.split(":", 1)[1].strip()
    cand = Path(raw).expanduser()
    if cand.is_dir() and (cand / "config.json").is_file():
        return str(cand.resolve())
    safe = _SAFE_DIR_RE.sub("--", raw).strip("-")
    local_dir = _default_state_dir(state_dir) / "models" / "mlx" / safe
    if local_dir.is_dir() and (local_dir / "config.json").is_file():
        return str(local_dir.resolve())
    return raw


def on_device_runtime_info(state_dir: Path | str | None = None) -> dict[str, Any]:
    local_models = discover_local_models(state_dir)
    apple_si = is_apple_silicon()
    has_mlx = mlx_available()
    has_gguf = _llamacpp_available()
    preferred = "mlx" if has_mlx else ("gguf" if has_gguf else "none")
    return {
        "apple_silicon": apple_si,
        "mlx_available": has_mlx,
        "gguf_available": has_gguf,
        "preferred_runtime": preferred,
        "installed_count": len(local_models),
        "installed_models": local_models,
        "catalog": list(BUILTIN_ON_DEVICE_CATALOG),
        "resident_models": list_resident_local_models(),
    }


# --- Single-resident heavy local chat model slot (32 GB Apple Silicon budget) ---

_RESIDENT_LOCK = threading.Lock()
_RESIDENT_SLOT: dict[str, Any] = {
    "key": None,
    "runtime": None,
    "model_id": None,
    "size_gb": 0.0,
    "payload": None,
}


def unload_resident_local_model() -> None:
    """Release the currently loaded heavy in-process MLX or GGUF chat model."""
    with _RESIDENT_LOCK:
        _unload_locked()


def _unload_locked() -> None:
    runtime = _RESIDENT_SLOT.get("runtime")
    payload = _RESIDENT_SLOT.get("payload")
    if payload is not None:
        if runtime == "gguf" and hasattr(payload, "close"):
            try:
                payload.close()
            except Exception:
                logger.debug("Suppressed exception", exc_info=True)
        _RESIDENT_SLOT["payload"] = None
        _RESIDENT_SLOT["key"] = None
        _RESIDENT_SLOT["runtime"] = None
        _RESIDENT_SLOT["model_id"] = None
        _RESIDENT_SLOT["size_gb"] = 0.0
        gc.collect()
        if runtime == "mlx":
            try:
                import mlx.core as mx  # type: ignore[import-not-found]

                if hasattr(mx, "clear_cache"):
                    mx.clear_cache()
                elif hasattr(mx, "metal") and hasattr(mx.metal, "clear_cache"):
                    mx.metal.clear_cache()
            except Exception:
                logger.debug("Suppressed exception", exc_info=True)


def list_resident_local_models() -> list[dict[str, Any]]:
    with _RESIDENT_LOCK:
        if not _RESIDENT_SLOT.get("model_id"):
            return []
        sz = float(_RESIDENT_SLOT.get("size_gb") or 0.0)
        return [{
            "id": str(_RESIDENT_SLOT["model_id"]),
            "runtime": str(_RESIDENT_SLOT["runtime"] or "local"),
            "size_gb": round(sz, 2),
            "vram_gb": round(sz, 2),
            "context_length": 8192,
        }]


class MlxLocalModel:
    """Native Apple Silicon ``mlx-lm`` streaming provider implementing ModelPort."""

    def __init__(self, model: str, *, state_dir: Path | str | None = None) -> None:
        clean = (model or "").strip()
        if clean.startswith("mlx:"):
            clean = clean.split(":", 1)[1].strip()
        self._repo = clean
        self._state_dir = state_dir

    @property
    def name(self) -> str:
        return f"mlx:{self._repo}"

    @property
    def model_id(self) -> str:
        return f"mlx:{self._repo}"

    def profile(self, model_id: str) -> ModelProfile:
        return ModelProfile(model_id=model_id, provider="local_mlx", context_window=32_768)

    def _ensure_loaded(self) -> tuple[Any, Any]:
        source = resolve_mlx_source(self._repo, self._state_dir)
        key = f"mlx:{source}"
        if _RESIDENT_SLOT.get("key") == key and _RESIDENT_SLOT.get("payload") is not None:
            return _RESIDENT_SLOT["payload"]
        _unload_locked()
        import mlx_lm  # type: ignore[import-not-found]

        model, tokenizer = mlx_lm.load(source)
        sz_gb = 0.0
        p = Path(source)
        if p.is_dir():
            sz_gb = _dir_size_bytes(p) / (1024 ** 3)
        _RESIDENT_SLOT.update({
            "key": key,
            "runtime": "mlx",
            "model_id": self.model_id,
            "size_gb": sz_gb,
            "payload": (model, tokenizer),
        })
        return model, tokenizer

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 2048,
        **_: Any,
    ) -> dict[str, Any]:
        import mlx_lm  # type: ignore[import-not-found]
        from mlx_lm.sample_utils import make_sampler  # type: ignore[import-not-found]

        norm_msgs = _normalize_messages_for_openai(messages)
        with _RESIDENT_LOCK:
            model, tokenizer = self._ensure_loaded()
            if hasattr(tokenizer, "apply_chat_template"):
                prompt = tokenizer.apply_chat_template(
                    norm_msgs,
                    tokenize=False,
                    add_generation_prompt=True,
                )
            else:
                prompt = "\n".join(f"{m['role']}: {m['content']}" for m in norm_msgs) + "\nassistant:"

            sampler = make_sampler(temp=max(0.0, float(temperature)))
            chunks: list[str] = []
            prompt_tokens = 0
            completion_tokens = 0
            for resp in mlx_lm.stream_generate(
                model,
                tokenizer,
                prompt=prompt,
                max_tokens=max(64, int(max_tokens)),
                sampler=sampler,
            ):
                piece = str(getattr(resp, "text", "") or "")
                if piece:
                    chunks.append(piece)
                    _emit_delta("text", piece)
                prompt_tokens = int(getattr(resp, "prompt_tokens", prompt_tokens) or prompt_tokens)
                completion_tokens = int(getattr(resp, "generation_tokens", completion_tokens) or completion_tokens)

        return {
            "content": "".join(chunks),
            "thinking": "",
            "tool_calls": [],
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
            },
            "model": self.model_id,
            "streamed": True,
        }


class LlamaCppChatModel:
    """Universal in-process ``llama-cpp-python`` GGUF chat provider implementing ModelPort."""

    def __init__(
        self,
        model: str,
        *,
        state_dir: Path | str | None = None,
        n_ctx: int = 8192,
        n_gpu_layers: int = -1,
    ) -> None:
        clean = (model or "").strip()
        if clean.startswith("gguf:"):
            clean = clean.split(":", 1)[1].strip()
        self._slug = clean
        self._state_dir = state_dir
        self._n_ctx = max(2048, int(n_ctx))
        self._n_gpu_layers = int(n_gpu_layers)

    @property
    def name(self) -> str:
        return f"gguf:{self._slug}"

    @property
    def model_id(self) -> str:
        return f"gguf:{self._slug}"

    def profile(self, model_id: str) -> ModelProfile:
        return ModelProfile(model_id=model_id, provider="local_gguf", context_window=self._n_ctx)

    def _ensure_loaded(self) -> Any:
        gguf_path = resolve_gguf_path(self._slug, self._state_dir)
        key = f"gguf:{gguf_path}"
        if _RESIDENT_SLOT.get("key") == key and _RESIDENT_SLOT.get("payload") is not None:
            return _RESIDENT_SLOT["payload"]
        _unload_locked()
        from llama_cpp import Llama  # type: ignore[import-not-found]

        llm = Llama(
            model_path=str(gguf_path),
            n_ctx=self._n_ctx,
            n_gpu_layers=self._n_gpu_layers,
            verbose=False,
        )
        sz_gb = gguf_path.stat().st_size / (1024 ** 3)
        _RESIDENT_SLOT.update({
            "key": key,
            "runtime": "gguf",
            "model_id": self.model_id,
            "size_gb": sz_gb,
            "payload": llm,
        })
        return llm

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int = 2048,
        **_: Any,
    ) -> dict[str, Any]:
        norm_msgs = _normalize_messages_for_openai(messages)
        oa_tools = _to_openai_tools(tools) if tools else None
        with _RESIDENT_LOCK:
            llm = self._ensure_loaded()
            kwargs: dict[str, Any] = {
                "messages": norm_msgs,
                "temperature": max(0.0, float(temperature)),
                "max_tokens": max(64, int(max_tokens)),
                "stream": True,
            }
            if oa_tools:
                kwargs["tools"] = oa_tools
            chunks: list[str] = []
            tool_acc: dict[int, dict[str, Any]] = {}
            usage: dict[str, Any] = {}
            for ev in llm.create_chat_completion(**kwargs):
                if isinstance(ev.get("usage"), Mapping):
                    usage = dict(ev["usage"])
                choices = ev.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                piece = str(delta.get("content") or "")
                if piece:
                    chunks.append(piece)
                    _emit_delta("text", piece)
                for tc in delta.get("tool_calls") or []:
                    idx = int(tc.get("index") or 0)
                    slot = tool_acc.setdefault(idx, {
                        "id": str(tc.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                        "name": "",
                        "args": [],
                    })
                    fn = tc.get("function") or {}
                    if fn.get("name"):
                        slot["name"] = str(fn["name"])
                    if fn.get("arguments"):
                        slot["args"].append(str(fn["arguments"]))

        tool_calls: list[dict[str, Any]] = []
        for idx in sorted(tool_acc):
            slot = tool_acc[idx]
            raw_args = "".join(slot["args"]) or "{}"
            try:
                parsed_args = json.loads(raw_args)
            except json.JSONDecodeError:
                parsed_args = {"_raw": raw_args}
            tool_calls.append({"id": slot["id"], "name": slot["name"], "arguments": parsed_args})

        return {
            "content": "".join(chunks),
            "thinking": "",
            "tool_calls": tool_calls,
            "usage": {
                "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                "completion_tokens": int(usage.get("completion_tokens") or 0),
            },
            "model": self.model_id,
            "streamed": True,
        }


def install_local_model(
    model_id: str,
    state_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Download a native MLX or GGUF model directly into ``<state_dir>/models/`` (zero Ollama)."""
    from huggingface_hub import hf_hub_download, snapshot_download  # type: ignore[import-not-found]

    raw = (model_id or "").strip()
    catalog_entry = next((c for c in BUILTIN_ON_DEVICE_CATALOG if c["id"] == raw), None)
    root = _default_state_dir(state_dir) / "models"

    if raw.startswith("mlx:"):
        repo_id = raw.split(":", 1)[1].strip()
        if not repo_id:
            raise ValueError("MLX model id must be mlx:<org/repo>")
        safe = _SAFE_DIR_RE.sub("--", repo_id).strip("-")
        dest = root / "mlx" / safe
        dest.mkdir(parents=True, exist_ok=True)
        snapshot_download(repo_id=repo_id, local_dir=str(dest))
        (dest / ".jaeger_repo.json").write_text(
            json.dumps({"repo_id": repo_id}, indent=2) + "\n",
            encoding="utf-8",
        )
        return {
            "ok": True,
            "action": "mlx_download",
            "model": f"mlx:{repo_id}",
            "provider": "local_mlx",
            "path": str(dest),
            "size_gb": round(_dir_size_bytes(dest) / (1024 ** 3), 2),
        }

    if raw.startswith("gguf:"):
        if catalog_entry is None:
            raise ValueError(
                f"Unknown GGUF catalog id {raw!r}. Pass a catalog GGUF id or place a .gguf file in ~/.jaeger/models/."
            )
        repo_id = str(catalog_entry["hf_repo"])
        filename = str(catalog_entry["hf_filename"])
        slug = raw.split(":", 1)[1].strip()
        dest_dir = root / _SAFE_DIR_RE.sub("-", slug.lower()).strip("-")
        dest_dir.mkdir(parents=True, exist_ok=True)
        out_path = Path(hf_hub_download(repo_id=repo_id, filename=filename, local_dir=str(dest_dir)))
        return {
            "ok": True,
            "action": "gguf_download",
            "model": f"gguf:{out_path.stem}",
            "provider": "local_gguf",
            "path": str(out_path),
            "size_gb": round(out_path.stat().st_size / (1024 ** 3), 2),
        }

    raise ValueError(f"Unsupported on-device model id {model_id!r}; expected mlx:... or gguf:...")
