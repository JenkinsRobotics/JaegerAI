"""Local MLX/oMLX multimodal (image & video) input pipeline for JaegerAI.

Rules:
- Local models via oMLX (OpenAI-compatible /v1/chat/completions) or in-process mlx_vlm only.
- Never calls Ollama.
- Never hardcodes a model family; resolves the default local multimodal model dynamically
  from explicit parameter, environment, Jaeger config, or oMLX /v1/models discovery.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import io
import json
import logging
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)

DEFAULT_OMLX_BASE_URL = "http://127.0.0.1:8000"
_VISION_HINTS = ("vl", "vision", "omni", "pixtral", "llava", "molmo", "multimodal", "e4b")


@dataclass(frozen=True, slots=True)
class PreparedImage:
    width: int
    height: int
    byte_size: int
    digest: str
    data_url: str
    timestamp_s: float | None = None

    def to_content_part(self) -> dict[str, Any]:
        return {"type": "image_url", "image_url": {"url": self.data_url}}


@dataclass(frozen=True, slots=True)
class SampledVideo:
    path: str
    duration_s: float
    fps: float
    total_frames: int
    frames: tuple[PreparedImage, ...]


@dataclass(frozen=True, slots=True)
class MultimodalProbeResult:
    available: bool
    backend: str
    base_url: str
    model: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class MultimodalResult:
    ok: bool
    backend: str
    model: str
    text: str
    latency_ms: float
    image_count: int
    error: str = ""


def resolve_omlx_url(base_url: str | None = None) -> str:
    raw = (
        base_url
        or os.environ.get("JAEGER_OMLX_BASE_URL")
        or os.environ.get("OMLX_BASE_URL")
        or DEFAULT_OMLX_BASE_URL
    ).strip()
    return raw.rstrip("/")


def _omlx_headers(api_key: str | None = None) -> dict[str, str]:
    key = (api_key if api_key is not None else os.environ.get("OMLX_API_KEY", "")).strip()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return headers


def _read_configured_multimodal_model(state_dir: str | Path | None = None) -> str:
    base = (
        Path(state_dir).expanduser()
        if state_dir is not None
        else Path(os.environ.get("JAEGER_STATE_DIR") or (Path.home() / ".jaeger")).expanduser()
    )
    for fname in ("settings.json", "models.json", "config.json"):
        p = base / fname
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.debug("Skipping unreadable config %s: %s", p, exc)
            continue
        if not isinstance(data, dict):
            continue
        for key in ("multimodal_model", "vision_model", "default_vision_model", "default_multimodal_model"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
        models_block = data.get("models")
        if isinstance(models_block, dict):
            for key in ("multimodal", "vision"):
                val = models_block.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    return ""


def discover_omlx_models(
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout_s: float = 3.0,
) -> tuple[list[str], str]:
    """Query oMLX /v1/models and return (model_ids, status_reason)."""
    root = resolve_omlx_url(base_url)
    req = Request(f"{root}/v1/models", headers=_omlx_headers(api_key), method="GET")
    try:
        with urlopen(req, timeout=timeout_s) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    except HTTPError as exc:
        if exc.code in (401, 403):
            return [], f"omlx_auth_required:HTTP_{exc.code}"
        return [], f"omlx_http_error:HTTP_{exc.code}"
    except (URLError, OSError, TimeoutError, json.JSONDecodeError) as exc:
        return [], f"omlx_unreachable:{exc}"

    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return [], "omlx_empty_model_list"
    ids = [str(m.get("id")).strip() for m in items if isinstance(m, dict) and m.get("id")]
    return ids, "ok" if ids else "omlx_no_models_loaded"


def resolve_multimodal_model(
    *,
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    state_dir: str | Path | None = None,
) -> tuple[str, str]:
    """Resolve the default local multimodal model without hardcoding any model family."""
    if model and model.strip():
        return model.strip(), "explicit"
    for env_key in ("JAEGER_MULTIMODAL_MODEL", "JAEGER_VISION_MODEL"):
        val = (os.environ.get(env_key) or "").strip()
        if val:
            return val, f"env:{env_key}"
    cfg = _read_configured_multimodal_model(state_dir)
    if cfg:
        return cfg, "config"
    models, reason = discover_omlx_models(base_url=base_url, api_key=api_key)
    if not models:
        return "", reason
    for mid in models:
        low = mid.lower()
        if any(h in low for h in _VISION_HINTS):
            return mid, "omlx_discovered_vision"
    return models[0], "omlx_discovered_default"


def prepare_image_input(
    image: str | Path | bytes | Any,
    *,
    max_dim: int = 1024,
    jpeg_quality: int = 85,
    timestamp_s: float | None = None,
) -> PreparedImage:
    """Load, bound-resize, and base64-JPEG-encode an image (path, bytes, or PIL.Image)."""
    from PIL import Image

    if isinstance(image, (str, Path)):
        img = Image.open(Path(image).expanduser())
    elif isinstance(image, (bytes, bytearray)):
        img = Image.open(io.BytesIO(image))
    elif hasattr(image, "convert") and hasattr(image, "size"):
        img = image
    else:
        raise TypeError(f"Unsupported image input type: {type(image).__name__}")

    rgb = img.convert("RGB")
    w, h = rgb.size
    limit = max(64, int(max_dim))
    if max(w, h) > limit:
        scale = limit / float(max(w, h))
        rgb = rgb.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
        w, h = rgb.size

    buf = io.BytesIO()
    rgb.save(buf, format="JPEG", quality=max(30, min(95, int(jpeg_quality))))
    raw = buf.getvalue()
    digest = hashlib.sha256(raw).hexdigest()[:16]
    b64 = base64.b64encode(raw).decode("ascii")
    return PreparedImage(
        width=w,
        height=h,
        byte_size=len(raw),
        digest=digest,
        data_url=f"data:image/jpeg;base64,{b64}",
        timestamp_s=timestamp_s,
    )


def sample_video_frames(
    video_path: str | Path,
    *,
    max_frames: int = 6,
    max_dim: int = 768,
    min_scene_delta: float = 0.0,
) -> SampledVideo:
    """Sample up to max_frames keyframes uniformly from a local video file using OpenCV."""
    import cv2
    import numpy as np
    from PIL import Image

    path = Path(video_path).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f"Video file not found: {path}")

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise RuntimeError(f"Failed to open video file: {path}")

    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration_s = (total / fps) if (fps > 0 and total > 0) else 0.0

        count = max(1, int(max_frames))
        if total > 0:
            indices = sorted({round(i * (total - 1) / max(1, count - 1)) for i in range(min(count, total))})
        else:
            indices = list(range(count))

        sampled: list[PreparedImage] = []
        prev_gray: Any = None
        for idx in indices:
            cap.set(cv2.CAP_PROP_POS_FRAMES, idx)
            ok, frame_bgr = cap.read()
            if not ok or frame_bgr is None:
                continue
            if min_scene_delta > 0.0:
                gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
                if prev_gray is not None:
                    delta = float(np.mean(np.abs(gray.astype(np.float32) - prev_gray.astype(np.float32)))) / 255.0
                    if delta < min_scene_delta:
                        continue
                prev_gray = gray
            frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
            pil_img = Image.fromarray(frame_rgb)
            ts = round(idx / fps, 3) if fps > 0 else None
            sampled.append(prepare_image_input(pil_img, max_dim=max_dim, timestamp_s=ts))

        return SampledVideo(
            path=str(path),
            duration_s=round(duration_s, 3),
            fps=round(fps, 3),
            total_frames=total,
            frames=tuple(sampled),
        )
    finally:
        cap.release()


class LocalMultimodalClient:
    """Local MLX/oMLX image and video reasoning client (never Ollama, never hardcoded model)."""

    def __init__(
        self,
        *,
        model: str | None = None,
        base_url: str | None = None,
        api_key: str | None = None,
        state_dir: str | Path | None = None,
        timeout_s: float = 45.0,
    ) -> None:
        self._explicit_model = model
        self._base_url = resolve_omlx_url(base_url)
        self._api_key = api_key
        self._state_dir = state_dir
        self._timeout_s = max(5.0, float(timeout_s))

    def probe(self) -> MultimodalProbeResult:
        resolved, reason = resolve_multimodal_model(
            model=self._explicit_model,
            base_url=self._base_url,
            api_key=self._api_key,
            state_dir=self._state_dir,
        )
        models, omlx_reason = discover_omlx_models(
            base_url=self._base_url,
            api_key=self._api_key,
        )
        if models and resolved:
            return MultimodalProbeResult(
                available=True,
                backend="omlx",
                base_url=self._base_url,
                model=resolved,
                reason=f"omlx_ready:{reason}",
            )
        if importlib.util.find_spec("mlx_vlm") is not None and resolved:
            return MultimodalProbeResult(
                available=True,
                backend="mlx_vlm",
                base_url=self._base_url,
                model=resolved,
                reason="mlx_vlm_installed",
            )
        detail = omlx_reason if not models else (reason or "no_multimodal_model_configured")
        return MultimodalProbeResult(
            available=False,
            backend="omlx",
            base_url=self._base_url,
            model=resolved,
            reason=detail,
        )

    def _post_omlx_chat(
        self,
        *,
        model: str,
        content_parts: list[dict[str, Any]],
        max_tokens: int,
    ) -> str:
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": content_parts}],
            "max_tokens": max(16, int(max_tokens)),
            "temperature": 0.2,
        }
        body = json.dumps(payload).encode("utf-8")
        req = Request(
            f"{self._base_url}/v1/chat/completions",
            data=body,
            headers=_omlx_headers(self._api_key),
            method="POST",
        )
        with urlopen(req, timeout=self._timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("omlx_empty_choices")
        msg = choices[0].get("message") or {}
        return str(msg.get("content") or "").strip()

    def analyze_image(
        self,
        image: str | Path | bytes | Any,
        prompt: str = "Describe what is visible in this image concisely.",
        *,
        max_dim: int = 1024,
        max_tokens: int = 256,
    ) -> MultimodalResult:
        t0 = time.monotonic()
        prepared = prepare_image_input(image, max_dim=max_dim)
        model, _ = resolve_multimodal_model(
            model=self._explicit_model,
            base_url=self._base_url,
            api_key=self._api_key,
            state_dir=self._state_dir,
        )
        if not model:
            return MultimodalResult(
                ok=False,
                backend="omlx",
                model="",
                text="",
                latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                image_count=1,
                error="no_multimodal_model_resolved",
            )
        parts: list[dict[str, Any]] = [
            {"type": "text", "text": prompt},
            prepared.to_content_part(),
        ]
        try:
            text = self._post_omlx_chat(model=model, content_parts=parts, max_tokens=max_tokens)
            return MultimodalResult(
                ok=True,
                backend="omlx",
                model=model,
                text=text,
                latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                image_count=1,
            )
        except (HTTPError, URLError, OSError, TimeoutError, RuntimeError, json.JSONDecodeError) as exc:
            logger.warning("Local multimodal image analysis failed: %s", exc)
            return MultimodalResult(
                ok=False,
                backend="omlx",
                model=model,
                text="",
                latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                image_count=1,
                error=str(exc),
            )

    def analyze_video(
        self,
        video_path: str | Path,
        prompt: str = "Summarize the key events across these sampled video frames.",
        *,
        max_frames: int = 6,
        max_dim: int = 768,
        max_tokens: int = 320,
    ) -> MultimodalResult:
        t0 = time.monotonic()
        sampled = sample_video_frames(video_path, max_frames=max_frames, max_dim=max_dim)
        if not sampled.frames:
            return MultimodalResult(
                ok=False,
                backend="omlx",
                model="",
                text="",
                latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                image_count=0,
                error="no_video_frames_decoded",
            )
        model, _ = resolve_multimodal_model(
            model=self._explicit_model,
            base_url=self._base_url,
            api_key=self._api_key,
            state_dir=self._state_dir,
        )
        if not model:
            return MultimodalResult(
                ok=False,
                backend="omlx",
                model="",
                text="",
                latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                image_count=len(sampled.frames),
                error="no_multimodal_model_resolved",
            )
        ts_summary = ", ".join(
            f"t={f.timestamp_s:.2f}s" for f in sampled.frames if f.timestamp_s is not None
        )
        header = f"{prompt} (Sampled {len(sampled.frames)} frames from {sampled.duration_s:.2f}s video: {ts_summary})"
        parts: list[dict[str, Any]] = [{"type": "text", "text": header}]
        parts.extend(f.to_content_part() for f in sampled.frames)
        try:
            text = self._post_omlx_chat(model=model, content_parts=parts, max_tokens=max_tokens)
            return MultimodalResult(
                ok=True,
                backend="omlx",
                model=model,
                text=text,
                latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                image_count=len(sampled.frames),
            )
        except (HTTPError, URLError, OSError, TimeoutError, RuntimeError, json.JSONDecodeError) as exc:
            logger.warning("Local multimodal video analysis failed: %s", exc)
            return MultimodalResult(
                ok=False,
                backend="omlx",
                model=model,
                text="",
                latency_ms=round((time.monotonic() - t0) * 1000.0, 2),
                image_count=len(sampled.frames),
                error=str(exc),
            )


__all__ = [
    "DEFAULT_OMLX_BASE_URL",
    "LocalMultimodalClient",
    "MultimodalProbeResult",
    "MultimodalResult",
    "PreparedImage",
    "SampledVideo",
    "discover_omlx_models",
    "prepare_image_input",
    "resolve_multimodal_model",
    "resolve_omlx_url",
    "sample_video_frames",
]
