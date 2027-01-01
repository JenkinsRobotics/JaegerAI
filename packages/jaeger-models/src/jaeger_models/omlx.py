"""oMLX local Apple Silicon provider and verifiable cross-engine residency probes/unloaders.

Supports:
  - `omlx:<model_id>` via oMLX's OpenAI-compatible `/v1/chat/completions` endpoint (default `http://127.0.0.1:8000`)
  - Real residency inspection (`GET /admin/api/models` for oMLX, `GET /api/ps` for Ollama)
  - Real fail-closed eviction (`POST /admin/api/models/{id}/unload` for oMLX, `keep_alive=0` for Ollama)
    followed by re-probe verification so two heavy local models cannot silently remain resident together.
"""

from __future__ import annotations

import http.client
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping, Sequence
from typing import Any

from jaeger_contracts import ModelProfile

from .local_budget import safe_local_context_window
from .providers import OpenAICompatModel, is_cloud_model_id

__all__ = [
    "OMLX_DEFAULT_BASE_URL",
    "OmlxLocalModel",
    "ResidencyProbeError",
    "bare_local_model_id",
    "estimate_local_model_gb",
    "infer_local_model_backend",
    "is_local_heavy_model",
    "list_omlx_models",
    "list_resident_ollama_models",
    "list_resident_omlx_models",
    "resolve_ollama_base_url",
    "resolve_omlx_base_url",
    "unload_omlx_model",
    "unload_resident_ollama_models_verified",
    "unload_resident_omlx_models",
]

logger = logging.getLogger(__name__)

OMLX_DEFAULT_BASE_URL = "http://127.0.0.1:8000"

_CLOUD_PREFIXES = (
    "ollama_cloud:",
    "anthropic:",
    "openai:",
    "openrouter:",
    "gemini:",
    "google:",
    "google-ai-ultra:",
    "xai:",
    "xai-oauth:",
    "deepseek:",
    "codex:",
    "chatgpt:",
    "grok:",
    "claude:",
    "gemini-cli:",
    "agy:",
    "agy-gemini:",
    "agy-claude:",
    "agy-acp:",
    "nous:",
)
_CLOUD_BARE_PREFIXES = ("gemini-", "claude-", "gpt-", "grok-", "o1", "o3", "o4")
_PARAM_SIZE_RE = re.compile(r"(?:^|[-_:/])e?(\d+(?:\.\d+)?)b(?:$|[-_:/])", re.IGNORECASE)


