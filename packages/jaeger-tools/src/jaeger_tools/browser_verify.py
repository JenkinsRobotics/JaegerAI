"""Local-only headless browser verification tool (`browser_verify_local`).

Inspects a local dev server (`http://127.0.0.1:<port>/...`, `http://localhost:<port>/...`)
or a workspace-scoped HTML file using Playwright Chromium inside a bounded, isolated
subprocess so Jaeger can catch JS runtime errors, console errors, failed network
requests, broken images, and desktop/mobile horizontal layout overflow before finishing.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_DEFAULT_VIEWPORTS: dict[str, tuple[int, int]] = {
    "desktop": (1440, 900),
    "mobile": (390, 844),
}

_WORKER_SCRIPT = r"""
import json, sys
from pathlib import Path
from playwright.sync_api import sync_playwright

cfg = json.loads(sys.argv[1])
url = cfg["url"]
viewports = cfg["viewports"]
wait_ms = int(cfg.get("wait_ms") or 300)
clicks = cfg.get("clicks") or []
assert_text = str(cfg.get("assert_text") or "").strip()
screenshot_dir = str(cfg.get("screenshot_dir") or "").strip()
timeout_ms = int(cfg.get("timeout_ms") or 12000)

results = []
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    try:
        for vp in viewports:
            label = vp["label"]
            width = int(vp["width"])
            height = int(vp["height"])
            context = browser.new_context(viewport={"width": width, "height": height})
            page = context.new_page()
            console_errors = []
            page_errors = []
            failed_requests = []

            def _on_console(msg):
                if msg.type in ("error", "assert"):
                    console_errors.append(str(msg.text)[:300])

            def _on_pageerror(err):
                page_errors.append(str(err)[:300])

            def _on_request_failed(req):
                failure = req.failure
                failed_requests.append(f"{req.method} {req.url} ({failure})")

            def _on_response(resp):
                if resp.status >= 400:
                    failed_requests.append(f"{resp.status} {resp.url}")

            page.on("console", _on_console)
            page.on("pageerror", _on_pageerror)
            page.on("requestfailed", _on_request_failed)
            page.on("response", _on_response)

            resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=min(4000, timeout_ms))
            except Exception:
                pass
            for selector in clicks:
                if len(clicks) > 1 and page.url.split("#")[0] != url.split("#")[0]:
                    raise ValueError("Interaction left the original page. Stopping verification.")
                page.locator(selector).first.click(timeout=min(4000, timeout_ms))
            if wait_ms > 0:
                page.wait_for_timeout(wait_ms)

            metrics = page.evaluate('''() => {
                const docEl = document.documentElement;
                const scrollW = docEl ? docEl.scrollWidth : 0;
                const innerW = window.innerWidth || 0;
                const overflow = Math.max(0, Math.round(scrollW - innerW));
                const imgs = Array.from(document.querySelectorAll('img'));
                const brokenImgs = imgs.filter(img => img.complete && img.naturalWidth === 0).length;
                const interactive = document.querySelectorAll(
                    'button, a[href], input, select, textarea, [role="button"]'
                ).length;
                const bodyText = ((document.body && document.body.innerText) || '').replace(/\\s+/g, ' ').trim();
                return {
                    title: document.title || '',
                    horizontal_overflow_px: overflow,
                    scroll_width: scrollW,
                    viewport_width: innerW,
                    broken_images: brokenImgs,
                    interactive_elements_count: interactive,
                    visible_text_preview: bodyText.slice(0, 600),
                    body_text_full_len: bodyText.length,
                    has_assert_text: true,
                };
            }''')
            assert_found = True
            if assert_text:
                full_text = page.evaluate("() => (document.body && document.body.innerText) || ''")
                assert_found = assert_text.lower() in str(full_text).lower()

            screenshot_path = ""
            if screenshot_dir:
                out_dir = Path(screenshot_dir)
                out_dir.mkdir(parents=True, exist_ok=True)
                out_file = out_dir / f"verify_{label}_{width}x{height}.png"
                page.screenshot(path=str(out_file), full_page=False)
                screenshot_path = str(out_file)

            http_status = resp.status if resp is not None else (200 if url.startswith("file://") else 0)
            results.append({
                "viewport": label,
                "clicks_completed": len(clicks),
                "width": width,
                "height": height,
                "http_status": http_status,
                "title": metrics.get("title", ""),
                "console_errors": console_errors[:20],
                "page_errors": page_errors[:20],
                "failed_requests": failed_requests[:20],
                "horizontal_overflow_px": int(metrics.get("horizontal_overflow_px") or 0),
                "broken_images": int(metrics.get("broken_images") or 0),
                "interactive_elements_count": int(metrics.get("interactive_elements_count") or 0),
                "visible_text_preview": metrics.get("visible_text_preview", ""),
                "assert_text_found": assert_found,
                "screenshot_path": screenshot_path,
            })
            context.close()
    finally:
        browser.close()

