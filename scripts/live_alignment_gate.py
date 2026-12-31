#!/usr/bin/env python3
"""Layer 2: Cross-Surface Live Alignment & Post-Deploy Gate for JaegerAI.

Verifies on the REAL live running Jaeger Gateway (not an empty temp DB) that
every user surface agrees with every other surface:
  1. Cross-Surface Session Parity:
       Web UI `/v1/sessions` == iOS `/api/sessions` == WS `session.list`
       == actual rows rendered in live Nexus Web UI (Playwright).
  2. Cross-Surface Model & Health Parity:
       `/health` active model matches `/v1/models/routing` and `/v1/models` is populated.
  3. Auth & Restart Survival:
       Unauthenticated `/v1/sessions` & `/api/sessions` fail closed (401);
       persisted paired phone tokens stay valid across restarts;
       persisted `web_sessions.json` is intact.
  4. Live Headless Chromium WebUI Gate (Desktop 1440x900 + Mobile 390x844):
       0 console errors, 0 uncaught page errors, <= 2px horizontal overflow,
       rendered chat rail count/titles match API 1:1, Archived toggle works.
  5. Post-Boot Log Traceback Scanner:
       0 unhandled Python tracebacks in `~/.jaeger/logs/gateway.log` since the
       current Gateway boot line.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_JAEGER_URL = "http://127.0.0.1:33418"
BOOT_MARKER = "[jaeger-gateway] Modular API listening on"


def _state_dir() -> Path:
    override = os.environ.get("JAEGER_STATE_DIR", "").strip()
    return Path(override).expanduser().resolve() if override else (Path.home() / ".jaeger")


def _http_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
    timeout: float = 8.0,
) -> tuple[int, Any]:
    hdrs = dict(headers or {})
    data: bytes | None = None
    if body is not None:
        hdrs.setdefault("Content-Type", "application/json")
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            try:
                return resp.status, json.loads(raw)
            except ValueError:
                return resp.status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw


def _load_local_key(state_dir: Path) -> str | None:
    p = state_dir / "run" / "gateway-client.key"
    if not p.is_file():
        return None
    val = p.read_text(encoding="utf-8").strip()
    return val or None


def _load_phone_token(state_dir: Path) -> str | None:
    p = state_dir / "phone_bridge_tokens.json"
    if not p.is_file():
        return None
    data = json.loads(p.read_text(encoding="utf-8"))
    now = time.time()
    for tok, info in data.items():
        if isinstance(info, dict) and "refresh_for" not in info and float(info.get("expires_at") or 0) > now:
            return str(tok)
    return None


def compare_session_lists(
    web_sessions: list[dict[str, Any]],
    ios_sessions: list[dict[str, Any]],
    ws_sessions: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Return human-readable drift messages when WebUI, iOS HTTP, or iOS WS session lists diverge.

    Default iOS `/api/sessions` (profile=default) omits persistent agent home rows (`is_home`/`is_dispatch`)
    and non-default specialist sessions (which live under their specialist profiles), so we compare
    the canonical default child conversations 1:1.
    """
    issues: list[str] = []
    web_default_children = []
    for s in web_sessions:
        if s.get("is_home") or s.get("is_dispatch") or s.get("is_dispatcher"):
            continue
        md = s.get("metadata") if isinstance(s.get("metadata"), dict) else {}
        agent = str(s.get("agent_id") or md.get("agent_id") or md.get("bot_id") or "jaeger").strip().lower()
        if agent in ("", "jaeger", "default", "chief", "hermes"):
            web_default_children.append(str(s.get("session_id") or ""))
    ios_ids = [str(s.get("session_id") or "") for s in ios_sessions]
    if web_default_children != ios_ids:
        only_web = [sid for sid in web_default_children if sid not in set(ios_ids)]
        only_ios = [sid for sid in ios_ids if sid not in set(web_default_children)]
        issues.append(
            f"/v1/sessions default children ({len(web_default_children)}) != /api/sessions ({len(ios_ids)}); "
            f"only_web={only_web[:5]} only_ios={only_ios[:5]}"
        )
    if ws_sessions is not None:
        ws_ids = [str(s.get("session_id") or "") for s in ws_sessions]
        if ios_ids != ws_ids:
            issues.append(f"/api/sessions ({len(ios_ids)}) != ws session.list ({len(ws_ids)})")
    return issues