class ResidencyProbeError(RuntimeError):
    """Raised when a running local inference server cannot prove residency or refuses eviction."""

    def __init__(self, backend: str, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.backend = backend
        self.status_code = status_code


def bare_local_model_id(model_id: str) -> str:
    """Strip Jaeger provider prefix (`omlx:`, `ollama:`, `mlx:`, `gguf:`) from a local model id."""
    raw = str(model_id or "").strip()
    low = raw.lower()
    for prefix in ("omlx:", "ollama:", "mlx:", "gguf:"):
        if low.startswith(prefix):
            return raw[len(prefix) :].strip()
    return raw


def infer_local_model_backend(model_id: str) -> str | None:
    """Return the local residency backend (`'omlx'`, `'local_engine'`, `'ollama'`) or `None` for cloud models."""
    raw = str(model_id or "").strip()
    low = raw.lower()
    if not low:
        return None
    if low.startswith("omlx:"):
        return "omlx"
    if low.startswith(("mlx:", "gguf:", "local/")):
        return "local_engine"
    if low.endswith((":cloud", "-cloud")) or ":cloud" in low or "-cloud" in low:
        return None
    if low.startswith("ollama:"):
        return "ollama"
    if ":" in low:
        from .optional_providers import OPTIONAL_PROVIDER_BY_ID

        opt_spec = OPTIONAL_PROVIDER_BY_ID.get(low.split(":", 1)[0])
        if opt_spec is not None:
            return opt_spec.id if opt_spec.kind == "local" else None
    if is_cloud_model_id(raw) or low.startswith(_CLOUD_PREFIXES) or low.startswith(_CLOUD_BARE_PREFIXES):
        return None
    if "/" in low:
        # Unprefixed org/model (e.g. `anthropic/claude-3.7-sonnet`) targets OpenRouter cloud.
        return None
    return "ollama"


def is_local_heavy_model(model_id: str) -> bool:
    """True when `model_id` runs heavy local weights on-device and requires ResourceGovernor residency."""
    return infer_local_model_backend(model_id) is not None


def estimate_local_model_gb(model_id: str, *, model: Any = None) -> float:
    """Conservative resident RAM estimate (GiB) for Apple Silicon 32 GB cap enforcement."""
    low = str(model_id or "").strip().lower()
    # Gateway guards (governor, pre-flight) wrap the serving instance; look through
    # those wrappers so a confirmed SSD-offload oMLX model keeps its discounted estimate.
    for _ in range(8):
        if model is None or isinstance(model, OmlxLocalModel):
            break
        inner = getattr(model, "_inner", None)
        if inner is None or inner is model:
            break
        model = inner
    if "qwen4-35b" in low:
        # The oQ3e checkpoint alone uses 28.7 GiB with its n-gram table
        # resident. Only discount it when this serving instance confirms
        # the specific model has SSD offload enabled or forced.
        if (isinstance(model, OmlxLocalModel) and model.model_id.lower() == low
                and bare_local_model_id(low).rsplit("/", 1)[-1] == "qwen4-35b-a3b-oq3e-mtp"
                and model.ssd_offload_confirmed()):
            return 19.0
        return 31.0
    if "oq3" in low and "35b" in low:
        return 17.5
    m = _PARAM_SIZE_RE.search(low)
    if m:
        params_b = float(m.group(1))
        if params_b >= 65.0:
            return 38.0
        if params_b >= 30.0:
            return 18.0 if any(q in low for q in ("q3", "oq3", "3bit", "4bit", "q4")) else 22.0
        if params_b >= 14.0:
            return 14.0
        if params_b >= 7.0:
            return 8.5
        if params_b >= 3.0:
            return 4.0
        return 2.5
    return 10.0


def _normalize_server_root(raw_url: str, *, default_url: str) -> str:
    url = str(raw_url or "").strip() or default_url
    if url.startswith(":"):
        url = "http://127.0.0.1" + url
    elif "://" not in url:
        url = "http://" + url
    url = url.rstrip("/")
    for suffix in ("/v1/chat/completions", "/v1/models", "/admin/api/models", "/admin/api", "/v1"):
        if url.endswith(suffix):
            url = url[: -len(suffix)].rstrip("/")
            break
    return url


def resolve_omlx_base_url(base_url: str | None = None) -> str:
    raw = base_url or os.environ.get("OMLX_BASE_URL") or os.environ.get("OMLX_HOST") or OMLX_DEFAULT_BASE_URL
    return _normalize_server_root(raw, default_url=OMLX_DEFAULT_BASE_URL)


def resolve_ollama_base_url(base_url: str | None = None) -> str:
    raw = base_url or os.environ.get("OLLAMA_HOST") or os.environ.get("JAEGER_OLLAMA_URL") or "http://127.0.0.1:11434"
    return _normalize_server_root(raw, default_url="http://127.0.0.1:11434")


_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _is_loopback_url(url: str) -> bool:
    host = (urllib.parse.urlsplit(url).hostname or "").strip().lower()
    return host in ("127.0.0.1", "localhost", "::1")


def _urlopen(req: urllib.request.Request, *, timeout: float) -> Any:
    if _is_loopback_url(req.full_url):
        return _NO_PROXY_OPENER.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)


def _omlx_headers(api_key: str | None = None) -> dict[str, str]:
    key = (api_key if api_key is not None else os.environ.get("OMLX_API_KEY", "")).strip()
    return {"Authorization": f"Bearer {key}"} if key else {}


def _is_server_not_running_error(exc: BaseException) -> bool:
    if isinstance(exc, (ConnectionRefusedError, FileNotFoundError)):
        return True
    if isinstance(exc, urllib.error.URLError):
        reason = exc.reason
        if isinstance(reason, (ConnectionRefusedError, FileNotFoundError)):
            return True
        if isinstance(reason, OSError) and getattr(reason, "errno", None) in (61, 111, 2):
            return True
    return False


def _same_resident_id(resident_id: str, keep_model_id: str) -> bool:
    if not keep_model_id:
        return False
    res_bare = bare_local_model_id(resident_id).lower()
    keep_bare = bare_local_model_id(keep_model_id).lower()
    if not res_bare or not keep_bare:
        return False
    if res_bare == keep_bare:
        return True
    # Match stem when oMLX exposes folder stem (e.g. `Qwen4-35B-A3B-oQ3e-mtp`) vs `mlx-community/Qwen4-35B-A3B-oQ3e-mtp`.
    return res_bare.rsplit("/", 1)[-1] == keep_bare.rsplit("/", 1)[-1]


