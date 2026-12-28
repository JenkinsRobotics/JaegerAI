"""Jevos GGUF model discovery, SHA256 verification, installation, and upstream release checks."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import logging
import os
import sys
import threading
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .decide import LlamaCppScorer

logger = logging.getLogger(__name__)

BUILTIN_JEV_DECIDER_ID = "builtin:jevos"
JEVOS_RELEASE_VERSION = "jevos-v5"
JEVOS_CHECKSUMS_URL = (
    f"https://github.com/feder-cr/jev/releases/download/{JEVOS_RELEASE_VERSION}/SHA256SUMS.txt"
)
JEVOS_VARIANTS: dict[str, dict[str, Any]] = {
    "q4_k_m": {
        "filename": "jevos-v5-q4_k_m.gguf",
        "url": f"https://github.com/feder-cr/jev/releases/download/{JEVOS_RELEASE_VERSION}/jevos-v5-q4_k_m.gguf",
        "approx_mb": 619,
        "recommended": True,
        "description": "4-bit K-quant (fastest, ~619 MB RAM, MIT open weights)",
    },
    "q8_0": {
        "filename": "jevos-v5-q8_0.gguf",
        "url": f"https://github.com/feder-cr/jev/releases/download/{JEVOS_RELEASE_VERSION}/jevos-v5-q8_0.gguf",
        "approx_mb": 936,
        "recommended": False,
        "description": "8-bit quant (highest precision, ~936 MB RAM, MIT open weights)",
    },
}

_PREFIX_CACHE_MIN_TOKENS = 32
_SCORER_CACHE_LOCK = threading.Lock()
_SCORER_CACHE: dict[str, "LlamaCppScorer"] = {}
_SCORER_CACHE_MAX = 2


def llamacpp_available() -> bool:
    """Return True when ``llama_cpp`` (llama-cpp-python) is importable."""
    return importlib.util.find_spec("llama_cpp") is not None


def _default_state_dir(state_dir: Path | str | None = None) -> Path:
    if state_dir is not None:
        return Path(state_dir).expanduser()
    env_dir = os.environ.get("JAEGER_STATE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    return Path.home() / ".jaeger"


def discover_jev_gguf(state_dir: Path | str | None = None) -> Path | None:
    """Locate a local JEV GGUF model on disk (zero network, zero Ollama).

    Search order:
    1. ``JAEGER_DECIDE_GGUF`` env var (if set and readable)
    2. ``<state_dir>/models/jevos/`` (preferring ``jevos-v5-q4_k_m.gguf``,
       then ``jevos-v5-q8_0.gguf``, then newest ``jevos-*.gguf``)
    """
    env_path = os.environ.get("JAEGER_DECIDE_GGUF", "").strip()
    if env_path:
        p = Path(env_path).expanduser()
        if p.is_file():
            return p

    models_dir = _default_state_dir(state_dir) / "models" / "jevos"
    if not models_dir.is_dir():
        return None
    preferred = (
        "jevos-v5-q4_k_m.gguf",
        "jevos-v5-q8_0.gguf",
        "jevos-v4-q4_k_m.gguf",
        "jevos-v4-q8_0.gguf",
    )
    for name in preferred:
        cand = models_dir / name
        if cand.is_file() and cand.stat().st_size > 1_000_000:
            return cand
    others = sorted(
        (p for p in models_dir.glob("*.gguf") if p.is_file() and p.stat().st_size > 1_000_000),
        key=lambda p: p.name,
        reverse=True,
    )
    return others[0] if others else None


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _parse_sha256sums(text: str, filename: str) -> str | None:
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == filename:
            return parts[0].lower()
    return None


def install_jevos_gguf(
    state_dir: Path | str | None = None,
    *,
    variant: str = "q4_k_m",
    timeout_s: float = 300.0,
) -> dict[str, Any]:
    """Download & SHA256-verify the MIT open-weights jevos GGUF into ``~/.jaeger/models/jevos/``."""
    spec = JEVOS_VARIANTS.get(variant)
    if spec is None:
        raise ValueError(f"Unknown jevos variant {variant!r}; expected one of {sorted(JEVOS_VARIANTS)}")

    filename = str(spec["filename"])
    dest_dir = _default_state_dir(state_dir) / "models" / "jevos"
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / filename

    req_sums = urllib.request.Request(
        JEVOS_CHECKSUMS_URL,
        headers={"User-Agent": "JaegerAI/jaeger-models"},
    )
    with urllib.request.urlopen(req_sums, timeout=min(timeout_s, 30.0)) as resp:
        sums_text = resp.read().decode("utf-8", errors="replace")
    expected_sha = _parse_sha256sums(sums_text, filename)
    if not expected_sha:
        raise ValueError(f"Could not find checksum for {filename} in {JEVOS_CHECKSUMS_URL}")

    if dest.is_file() and _sha256_file(dest) == expected_sha:
        return {
            "ok": True,
            "already_installed": True,
            "path": str(dest),
            "filename": filename,
            "variant": variant,
            "version": JEVOS_RELEASE_VERSION,
            "sha256": expected_sha,
            "size_bytes": dest.stat().st_size,
        }

    part = dest.with_suffix(dest.suffix + ".part")
    h = hashlib.sha256()
    total = 0
    try:
        req_bin = urllib.request.Request(
            str(spec["url"]),
            headers={"User-Agent": "JaegerAI/jaeger-models"},
        )
        with urllib.request.urlopen(req_bin, timeout=timeout_s) as resp, part.open("wb") as out:
            while True:
                chunk = resp.read(1024 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                h.update(chunk)
                total += len(chunk)
        actual_sha = h.hexdigest()
        if actual_sha != expected_sha:
            part.unlink(missing_ok=True)
            raise ValueError(
                f"SHA256 mismatch for {filename}: expected {expected_sha}, got {actual_sha}"
            )
        part.replace(dest)
    except Exception:
        part.unlink(missing_ok=True)
        raise

    decide_mod = sys.modules.get("jaeger_models.decide")
    if decide_mod is not None:
        decide_mod.clear_llamacpp_scorer_cache(dest)
    return {
        "ok": True,
        "already_installed": False,
        "path": str(dest),
        "filename": filename,
        "variant": variant,
        "version": JEVOS_RELEASE_VERSION,
        "sha256": actual_sha,
        "size_bytes": total,
    }


def check_upstream_jev_release(*, timeout_s: float = 10.0) -> dict[str, Any]:
    """Query GitHub releases for ``feder-cr/jev`` so Jaeger can audit upstream improvements."""
    url = "https://api.github.com/repos/feder-cr/jev/releases/latest"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "JaegerAI/jaeger-models",
            "Accept": "application/vnd.github+json",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    latest_tag = str(data.get("tag_name") or "").strip()
    return {
        "ok": True,
        "current_version": JEVOS_RELEASE_VERSION,
        "latest_version": latest_tag or JEVOS_RELEASE_VERSION,
        "update_available": bool(latest_tag and latest_tag != JEVOS_RELEASE_VERSION),
        "release_name": str(data.get("name") or latest_tag),
        "published_at": str(data.get("published_at") or ""),
        "release_url": str(data.get("html_url") or "https://github.com/feder-cr/jev/releases"),
        "assets": [
            {"name": str(a.get("name") or ""), "size": int(a.get("size") or 0)}
            for a in (data.get("assets") or [])
            if str(a.get("name") or "").endswith((".gguf", ".txt"))
        ],
    }