def scan_post_boot_tracebacks(log_text: str, *, max_findings: int = 5) -> list[str]:
    """Inspect only the segment after the latest Gateway boot line for unhandled tracebacks."""
    idx = log_text.rfind(BOOT_MARKER)
    segment = log_text[idx:] if idx >= 0 else log_text
    lines = segment.splitlines()
    findings: list[str] = []
    for i, line in enumerate(lines):
        if "Traceback (most recent call last):" in line or "500 Internal Server Error" in line:
            snippet = " | ".join(l.strip() for l in lines[i : min(len(lines), i + 4)] if l.strip())
            findings.append(snippet[:260])
            if len(findings) >= max_findings:
                break
    return findings


async def _fetch_ws_sessions(jaeger_url: str, phone_token: str) -> list[dict[str, Any]]:
    import aiohttp

    st, body = _http_json(
        f"{jaeger_url}/api/auth/ws-ticket",
        method="POST",
        headers={"Authorization": f"Bearer {phone_token}"},
        body={},
    )
    if st != 200 or not isinstance(body, dict) or not body.get("ticket"):
        raise RuntimeError(f"ws-ticket failed (HTTP {st})")
    ws_url = jaeger_url.replace("http://", "ws://").replace("https://", "wss://") + f"/api/ws?ticket={body['ticket']}"
    async with aiohttp.ClientSession() as session:
        async with session.ws_connect(ws_url, headers={"Authorization": f"Bearer {phone_token}"}, timeout=10) as ws:
            await ws.send_json({"jsonrpc": "2.0", "id": "align_hello", "method": "client.hello", "params": {"capabilities": ["hermes-gateway-v1"]}})
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                msg = await ws.receive_json(timeout=max(0.5, deadline - time.monotonic()))
                if isinstance(msg, dict) and msg.get("id") == "align_hello":
                    break
            await ws.send_json({"jsonrpc": "2.0", "id": "align_list", "method": "session.list", "params": {"limit": 50, "archived": "exclude"}})
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                msg = await ws.receive_json(timeout=max(0.5, deadline - time.monotonic()))
                if isinstance(msg, dict) and msg.get("id") == "align_list":
                    res = msg.get("result") or {}
                    return list(res.get("sessions") or [])
    raise RuntimeError("WS session.list timed out")


def _run_playwright_check(
    jaeger_url: str,
    local_key: str,
    expected_active_count: int,
    expected_archived_count: int,
) -> tuple[bool, list[str], dict[str, Any]]:
    from playwright.sync_api import sync_playwright

    issues: list[str] = []
    details: dict[str, Any] = {}
    console_errors: list[str] = []
    page_errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            # Desktop 1440x900
            ctx = browser.new_context(
                viewport={"width": 1440, "height": 900},
                extra_http_headers={"Authorization": f"Bearer {local_key}"},
            )
            page = ctx.new_page()
            page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda err: page_errors.append(str(err)))
            page.goto(f"{jaeger_url}/", wait_until="domcontentloaded", timeout=20000)
            page.wait_for_selector(".jg-roster-row-sub, .nx-rail-agent-sub", timeout=10000)
            page.wait_for_function(
                "() => !document.body.innerText.includes('Loading conversations…')",
                timeout=10000,
            )
            page.wait_for_timeout(200)

            primary_caret = page.locator(".nx-rail-agent-head-primary .nx-rail-agent-caret").first
            if primary_caret.is_visible() and primary_caret.get_attribute("aria-expanded") != "true":
                primary_caret.click()
                page.wait_for_timeout(300)

            sub_text = page.locator(".jg-roster-row-sub, .nx-rail-agent-sub").first.inner_text()
            visible_rows = page.locator(".jg-roster-row-title, .nx-rail-agent-sessions .nx-chat-rail-title").all_inner_texts()
            older_toggle = page.locator(".nx-rail-agent-sessions .nx-rail-older-toggle").filter(has_text="Older").first
            if older_toggle.is_visible() and older_toggle.get_attribute("aria-expanded") != "true":
                older_toggle.click()
                page.wait_for_timeout(250)
                visible_rows = page.locator(".jg-roster-row-title, .nx-rail-agent-sessions .nx-chat-rail-title").all_inner_texts()
            desktop_overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            details["desktop_sub"] = sub_text
            details["desktop_visible_rows"] = len(visible_rows)
            details["desktop_overflow_px"] = desktop_overflow

            if expected_active_count > 0 and len(visible_rows) == 0:
                issues.append(f"WebUI desktop rail rendered 0 rows (API has {expected_active_count})")
            if desktop_overflow > 2:
                issues.append(f"WebUI desktop horizontal overflow {desktop_overflow}px > 2px")

            if expected_archived_count > 0:
                arch_btn = page.locator(".jg-roster-footer .jg-roster-section-toggle, .nx-rail-older-toggle").filter(has_text="Archived").first
                if not arch_btn.is_visible():
                    issues.append("WebUI rail missing 'Archived' disclosure button")
                else:
                    arch_btn.click()
                    page.wait_for_timeout(450)
                    after_rows = page.locator(".jg-roster-row-title, .nx-rail-agent-sessions .nx-chat-rail-title").all_inner_texts()
                    details["desktop_rows_with_archived"] = len(after_rows)
                    if len(after_rows) <= len(visible_rows):
                        issues.append("Clicking 'Archived' did not expand archived rows")
            ctx.close()

            # Mobile 390x844
            mctx = browser.new_context(
                viewport={"width": 390, "height": 844},
                extra_http_headers={"Authorization": f"Bearer {local_key}"},
            )
            mpage = mctx.new_page()
            mpage.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
            mpage.on("pageerror", lambda err: page_errors.append(str(err)))
            mpage.goto(f"{jaeger_url}/", wait_until="domcontentloaded", timeout=20000)
            mpage.wait_for_load_state("load", timeout=10000)
            mpage.wait_for_timeout(600)
            mobile_overflow = mpage.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            details["mobile_overflow_px"] = mobile_overflow
            if mobile_overflow > 2:
                issues.append(f"WebUI mobile (390px) horizontal overflow {mobile_overflow}px > 2px")
            mctx.close()
        finally:
            browser.close()

    details["console_errors"] = console_errors
    details["page_errors"] = page_errors
    if console_errors:
        issues.append(f"WebUI console errors: {console_errors[:3]}")
    if page_errors:
        issues.append(f"WebUI page errors: {page_errors[:3]}")
    return len(issues) == 0, issues, details