def list_resident_omlx_models(
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout_s: float = 2.5,
    strict: bool = False,
) -> list[dict[str, Any]]:
    """Query oMLX `GET /admin/api/models` for currently loaded models.

    Returns `[]` if oMLX is not running on the configured port.
    In strict mode, only an HTTP 200 response can return an empty list successfully.
    Raises `ResidencyProbeError` if oMLX IS running but refuses/fails the admin status probe.
    """
    root = resolve_omlx_base_url(base_url)
    req = urllib.request.Request(f"{root}/admin/api/models", headers=_omlx_headers(api_key), method="GET")
    try:
        with _urlopen(req, timeout=timeout_s) as resp:
            if strict:
                status = resp.getcode()
                if status != 200:
                    raise ResidencyProbeError(
                        "omlx",
                        f"oMLX admin residency probe returned HTTP {status}",
                        status_code=status,
                    )
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw) if raw.strip() else {}
            if strict and not isinstance(data, (Mapping, list)):
                raise ValueError("expected a JSON object or list")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:240]
        hint = " Set OMLX_API_KEY to the main admin key." if exc.code in (401, 403) else ""
        raise ResidencyProbeError(
            "omlx",
            f"oMLX admin residency probe failed (HTTP {exc.code}): {body}{hint}",
            status_code=exc.code,
        ) from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        if not strict and _is_server_not_running_error(exc):
            return []
        raise ResidencyProbeError("omlx", f"oMLX residency probe failed: {exc}") from exc
    except http.client.HTTPException as exc:
        if not strict:
            raise
        raise ResidencyProbeError("omlx", f"oMLX residency probe failed: {exc}") from exc
    except ValueError as exc:
        raise ResidencyProbeError("omlx", f"oMLX returned invalid JSON on /admin/api/models: {exc}") from exc

    rows: list[dict[str, Any]] = []
    entries = data.get("models") if isinstance(data, Mapping) else (data if isinstance(data, list) else [])
    for item in entries or ():
        if not isinstance(item, Mapping):
            continue
        status = str(item.get("status") or "").strip().lower()
        is_loaded = status == "loaded" or item.get("loaded") is True
        if not is_loaded:
            continue
        mid = str(item.get("id") or item.get("name") or "").strip()
        if not mid:
            continue
        mem_gb = item.get("loaded_memory_gb")
        if mem_gb is None:
            mem_gb = item.get("estimated_memory_gb")
        rows.append(
            {
                "id": f"omlx:{mid}" if not mid.lower().startswith("omlx:") else mid,
                "bare_id": bare_local_model_id(mid),
                "backend": "omlx",
                "provider": "omlx_local",
                "loaded_memory_gb": float(mem_gb) if isinstance(mem_gb, (int, float)) else None,
                "pinned": bool(item.get("pinned", False)),
            }
        )
    return rows


