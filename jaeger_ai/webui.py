"""Locate independently built Jaeger WebUI assets."""

from __future__ import annotations

import os
import re
from pathlib import Path


def webui_cache() -> Path:
    override = os.environ.get("JAEGER_UI_CACHE")
    return Path(override).expanduser() if override else Path.home() / ".cache" / "jaeger" / "web"


def installed_webui() -> Path | None:
    override = os.environ.get("JAEGER_UI_DIST")
    if override:
        root = Path(override).expanduser().resolve()
        if not (root / "index.html").is_file():
            raise ValueError(f"Jaeger WebUI index is missing from {root}")
        return root
    cache = webui_cache()
    pointer = cache / "current"
    if not pointer.is_file():
        return None
    generation = pointer.read_text(encoding="utf-8").strip()
    if not re.fullmatch(r"web-[a-f0-9]{32}", generation):
        raise ValueError("Invalid Jaeger WebUI installation pointer.")
    root = cache / generation / "dist"
    if not (root / "index.html").is_file():
        raise ValueError(f"Jaeger WebUI index is missing from {root}")
    return root