print(json.dumps({"viewports": results}))
"""


def validate_local_verify_target(target: str, workspace: Path | str) -> str:
    """Validate and normalize a local-only verification URL or workspace-scoped HTML file.

    Fail-closed: allows ONLY loopback HTTP(S) (`127.0.0.1`, `localhost`, `::1`) or
    existing regular files strictly inside `workspace`. Rejects external URLs, LAN/metadata
    IPs, credentials in URLs, `javascript:`/`data:`, and path escapes.
    """
    raw = (target or "").strip()
    if not raw:
        raise ValueError("url or local workspace file path is required")
    ws = Path(workspace).expanduser().resolve()

    if "://" in raw or raw.lower().startswith(("javascript:", "data:", "vbscript:")):
        parsed = urlparse(raw)
        scheme = (parsed.scheme or "").lower()
        if scheme in ("http", "https"):
            if parsed.username or parsed.password:
                raise ValueError("credentials in verification URL are not allowed")
            host = (parsed.hostname or "").strip().lower()
            if host not in _LOOPBACK_HOSTS:
                raise ValueError(
                    f"browser_verify_local only allows loopback targets (127.0.0.1/localhost/::1), got {host!r}"
                )
            return raw
        if scheme == "file":
            if parsed.netloc and parsed.netloc.lower() not in ("", "localhost"):
                raise ValueError("remote file:// hosts are not allowed")
            file_path = Path(parsed.path).expanduser().resolve()
            if not file_path.is_relative_to(ws) or not file_path.is_file():
                raise ValueError("file:// target must exist inside the active workspace")
            return file_path.as_uri()
        raise ValueError(f"unsupported scheme {scheme!r} for browser_verify_local")

    candidate = Path(raw).expanduser()
    resolved = (ws / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()
    if not resolved.is_relative_to(ws):
        raise ValueError("local file path escapes the active workspace")
    if not resolved.is_file():
        raise ValueError(f"workspace file not found: {raw}")
    return resolved.as_uri()


def _normalize_viewports(viewports: Sequence[str] | None, *, width: int | None = None, height: int | None = None) -> list[dict[str, Any]]:
    if width is not None and height is not None:
        w = max(280, min(int(width), 2560))
        h = max(320, min(int(height), 1600))
        return [{"label": "custom", "width": w, "height": h}]
    requested = list(viewports) if viewports else ["desktop", "mobile"]
    out: list[dict[str, Any]] = []
    for item in requested[:4]:
        key = str(item or "").strip().lower()
        if key in _DEFAULT_VIEWPORTS:
            w, h = _DEFAULT_VIEWPORTS[key]
            out.append({"label": key, "width": w, "height": h})
        else:
            m = re.fullmatch(r"(\d{3,4})x(\d{3,4})", key)
            if m:
                out.append({
                    "label": key,
                    "width": max(280, min(int(m.group(1)), 2560)),
                    "height": max(320, min(int(m.group(2)), 1600)),
                })
    return out or [{"label": "desktop", "width": 1440, "height": 900}]


def verify_local_page(
    target: str,
    *,
    workspace: Path | str,
    viewports: Sequence[str] | None = None,
    viewport_width: int | None = None,
    viewport_height: int | None = None,
    wait_ms: int = 300,
    click_selector: str = "",
    click_selectors: Sequence[str] | None = None,
    assert_text: str = "",
    save_screenshot: bool = False,
    timeout_s: float = 20.0,
) -> dict[str, Any]:
    """Run headless Chromium verification on a local URL or workspace HTML file."""
    url = validate_local_verify_target(target, workspace)
    ws = Path(workspace).expanduser().resolve()
    vp_list = _normalize_viewports(viewports, width=viewport_width, height=viewport_height)
    bounded_wait = max(0, min(int(wait_ms), 3000))
    bounded_timeout = max(4.0, min(float(timeout_s), 30.0))
    screenshot_dir = str(ws / ".jaeger" / "verify") if save_screenshot else ""

    clicks = [click_selector.strip()] if click_selector.strip() else []
    if click_selectors is not None:
        if (clicks or not isinstance(click_selectors, (tuple, list)) or not 1 <= len(click_selectors) <= 6
                or any(not isinstance(s, str) or not s.strip() or len(s) > 512 for s in click_selectors)):
            raise ValueError("Use click_selector or click_selectors with 1–6 nonempty selectors up to 512 characters.")
        clicks = list(click_selectors)
    payload = {
        "url": url,
        "viewports": vp_list,
        "wait_ms": bounded_wait,
        "clicks": clicks,
        "assert_text": (assert_text or "").strip(),
        "screenshot_dir": screenshot_dir,
        "timeout_ms": int(max(3000, (bounded_timeout - 2.0) * 1000)),
    }
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _WORKER_SCRIPT, json.dumps(payload)],
            capture_output=True,
            text=True,
            timeout=bounded_timeout,
            stdin=subprocess.DEVNULL,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "url": url,
            "error": f"browser_verify_local timed out after {bounded_timeout:.1f}s",
            "defects": [f"timeout after {bounded_timeout:.1f}s"],
            "viewports": [],
        }

    if proc.returncode != 0:
        err_tail = (proc.stderr or proc.stdout or "").strip()[-400:]
        logger.debug("browser_verify_local worker exited %s: %s", proc.returncode, err_tail)
        return {
            "ok": False,
            "url": url,
            "error": f"headless browser verification failed (exit {proc.returncode}): {err_tail}",
            "defects": [f"browser worker failed (exit {proc.returncode})"],
            "viewports": [],
        }

    try:
        parsed: Mapping[str, Any] = json.loads((proc.stdout or "").strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {
            "ok": False,
            "url": url,
            "error": "browser_verify_local returned malformed output",
            "defects": ["malformed browser verification output"],
            "viewports": [],
        }

    vp_results = list(parsed.get("viewports") or [])
    defects: list[str] = []
    for vp in vp_results:
        label = f"{vp.get('viewport')} ({vp.get('width')}x{vp.get('height')})"
        status = int(vp.get("http_status") or 0)
        if status >= 400 or status == 0:
            defects.append(f"{label}: HTTP status {status}")
        for err in vp.get("page_errors") or ():
            defects.append(f"{label}: uncaught pageerror: {err}")
        for err in vp.get("console_errors") or ():
            defects.append(f"{label}: console.error: {err}")
        for req in vp.get("failed_requests") or ():
            defects.append(f"{label}: failed request: {req}")
        overflow = int(vp.get("horizontal_overflow_px") or 0)
        if overflow > 2:
            defects.append(f"{label}: horizontal overflow of {overflow}px")
        broken = int(vp.get("broken_images") or 0)
        if broken > 0:
            defects.append(f"{label}: {broken} broken image(s)")
        if assert_text and not vp.get("assert_text_found", True):
            defects.append(f"{label}: expected text {assert_text!r} not visible")

    return {
        "ok": bool(vp_results) and not defects,
        "url": url,
        "defects": defects,
        "defect_count": len(defects),
        "viewports": vp_results,
    }


__all__ = ["validate_local_verify_target", "verify_local_page"]