def list_omlx_models(
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout_s: float = 2.5,
) -> list[dict[str, Any]]:
    """Best-effort catalog discovery of installed oMLX models for UI model pickers."""
    root = resolve_omlx_base_url(base_url)
    headers = _omlx_headers(api_key)
    for path in ("/admin/api/models", "/v1/models"):
        req = urllib.request.Request(f"{root}{path}", headers=headers, method="GET")
        try:
            with _urlopen(req, timeout=timeout_s) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                data = json.loads(raw) if raw.strip() else {}
            entries = data.get("models") if isinstance(data, Mapping) and "models" in data else (
                data.get("data") if isinstance(data, Mapping) else []
            )
            out: list[dict[str, Any]] = []
            for item in entries or ():
                if not isinstance(item, Mapping):
                    continue
                mid = str(item.get("id") or item.get("name") or "").strip()
                if not mid:
                    continue
                out.append(
                    {
                        "id": f"omlx:{mid}" if not mid.lower().startswith("omlx:") else mid,
                        "label": mid.rsplit("/", 1)[-1],
                        "provider": "omlx_local",
                        "runtime": "omlx",
                        "size": item.get("size_bytes"),
                        "status": str(item.get("status") or "available"),
                        "is_cloud": False,
                    }
                )
            return out
        except (urllib.error.HTTPError, urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
            logger.debug("oMLX catalog probe %s failed: %s", path, exc)
    return []


def unload_omlx_model(
    model_id: str,
    *,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout_s: float = 10.0,
) -> bool:
    """Explicitly unload one model from oMLX via `POST /admin/api/models/{model_id}/unload`."""
    bare = bare_local_model_id(model_id)
    if not bare:
        return True
    root = resolve_omlx_base_url(base_url)
    headers = {"Content-Type": "application/json", **_omlx_headers(api_key)}
    encoded_variants = [urllib.parse.quote(bare, safe="")]
    if "/" in bare:
        encoded_variants.append(urllib.parse.quote(bare, safe="/"))

    last_http_err: urllib.error.HTTPError | None = None
    for idx, encoded in enumerate(encoded_variants):
        url = f"{root}/admin/api/models/{encoded}/unload"
        req = urllib.request.Request(url, data=b"{}", headers=headers, method="POST")
        try:
            with _urlopen(req, timeout=timeout_s):
                return True
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")[:240]
            if exc.code == 400 and "not loaded" in body.lower():
                return True
            if exc.code == 404 and idx + 1 < len(encoded_variants):
                last_http_err = exc
                continue
            hint = " Set OMLX_API_KEY to the main admin key." if exc.code in (401, 403) else ""
            raise ResidencyProbeError(
                "omlx",
                f"oMLX refused to unload '{bare}' (HTTP {exc.code}): {body}{hint}",
                status_code=exc.code,
            ) from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            if _is_server_not_running_error(exc):
                return True
            raise ResidencyProbeError("omlx", f"oMLX unload request failed for '{bare}': {exc}") from exc
    if last_http_err is not None:
        raise ResidencyProbeError("omlx", f"oMLX unload route returned 404 for '{bare}'.", status_code=404)
    return True


def _can_coreside_pinned_omlx(item: Mapping[str, Any], *, keep_model_id: str) -> bool:
    """Small pinned oMLX models (<= 8 GiB, e.g. 2B/4B pair) may stay co-resident for oMLX requests."""
    if not str(keep_model_id or "").strip():
        return False
    if not item.get("pinned"):
        return False
    bare = str(item.get("bare_id") or bare_local_model_id(str(item.get("id") or "")))
    mem_gb = item.get("loaded_memory_gb")
    try:
        est_gb = float(mem_gb) if mem_gb is not None else estimate_local_model_gb(bare)
    except (TypeError, ValueError):
        est_gb = estimate_local_model_gb(bare)
    return est_gb <= 8.0


def unload_resident_omlx_models(
    *,
    keep_model_id: str = "",
    base_url: str | None = None,
    api_key: str | None = None,
    verify_timeout_s: float = 5.0,
) -> list[str]:
    """Evict all conflicting loaded oMLX models and re-probe to verify zero remain resident."""
    resident = list_resident_omlx_models(base_url=base_url, api_key=api_key)
    targets = [
        r
        for r in resident
        if not _same_resident_id(str(r.get("bare_id") or r.get("id") or ""), keep_model_id)
        and not _can_coreside_pinned_omlx(r, keep_model_id=keep_model_id)
    ]
    if not targets:
        return []
    unloaded: list[str] = []
    for item in targets:
        bare = str(item.get("bare_id") or bare_local_model_id(str(item.get("id") or "")))
        if item.get("pinned"):
            raise ResidencyProbeError("omlx", f"oMLX model '{bare}' is pinned and cannot be evicted automatically.")
        unload_omlx_model(bare, base_url=base_url, api_key=api_key)
        unloaded.append(str(item.get("id") or f"omlx:{bare}"))

    deadline = time.monotonic() + max(0.2, float(verify_timeout_s))
    while True:
        remaining = [
            r
            for r in list_resident_omlx_models(base_url=base_url, api_key=api_key)
            if not _same_resident_id(str(r.get("bare_id") or r.get("id") or ""), keep_model_id)
            and not _can_coreside_pinned_omlx(r, keep_model_id=keep_model_id)
        ]
        if not remaining:
            return unloaded
        if time.monotonic() >= deadline:
            names = ", ".join(str(r.get("bare_id") or r.get("id")) for r in remaining)
            raise ResidencyProbeError("omlx", f"oMLX still reports resident model(s) after unload: {names}")
        time.sleep(0.05)


def list_resident_ollama_models(
    *,
    base_url: str | None = None,
    timeout_s: float = 2.5,
) -> list[dict[str, Any]]:
    """Query Ollama `/api/ps` for locally resident heavy models (excluding zero-RAM cloud stubs)."""
    root = resolve_ollama_base_url(base_url)
    req = urllib.request.Request(f"{root}/api/ps", method="GET")
    try:
        with _urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:240]
        raise ResidencyProbeError("ollama", f"Ollama /api/ps failed (HTTP {exc.code}): {body}", status_code=exc.code) from exc
    except (urllib.error.URLError, OSError, TimeoutError) as exc:
        if _is_server_not_running_error(exc):
            return []
        raise ResidencyProbeError("ollama", f"Ollama /api/ps probe failed: {exc}") from exc
    except ValueError as exc:
        raise ResidencyProbeError("ollama", f"Ollama /api/ps returned invalid JSON: {exc}") from exc

    rows: list[dict[str, Any]] = []
    for entry in (data.get("models") or []) if isinstance(data, Mapping) else []:
        if not isinstance(entry, Mapping):
            continue
        name = str(entry.get("name") or entry.get("model") or "").strip()
        if not name:
            continue
        size_b = int(entry.get("size") or 0)
        vram_b = int(entry.get("size_vram") or 0)
        if is_cloud_model_id(name, size_bytes=size_b if size_b > 0 else None):
            continue
        rows.append(
            {
                "id": name,
                "bare_id": bare_local_model_id(name),
                "backend": "ollama",
                "provider": "ollama_local",
                "loaded_memory_gb": round((vram_b or size_b) / (1024**3), 2) if (vram_b or size_b) else None,
            }
        )
    return rows