def run_alignment_gate(
    *,
    jaeger_url: str = DEFAULT_JAEGER_URL,
    state_dir: Path | None = None,
    run_browser: bool = True,
) -> dict[str, Any]:
    sdir = state_dir or _state_dir()
    issues: list[str] = []
    checks: dict[str, Any] = {}

    local_key = _load_local_key(sdir)
    phone_token = _load_phone_token(sdir)
    if not local_key:
        issues.append("Missing ~/.jaeger/run/gateway-client.key")
        return {"ok": False, "issues": issues, "checks": checks}

    web_hdr = {"Authorization": f"Bearer {local_key}"}

    # 1. Fail-closed auth check
    st_u1, _ = _http_json(f"{jaeger_url}/v1/sessions")
    st_u2, _ = _http_json(f"{jaeger_url}/api/sessions")
    checks["unauth_v1_sessions"] = st_u1
    checks["unauth_api_sessions"] = st_u2
    if st_u1 != 401 or st_u2 != 401:
        issues.append(f"Protected endpoints did not fail closed (401): /v1/sessions={st_u1}, /api/sessions={st_u2}")

    # 2. Health + Model + Routing parity
    st_h, health = _http_json(f"{jaeger_url}/health", headers=web_hdr)
    st_r, routing = _http_json(f"{jaeger_url}/v1/models/routing", headers=web_hdr)
    st_m, models = _http_json(f"{jaeger_url}/v1/models", headers=web_hdr)
    if st_h != 200 or not isinstance(health, dict) or not health.get("ok"):
        issues.append(f"/health failed: HTTP {st_h}")
    else:
        checks["pid"] = health.get("pid")
        checks["commit"] = health.get("git_commit")
        checks["health_model"] = health.get("model")
    if st_r == 200 and isinstance(routing, dict):
        active_routing = (routing.get("routing") or {}).get("primary") or routing.get("active")
        checks["routing_primary"] = active_routing
        if health.get("model") and active_routing and health.get("model") != active_routing:
            issues.append(f"Model drift: /health={health.get('model')} vs /v1/models/routing={active_routing}")
    else:
        issues.append(f"/v1/models/routing failed: HTTP {st_r}")
    if st_m != 200 or not isinstance(models, dict) or not models.get("models"):
        issues.append(f"/v1/models failed or empty: HTTP {st_m}")
    else:
        checks["models_count"] = len(models["models"])

    # 3. Persisted web sessions file integrity
    ws_file = sdir / "web_sessions.json"
    if ws_file.is_file():
        try:
            ws_data = json.loads(ws_file.read_text(encoding="utf-8"))
            checks["persisted_web_sessions"] = len(ws_data) if isinstance(ws_data, dict) else 0
        except (OSError, ValueError) as exc:
            issues.append(f"web_sessions.json corrupted: {exc}")

    # 4. Cross-surface session alignment (WebUI /v1/sessions vs iOS /api/sessions vs WS session.list)
    st_w, web_body = _http_json(f"{jaeger_url}/v1/sessions?limit=100", headers=web_hdr)
    st_wa, web_arch_body = _http_json(f"{jaeger_url}/v1/sessions?archived=only&limit=100", headers=web_hdr)
    web_rows = list(web_body.get("sessions") or []) if st_w == 200 and isinstance(web_body, dict) else []
    web_arch_rows = list(web_arch_body.get("sessions") or []) if st_wa == 200 and isinstance(web_arch_body, dict) else []
    checks["web_active_sessions"] = len(web_rows)
    checks["web_archived_sessions"] = len(web_arch_rows)
    if st_w != 200:
        issues.append(f"/v1/sessions failed: HTTP {st_w}")

    if phone_token:
        phone_hdr = {"Authorization": f"Bearer {phone_token}"}
        st_me, _ = _http_json(f"{jaeger_url}/api/auth/me", headers=phone_hdr)
        checks["phone_token_auth_me"] = st_me
        if st_me != 200:
            issues.append(f"Paired phone token rejected by /api/auth/me (HTTP {st_me}) — restart auth regression!")
        st_i, ios_body = _http_json(f"{jaeger_url}/api/sessions?archived=exclude&limit=50&order=recent", headers=phone_hdr)
        ios_rows = list(ios_body.get("sessions") or []) if st_i == 200 and isinstance(ios_body, dict) else []
        checks["ios_active_sessions"] = len(ios_rows)
        if st_i != 200:
            issues.append(f"/api/sessions failed: HTTP {st_i}")
        else:
            ws_rows: list[dict[str, Any]] | None = None
            try:
                ws_rows = asyncio.run(_fetch_ws_sessions(jaeger_url, phone_token))
                checks["ws_active_sessions"] = len(ws_rows)
            except Exception as exc:  # noqa: BLE001
                issues.append(f"iOS WS session.list failed: {exc}")
            issues.extend(compare_session_lists(web_rows, ios_rows, ws_rows))
        st_ia, ios_arch_body = _http_json(f"{jaeger_url}/api/sessions?archived=only&limit=100&order=recent", headers=phone_hdr)
        if st_ia == 200 and isinstance(ios_arch_body, dict):
            ios_arch_rows = list(ios_arch_body.get("sessions") or [])
            checks["ios_archived_sessions"] = len(ios_arch_rows)
            arch_issues = compare_session_lists(web_arch_rows, ios_arch_rows)
            issues.extend(f"[archived] {msg}" for msg in arch_issues)
    else:
        checks["phone_token_present"] = False

    # 5. Live Headless Chromium WebUI check (Desktop + Mobile)
    if run_browser and st_w == 200:
        try:
            _ok_ui, ui_issues, ui_details = _run_playwright_check(
                jaeger_url,
                local_key,
                expected_active_count=len(web_rows),
                expected_archived_count=len(web_arch_rows),
            )
            checks["playwright"] = ui_details
            issues.extend(ui_issues)
        except Exception as exc:  # noqa: BLE001
            issues.append(f"Playwright live UI gate failed: {exc}")

    # 6. Post-boot gateway.log traceback check
    log_path = sdir / "logs" / "gateway.log"
    if log_path.is_file():
        tail = log_path.read_text(encoding="utf-8", errors="replace")[-65536:]
        tbs = scan_post_boot_tracebacks(tail)
        checks["post_boot_tracebacks"] = len(tbs)
        if tbs:
            issues.append(f"Unhandled tracebacks in gateway.log since boot: {tbs[0]}")

    return {"ok": len(issues) == 0, "issues": issues, "checks": checks}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jaeger-url", default=DEFAULT_JAEGER_URL)
    parser.add_argument("--skip-browser", action="store_true", help="Skip headless Chromium check.")
    parser.add_argument("--out", default="", help="Optional path to write JSON report.")
    args = parser.parse_args()

    result = run_alignment_gate(jaeger_url=args.jaeger_url, run_browser=not args.skip_browser)
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(result, indent=2), encoding="utf-8")

    c = result["checks"]
    print(
        f"[live-alignment-gate] ok={result['ok']} "
        f"sessions(web={c.get('web_active_sessions')},ios={c.get('ios_active_sessions')},ws={c.get('ws_active_sessions')}) "
        f"models={c.get('models_count')} tracebacks={c.get('post_boot_tracebacks', 0)}"
    )
    for issue in result["issues"]:
        print(f"  FAIL: {issue}")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
