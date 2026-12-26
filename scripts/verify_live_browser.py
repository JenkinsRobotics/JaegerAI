#!/usr/bin/env python3
"""Real Browser Playwright Chromium E2E Smoke Script for JaegerAI Nexus WebUI.

Verifies desktop (1440x900) and mobile (390x844) viewports against a live
Jaeger Gateway URL:
  - 0 console errors (msg.type == "error")
  - 0 uncaught pageerror exceptions
  - 0 HTTP 5xx responses on /v1/* or /api/*
  - Clean login screen verification when sign_in_required is active, OR
    mounted #root UI without hardcoded "This device" text when authenticated.

Exit codes:
  0: All checks passed
  1: One or more E2E assertions failed (or target URL unreachable)
  2: Playwright or Chromium binary unavailable (never fakes a pass)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

VIEWPORTS: tuple[tuple[str, int, int], ...] = (
    ("desktop", 1440, 900),
    ("mobile", 390, 844),
)
DEFAULT_CANDIDATE_URLS: tuple[str, ...] = (
    "http://127.0.0.1:33418",
    "http://127.0.0.1:8790",
)
PLAYWRIGHT_INSTALL_HINT = (
    "Install Playwright and Chromium in the active environment: "
    "~/.jaeger/venv/bin/pip install playwright && ~/.jaeger/venv/bin/playwright install chromium"
)


def _emit(payload: dict[str, Any], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2))
    else:
        print(json.dumps(payload))


def _probe_health(base_url: str, timeout_s: float = 2.0) -> tuple[bool, dict[str, Any]]:
    url = f"{base_url.rstrip('/')}/health"
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw) if raw.strip() else {}
            return True, data if isinstance(data, dict) else {}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return False, {}


def _auto_detect_gateway_url() -> str | None:
    env_url = (os.environ.get("JAEGER_GATEWAY_URL") or "").strip()
    if env_url:
        return env_url.rstrip("/")

    state_dir = Path(os.environ.get("JAEGER_STATE_DIR") or (Path.home() / ".jaeger"))
    lock_path = state_dir / "run" / "gateway.lock"
    if lock_path.is_file():
        try:
            lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
            port = int(lock_data.get("port") or 0)
            host = str(lock_data.get("host") or "127.0.0.1").strip() or "127.0.0.1"
            if port > 0:
                candidate = f"http://{host}:{port}"
                ok, _ = _probe_health(candidate, timeout_s=1.5)
                if ok:
                    return candidate
        except (OSError, ValueError, TypeError, KeyError):
            pass

    for candidate in DEFAULT_CANDIDATE_URLS:
        ok, _ = _probe_health(candidate, timeout_s=1.5)
        if ok:
            return candidate
    return None


def _is_api_path(url: str) -> bool:
    path = urlparse(url).path or ""
    return path.startswith("/v1/") or path.startswith("/api/")


def _is_missing_browser_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        needle in msg
        for needle in (
            "executable doesn't exist",
            "playwright install",
            "failed to launch",
            "browserType.launch".lower(),
            "chromium",
        )
    ) and ("not found" in msg or "doesn't exist" in msg or "install" in msg)


def _run_viewport_check(
    browser: Any,
    *,
    url: str,
    name: str,
    width: int,
    height: int,
    timeout_ms: int,
    health_sign_in_required: bool,
) -> dict[str, Any]:
    console_errors: list[str] = []
    page_errors: list[str] = []
    api_5xx: list[dict[str, Any]] = []

    context = browser.new_context(viewport={"width": width, "height": height})
    page = context.new_page()

    def _on_console(msg: Any) -> None:
        if getattr(msg, "type", "") == "error":
            console_errors.append(str(getattr(msg, "text", "")))

    def _on_pageerror(err: Any) -> None:
        page_errors.append(str(err))

    def _on_response(resp: Any) -> None:
        try:
            status = int(resp.status)
            resp_url = str(resp.url)
        except (TypeError, ValueError, AttributeError):
            return
        if status >= 500 and _is_api_path(resp_url):
            api_5xx.append({"url": resp_url, "status": status})

    page.on("console", _on_console)
    page.on("pageerror", _on_pageerror)
    page.on("response", _on_response)

    failures: list[str] = []
    authenticated = False
    login_screen_verified = False
    root_mounted = False

    try:
        response = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
        try:
            page.wait_for_load_state("networkidle", timeout=min(timeout_ms, 5000))
        except Exception:  # noqa: BLE001 - SSE/WS streams can prevent networkidle
            pass

        http_status = int(response.status) if response is not None else 0
        if http_status >= 500:
            failures.append(f"Navigation returned HTTP {http_status}")

        body_text = page.locator("body").inner_text(timeout=timeout_ms)
        has_password_input = page.locator('input[type="password"]').count() > 0
        has_form = page.locator("form").count() > 0
        root_loc = page.locator("#root")
        root_html = root_loc.inner_html(timeout=timeout_ms).strip() if root_loc.count() > 0 else ""

        is_login_screen = health_sign_in_required or (has_form and has_password_input and not root_html)
        if is_login_screen:
            authenticated = False
            if has_form and has_password_input:
                login_screen_verified = True
            else:
                failures.append("sign_in_required active but login form/password input did not render")
        else:
            authenticated = True
            root_mounted = bool(root_html)
            if not root_mounted:
                failures.append("Root UI (#root) is empty or missing")
            if "This device" in body_text:
                failures.append('Body text contains hardcoded "This device"')
    except Exception as exc:  # noqa: BLE001
        failures.append(f"Navigation or DOM check failed: {exc}")
    finally:
        context.close()

    if console_errors:
        failures.append(f"{len(console_errors)} console error(s)")
    if page_errors:
        failures.append(f"{len(page_errors)} uncaught pageerror exception(s)")
    if api_5xx:
        failures.append(f"{len(api_5xx)} HTTP 5xx response(s) on /v1/* or /api/*")

    return {
        "viewport": name,
        "width": width,
        "height": height,
        "ok": len(failures) == 0,
        "authenticated": authenticated,
        "login_screen_verified": login_screen_verified,
        "root_mounted": root_mounted,
        "console_errors": console_errors,
        "page_errors": page_errors,
        "api_5xx": api_5xx,
        "failures": failures,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run real headless Chromium Playwright E2E smoke checks against a live Jaeger Gateway WebUI.",
    )
    parser.add_argument(
        "--url",
        default="",
        help="Target Jaeger Gateway URL (auto-detected from JAEGER_GATEWAY_URL, gateway.lock, or loopback if omitted).",
    )
    parser.add_argument(
        "--timeout-ms",
        type=int,
        default=15000,
        help="Per-navigation timeout in milliseconds (default: 15000).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Format output as pretty-printed JSON (stdout is always valid JSON).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    as_json = bool(args.json)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        _emit(
            {
                "ok": False,
                "skipped": True,
                "reason": "playwright_unavailable",
                "hint": PLAYWRIGHT_INSTALL_HINT,
            },
            as_json=as_json,
        )
        return 2

    target_url = (args.url or "").strip().rstrip("/")
    if not target_url:
        detected = _auto_detect_gateway_url()
        if not detected:
            _emit(
                {
                    "ok": False,
                    "skipped": False,
                    "reason": "gateway_url_not_found",
                    "hint": "Pass --url http://127.0.0.1:<port> or start the live Gateway first.",
                },
                as_json=as_json,
            )
            return 1
        target_url = detected

    _health_ok, health_payload = _probe_health(target_url, timeout_s=min(args.timeout_ms / 1000.0, 3.0))
    health_sign_in_required = bool(health_payload.get("sign_in_required"))

    results: list[dict[str, Any]] = []
    try:
        with sync_playwright() as pw:
            try:
                browser = pw.chromium.launch(headless=True)
            except Exception as exc:  # noqa: BLE001
                if _is_missing_browser_error(exc):
                    _emit(
                        {
                            "ok": False,
                            "skipped": True,
                            "reason": "playwright_unavailable",
                            "hint": PLAYWRIGHT_INSTALL_HINT,
                            "detail": str(exc),
                        },
                        as_json=as_json,
                    )
                    return 2
                raise
            try:
                for vp_name, width, height in VIEWPORTS:
                    results.append(
                        _run_viewport_check(
                            browser,
                            url=target_url,
                            name=vp_name,
                            width=width,
                            height=height,
                            timeout_ms=args.timeout_ms,
                            health_sign_in_required=health_sign_in_required,
                        )
                    )
            finally:
                browser.close()
    except Exception as exc:  # noqa: BLE001
        _emit(
            {
                "ok": False,
                "skipped": False,
                "url": target_url,
                "error": str(exc),
            },
            as_json=as_json,
        )
        return 1

    all_ok = bool(results) and all(r["ok"] for r in results)
    authenticated = any(r["authenticated"] for r in results)
    login_screen_verified = all(r["login_screen_verified"] for r in results) and not authenticated
    summary = {
        "ok": all_ok,
        "skipped": False,
        "url": target_url,
        "authenticated": authenticated,
        "login_screen_verified": login_screen_verified,
        "viewports": results,
    }
    _emit(summary, as_json=as_json)
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