def _ollama_unload_request(root: str, endpoint: str, payload: dict[str, Any], name: str) -> None:
    req = urllib.request.Request(
        f"{root}{endpoint}",
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with _urlopen(req, timeout=5.0):
        pass


def unload_resident_ollama_models_verified(
    *,
    keep_model_id: str = "",
    base_url: str | None = None,
    verify_timeout_s: float = 8.0,
) -> list[str]:
    """Unload all conflicting local Ollama models (`keep_alive=0`) and verify `/api/ps` clears them."""
    root = resolve_ollama_base_url(base_url)
    resident = list_resident_ollama_models(base_url=root)
    targets = [r for r in resident if not _same_resident_id(str(r.get("bare_id") or r.get("id") or ""), keep_model_id)]
    if not targets:
        return []
    unloaded: list[str] = []
    for item in targets:
        name = str(item.get("bare_id") or item.get("id") or "").strip()
        if not name:
            continue
        try:
            # Ollama's documented immediate-unload call is POST /api/generate with keep_alive=0.
            _ollama_unload_request(
                root,
                "/api/generate",
                {"model": name, "prompt": "", "keep_alive": 0, "stream": False},
                name,
            )
            unloaded.append(name)
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 404, 405):
                try:
                    _ollama_unload_request(
                        root,
                        "/api/chat",
                        {"model": name, "messages": [], "keep_alive": 0, "stream": False},
                        name,
                    )
                    unloaded.append(name)
                    continue
                except urllib.error.HTTPError as chat_exc:
                    body = chat_exc.read().decode("utf-8", errors="replace")[:240]
                    raise ResidencyProbeError(
                        "ollama",
                        f"Ollama unload failed for '{name}' (HTTP {chat_exc.code}): {body}",
                        status_code=chat_exc.code,
                    ) from chat_exc
            body = exc.read().decode("utf-8", errors="replace")[:240]
            raise ResidencyProbeError(
                "ollama",
                f"Ollama unload failed for '{name}' (HTTP {exc.code}): {body}",
                status_code=exc.code,
            ) from exc
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            if _is_server_not_running_error(exc):
                return unloaded
            raise ResidencyProbeError("ollama", f"Ollama unload failed for '{name}': {exc}") from exc

    deadline = time.monotonic() + max(0.2, float(verify_timeout_s))
    retried_chat = False
    midpoint = time.monotonic() + max(0.1, float(verify_timeout_s) * 0.4)
    while True:
        remaining = [
            r
            for r in list_resident_ollama_models(base_url=root)
            if not _same_resident_id(str(r.get("bare_id") or r.get("id") or ""), keep_model_id)
        ]
        if not remaining:
            return unloaded
        if not retried_chat and time.monotonic() >= midpoint:
            retried_chat = True
            for r in remaining:
                rname = str(r.get("bare_id") or r.get("id") or "").strip()
                if not rname:
                    continue
                try:
                    _ollama_unload_request(
                        root,
                        "/api/chat",
                        {"model": rname, "messages": [], "keep_alive": 0, "stream": False},
                        rname,
                    )
                except (urllib.error.URLError, urllib.error.HTTPError, OSError, TimeoutError) as exc:
                    logging.getLogger(__name__).debug(
                        "Ollama /api/chat unload fallback failed for %s: %s", rname, exc
                    )
        if time.monotonic() >= deadline:
            names = ", ".join(str(r.get("bare_id") or r.get("id")) for r in remaining)
            raise ResidencyProbeError("ollama", f"Ollama still reports resident model(s) after keep_alive=0: {names}")
        time.sleep(0.05)


class OmlxLocalModel(OpenAICompatModel):
    """Local Apple Silicon oMLX provider (`/v1/chat/completions`) with explicit `omlx:` identity."""

    def __init__(
        self,
        model: str,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout_s: float = 180.0,
        context_window: int = 32768,
    ) -> None:
        bare = bare_local_model_id(model)
        root = resolve_omlx_base_url(base_url)
        key = (api_key if api_key is not None else os.environ.get("OMLX_API_KEY", "")).strip()
        super().__init__(
            bare,
            base_url=f"{root}/v1",
            api_key=key,
            timeout_s=timeout_s,
        )
        self._server_root = root
        self._context_window = safe_local_context_window(context_window)

    def ssd_offload_confirmed(self) -> bool:
        """Use the authenticated admin catalog, never infer settings from the filename."""
        request = urllib.request.Request(
            f"{self._server_root}/admin/api/models", headers=_omlx_headers(self._api_key)
        )
        try:
            with _urlopen(request, timeout=2.5) as response:
                data = json.load(response)
        except (OSError, ValueError) as exc:
            logger.warning("oMLX SSD offload probe failed (%s). Using the full memory estimate.", type(exc).__name__)
            return False
        rows = data.get("models") if isinstance(data, Mapping) else None
        if not isinstance(rows, list):
            return False
        matches = [row for row in rows if isinstance(row, Mapping) and row.get("id") == self._model]
        if len(matches) != 1 or matches[0].get("qwen4_ple_ssd_offload_supported") is not True:
            return False
        row = matches[0]
        settings = row.get("settings")
        return row.get("qwen4_ple_ssd_offload_forced") is True or (
            isinstance(settings, Mapping) and settings.get("qwen4_ple_ssd_offload") is True
        )

    @property
    def server_root(self) -> str:
        return self._server_root

    @property
    def name(self) -> str:
        return f"omlx:{self._model}"

    @property
    def model_id(self) -> str:
        return f"omlx:{self._model}"

    def profile(self, model_id: str | None = None) -> ModelProfile:
        return ModelProfile(
            model_id=model_id or self.model_id,
            provider="omlx_local",
            context_window=self._context_window,
            local_only=True,
        )

    def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.2,
        max_tokens: int | None = None,
        cancel_event: threading.Event | None = None,
        **_kwargs: Any,
    ) -> Mapping[str, Any]:
        from .chat_stream import RejectedToolGeneration
        from .local_concurrency import shared_local_ollama_gate
        from .omlx_trace import trace_completion

        for attempt in range(2):
            try:
                with shared_local_ollama_gate().slot(), trace_completion(self.model_id):
                    res = dict(super().complete(
                        messages, tools=tools, temperature=temperature, max_tokens=max_tokens, cancel_event=cancel_event,
                    ))
                break
            except RejectedToolGeneration:
                if attempt or not tools or (cancel_event is not None and cancel_event.is_set()):
                    raise
                logger.info("oMLX rejected tool generation before delivery. Requesting one fresh response.")
                messages = [*messages, {"role": "system", "content": (
                    "The last generation was rejected before any new tool ran. Continue from the last recorded result. "
                    "Request one tool with complete, valid JSON arguments. Escape backslashes, quotes and newlines. "
                    "Do not repeat successful actions."
                )}]
        res["model"] = self.model_id
        return res
