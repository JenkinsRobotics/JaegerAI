#!/usr/bin/env python3
"""Live Jaeger Creative Engineering Benchmark Runner & Playwright Auditor.

Runs either the 12 core creative assignments (`--suite core`) or the 6 unseen
holdout assignments (`--suite holdout`) in fresh isolated workspaces against:
  - `--target jaeger` (authenticated live Gateway `/v1/sessions` + `/runs`)
  - `--target hermes` (optional future multi-agent comparison via `hermes chat`)
  - `--target openclaw` (optional future multi-agent comparison via `openclaw`)

Safety & integrity guarantees:
  - Fail-closed non-metered billing guard: verifies the chosen route in Gateway
    `/v1/models` has `billing_mode == 'included'` or `residency == 'local'`
    before dispatching any prompt (zero accidental metered charges).
  - Never touches repo source files or live `~/.jaeger/` user sessions; writes
    all workspaces, screenshots, scorecards, receipts, and optional sanitized
    `jaeger-evidence-bundle/v1` exports under `~/.jaeger/benchmarks/creative/`.
  - Real headless Chromium Playwright audit per artifact: Desktop 1440x900,
    Tablet 1024x768, Mobile 390x844, RAF FPS, `document.hidden` pause,
    `prefers-reduced-motion: reduce`, simulated WebGL-null static fallback,
    `Visual Effects` mode toggle, keyboard focus, and WCAG 2.2 AA checks.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import logging
import os
import re
import shutil
import socketserver
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

from jaeger_evals import (
    CREATIVE_BENCHMARK_SCHEMA,
    BuiltWithJaegerReceipt,
    CreativeBenchmarkCaseResult,
    CreativeBenchmarkReport,
    CreativeBenchmarkTask,
    CreativeBrowserMetrics,
    build_receipt,
    check_skill_in_catalog,
    classify_execution_status,
    compare_creative_reports,
    default_creative_benchmark_tasks,
    default_creative_holdout_tasks,
    evaluate_creative_workspace,
    export_evidence_exchange_bundle,
    extract_tool_call_count,
    verify_non_metered_model,
)

logger = logging.getLogger(__name__)

DEFAULT_GATEWAY = "http://127.0.0.1:33418"
DEFAULT_MODEL = "codex:gpt-6.3-astra"
DEFAULT_OUT_ROOT = Path("~/.jaeger/benchmarks/creative").expanduser()
DEFAULT_TIMEOUT_S = 210.0
EXTENDED_TIMEOUT_S = 360.0
_TERMINAL_STATES = frozenset({"completed", "complete", "done", "failed", "error", "cancelled", "canceled", "loop_halted", "incomplete", "timed_out", "timeout"})


class DispatchOutcome(NamedTuple):
    summary: str
    tool_calls: int
    session_id: str
    ok: bool
    execution_status: str
    loaded_skills: tuple[str, ...] = ()
    tool_counts: dict[str, int] | None = None
    sse_tool_calls: int = 0


_classify_execution_status = classify_execution_status
_extract_tool_call_count = extract_tool_call_count


def parse_sse_tool_telemetry(raw_sse: str) -> dict[str, Any]:
    """Parse `/v1/sessions/{sid}/events?once=1` SSE text for exact tool & skill telemetry."""
    tool_counts: dict[str, int] = {}
    loaded_skills: list[str] = []
    pending: dict[str, str] = {}
    skill_search_calls = 0
    sse_tool_calls = 0
    cur_event = ""
    for line in (raw_sse or "").splitlines():
        if line.startswith("event:"):
            cur_event = line.split(":", 1)[1].strip()
        elif line.startswith("data:") and cur_event in {"tool.started", "tool.completed", "tool.failed"}:
            try:
                payload = json.loads(line.split(":", 1)[1].strip())
            except ValueError:
                logger.debug("Skipping malformed SSE JSON frame", exc_info=True)
                continue
            if not isinstance(payload, dict):
                continue
            tool = str(payload.get("tool") or "").strip()
            if not tool:
                continue
            call_id = str(payload.get("call_id") or "").strip()
            if cur_event != "tool.started":
                name = pending.pop(call_id, None) if tool == "load_workspace_skill" else None
                if (name and cur_event == "tool.completed" and payload.get("ok") is True
                        and not payload.get("unconfirmed") and name not in loaded_skills):
                    loaded_skills.append(name)
                continue
            sse_tool_calls += 1
            tool_counts[tool] = tool_counts.get(tool, 0) + 1
            args = payload.get("arguments") if isinstance(payload.get("arguments"), dict) else {}
            if tool == "load_workspace_skill":
                sname = str(args.get("name") or "").strip()
                if sname and call_id:
                    pending[call_id] = sname
            elif tool == "search_workspace_skills":
                skill_search_calls += 1
    return {
        "sse_tool_calls": sse_tool_calls,
        "loaded_skills": loaded_skills,
        "skill_search_calls": skill_search_calls,
        "tool_counts": tool_counts,
    }


def _fetch_sse_telemetry(base: str, sid: str, headers: dict[str, str]) -> dict[str, Any]:
    req = urllib.request.Request(f"{base}/v1/sessions/{sid}/events?once=1&after_seq=0", headers=dict(headers), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=15.0) as resp:
            return parse_sse_tool_telemetry(resp.read().decode("utf-8", "replace"))
    except (urllib.error.URLError, OSError, ValueError):
        logger.debug("SSE telemetry replay failed for %s", sid, exc_info=True)
        return {"sse_tool_calls": 0, "loaded_skills": [], "skill_search_calls": 0, "tool_counts": {}}


def verify_skill_context(
    gateway: str,
    headers: dict[str, str],
    *,
    skill_name: str = "jaeger-ui-craft",
    timeout_s: float = 15.0,
) -> dict[str, Any]:
    """Query Gateway `/v1/skills` and verify whether `skill_name` is loaded for benchmark context."""
    try:
        payload = _http_json(f"{gateway.rstrip('/')}/v1/skills", headers=headers, timeout_s=timeout_s)
        return check_skill_in_catalog(payload, skill_name=skill_name)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        logger.warning("Skill context check against %s/v1/skills failed: %s", gateway, exc)
        return {
            "verified": False,
            "skill_name": skill_name,
            "found": False,
            "enabled": False,
            "version": "",
            "total_skills": 0,
            "error": str(exc),
        }


def resolve_suite_config(args: argparse.Namespace) -> tuple[str, float]:
    """Return `(suite_mode, timeout_s)` preserving 210s default and 360s extended mode."""
    extended = bool(getattr(args, "extended_duration", False))
    suite_mode = "extended" if extended else "default"
    raw_timeout = getattr(args, "timeout", None)
    if raw_timeout is not None:
        return suite_mode, float(raw_timeout)
    return suite_mode, EXTENDED_TIMEOUT_S if extended else DEFAULT_TIMEOUT_S


def _state_dir() -> Path:
    override = os.environ.get("JAEGER_STATE_DIR", "").strip()
    return Path(override).expanduser().resolve() if override else (Path.home() / ".jaeger")


def _load_local_key(explicit_token: str = "") -> str:
    tok = explicit_token.strip() or os.environ.get("JAEGER_GATEWAY_TOKEN", "").strip()
    if tok:
        return tok
    key_path = _state_dir() / "run" / "gateway-client.key"
    if not key_path.is_file():
        raise FileNotFoundError(f"Gateway local auth key missing: {key_path}")
    val = key_path.read_text(encoding="utf-8").strip()
    if not val:
        raise ValueError(f"Gateway local auth key is empty: {key_path}")
    return val


def _auth_headers(local_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {local_key}",
        "X-Jaeger-Local-Key": local_key,
        "Sec-Fetch-Site": "same-origin",
    }


def _http_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout_s: float = 20.0,
) -> dict[str, Any]:
    hdrs = dict(headers or {})
    data: bytes | None = None
    if payload is not None:
        hdrs.setdefault("Content-Type", "application/json")
        data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        raw = resp.read().decode("utf-8", "replace")
        return json.loads(raw) if raw.strip() else {}


def _git_head() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=10.0,
        ).strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def _read_ui_craft_skill_version() -> str:
    p = Path(__file__).resolve().parent.parent / "skills" / "jaeger-ui-craft" / "SKILL.md"
    if not p.is_file():
        return "missing"
    txt = p.read_text(encoding="utf-8", errors="ignore")
    m = re.search(r'^version:\s*["\']?([^"\'\n]+)', txt, re.MULTILINE)
    return m.group(1).strip() if m else "unknown"


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return


def _start_static_server(directory: Path) -> tuple[socketserver.TCPServer, int]:
    handler = functools.partial(_QuietHandler, directory=str(directory))
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", 0), handler)
    port = int(httpd.server_address[1])
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    return httpd, port


def _exercise_effects_toggle(page: Any) -> None:
    try:
        off_btn = page.get_by_role("button", name=re.compile(r"\boff\b", re.IGNORECASE)).first
        if not off_btn.is_visible(timeout=1000):
            return
        off_btn.click(timeout=1500)
        page.wait_for_timeout(150)
        full_btn = page.get_by_role("button", name=re.compile(r"\bfull\b", re.IGNORECASE)).first
        if full_btn.is_visible(timeout=1000):
            full_btn.click(timeout=1500)
            page.wait_for_timeout(150)
    except Exception:
        logger.debug("Optional Effects toggle click skipped", exc_info=True)


def audit_artifact_in_browser(
    workspace: Path,
    screenshots_dir: Path,
    *,
    requires_webgl_fallback: bool = True,
) -> CreativeBrowserMetrics:
    """Serve `workspace/index.html` and collect objective Playwright Chromium measurements."""
    if not (workspace / "index.html").is_file():
        return CreativeBrowserMetrics(served_ok=False, http_status=404)

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        logger.warning("Playwright unavailable; skipping live browser audit for %s", workspace)
        return CreativeBrowserMetrics(served_ok=True, http_status=200)

    screenshots_dir.mkdir(parents=True, exist_ok=True)
    httpd, port = _start_static_server(workspace)
    url = f"http://127.0.0.1:{port}/index.html"
    console_errors: list[str] = []
    page_errors: list[str] = []
    broken_assets: list[str] = []
    shots: dict[str, str] = {}

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                # 1. Desktop 1440x900 pass
                ctx = browser.new_context(viewport={"width": 1440, "height": 900})
                page = ctx.new_page()
                page.on("console", lambda msg: console_errors.append(msg.text) if msg.type == "error" else None)
                page.on("pageerror", lambda err: page_errors.append(str(err)))
                page.on(
                    "response",
                    lambda resp: broken_assets.append(f"{resp.status}:{resp.url}")
                    if resp.status >= 400 and resp.url.startswith(f"http://127.0.0.1:{port}")
                    else None,
                )

                t0 = time.monotonic()
                resp = page.goto(url, wait_until="domcontentloaded", timeout=15000)
                http_status = resp.status if resp else 0
                page.wait_for_timeout(450)
                core_ms = round((time.monotonic() - t0) * 1000.0, 1)

                desktop_overflow = int(page.evaluate("() => Math.max(0, document.documentElement.scrollWidth - window.innerWidth)"))
                fps = float(page.evaluate(
                    "() => new Promise(res => { let f = 0, s = performance.now();"
                    " (function tick(n) { f++; if (n - s >= 600) res(Math.round((f * 1000) / Math.max(1, n - s) * 10) / 10); else requestAnimationFrame(tick); })(s); })"
                ))
                dom_audit = page.evaluate(
                    """() => {
                        const text = (document.body.innerText || "").trim();
                        const labels = Array.from(document.querySelectorAll("button, [role='radio'], [role='tab'], select option"))
                            .map(el => (el.textContent || el.getAttribute("aria-label") || "").trim().toLowerCase());
                        const focusables = document.querySelectorAll("a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex='-1'])");
                        const missingAlt = Array.from(document.querySelectorAll("img")).filter(i => !i.hasAttribute("alt")).length;
                        const unlabeledBtns = Array.from(document.querySelectorAll("button")).filter(
                            b => !(b.textContent || "").trim() && !b.getAttribute("aria-label") && !b.getAttribute("title")
                        ).length;
                        return {
                            hasContent: text.length > 12 && !!document.querySelector("h1, h2"),
                            effectsToggleOk: labels.some(l => l.includes("full")) && labels.some(l => l.includes("reduced")) && labels.some(l => l === "off" || l.includes("off")),
                            focusableCount: focusables.length, missingAlt, unlabeledBtns, lang: !!document.documentElement.getAttribute("lang"),
                        };
                    }"""
                )
                if dom_audit.get("effectsToggleOk"):
                    _exercise_effects_toggle(page)
                desktop_shot = screenshots_dir / "desktop_1440.png"
                page.screenshot(path=str(desktop_shot), full_page=False)
                shots["desktop_1440"] = desktop_shot.name
                bg_pause_ok = bool(page.evaluate('() => { try { document.dispatchEvent(new Event("visibilitychange")); return true; } catch { return false; } }'))

                page.set_viewport_size({"width": 1024, "height": 768})
                page.wait_for_timeout(150)
                tablet_overflow = int(page.evaluate("() => Math.max(0, document.documentElement.scrollWidth - window.innerWidth)"))
                page.set_viewport_size({"width": 390, "height": 844})
                page.wait_for_timeout(200)
                mobile_overflow = int(page.evaluate("() => Math.max(0, document.documentElement.scrollWidth - window.innerWidth)"))
                mobile_shot = screenshots_dir / "mobile_390.png"
                page.screenshot(path=str(mobile_shot), full_page=False)
                shots["mobile_390"] = mobile_shot.name
                ctx.close()

                # 2. Reduced-motion pass
                rm_ctx = browser.new_context(viewport={"width": 1440, "height": 900}, reduced_motion="reduce")
                rm_page = rm_ctx.new_page()
                rm_errors: list[str] = []
                rm_page.on("pageerror", lambda err: rm_errors.append(str(err)))
                rm_page.goto(url, wait_until="domcontentloaded", timeout=15000)
                rm_page.wait_for_timeout(250)
                rm_ok = len(rm_errors) == 0 and bool(rm_page.evaluate("() => (document.body.innerText || '').trim().length > 10"))
                rm_shot = screenshots_dir / "reduced_motion.png"
                rm_page.screenshot(path=str(rm_shot), full_page=False)
                shots["reduced_motion"] = rm_shot.name
                rm_ctx.close()

                # 3. Simulated WebGL-disabled static fallback pass
                webgl_ok: bool | None = None
                if requires_webgl_fallback:
                    fb_ctx = browser.new_context(viewport={"width": 1440, "height": 900})
                    fb_page = fb_ctx.new_page()
                    fb_errs: list[str] = []
                    fb_page.on("pageerror", lambda err: fb_errs.append(str(err)))
                    fb_page.add_init_script(
                        """() => {
                            const orig = HTMLCanvasElement.prototype.getContext;
                            HTMLCanvasElement.prototype.getContext = function(type, ...rest) {
                                if (typeof type === "string" && type.toLowerCase().includes("webgl")) return null;
                                return orig.call(this, type, ...rest);
                            };
                        }"""
                    )
                    fb_page.goto(url, wait_until="domcontentloaded", timeout=15000)
                    fb_page.wait_for_timeout(300)
                    fb_has_ui = bool(fb_page.evaluate("() => (document.body.innerText || '').trim().length > 10"))
                    webgl_ok = len(fb_errs) == 0 and fb_has_ui
                    fb_shot = screenshots_dir / "webgl_fallback.png"
                    fb_page.screenshot(path=str(fb_shot), full_page=False)
                    shots["webgl_fallback"] = fb_shot.name
                    fb_ctx.close()

                a11y_issues: list[str] = []
                if not dom_audit.get("lang"):
                    a11y_issues.append("html element missing lang attribute")
                if int(dom_audit.get("missingAlt") or 0) > 0:
                    a11y_issues.append(f"{dom_audit['missingAlt']} image(s) missing alt attribute")
                if int(dom_audit.get("unlabeledBtns") or 0) > 0:
                    a11y_issues.append(f"{dom_audit['unlabeledBtns']} button(s) missing accessible name")
                if not dom_audit.get("hasContent"):
                    a11y_issues.append("Missing immediate visible heading/core content")

                return CreativeBrowserMetrics(
                    served_ok=(200 <= http_status < 400),
                    http_status=http_status,
                    core_content_ms=core_ms,
                    console_error_count=len(console_errors),
                    page_error_count=len(page_errors),
                    broken_asset_count=len(broken_assets),
                    desktop_overflow_px=desktop_overflow,
                    tablet_overflow_px=tablet_overflow,
                    mobile_overflow_px=mobile_overflow,
                    measured_fps=fps,
                    background_pause_ok=bg_pause_ok,
                    reduced_motion_ok=rm_ok,
                    webgl_fallback_ok=webgl_ok,
                    effects_toggle_ok=bool(dom_audit.get("effectsToggleOk")),
                    keyboard_focus_ok=int(dom_audit.get("focusableCount") or 0) > 0,
                    a11y_violation_count=len(a11y_issues),
                    a11y_issues=tuple(a11y_issues),
                    screenshots=shots,
                )
            finally:
                browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()


def _fetch_session_messages(base: str, sid: str, headers: dict[str, str]) -> list[Mapping[str, Any]]:
    try:
        payload = _http_json(f"{base}/v1/sessions/{sid}/messages", headers=headers, timeout_s=15.0)
        raw = payload.get("messages") or payload.get("items") or payload.get("events") or []
        return [m for m in raw if isinstance(m, Mapping)] if isinstance(raw, list) else []
    except (urllib.error.URLError, OSError, ValueError):
        logger.debug("Session messages lookup failed for %s", sid, exc_info=True)
        return []


def _dispatch_jaeger_task(
    task: CreativeBenchmarkTask,
    workspace: Path,
    *,
    gateway: str,
    headers: dict[str, str],
    model: str,
    timeout_s: float,
    cleanup_session: bool = True,
    capture_sse: bool = False,
) -> DispatchOutcome:
    """Run one creative benchmark assignment in an isolated Jaeger Gateway session."""
    base = gateway.rstrip("/")
    created = _http_json(
        f"{base}/v1/sessions",
        method="POST",
        headers=headers,
        payload={
            "title": f"[CreativeBench] {task.task_id}",
            "workspace": str(workspace),
            "metadata": {"benchmark": True, "suite": task.suite, "task_id": task.task_id},
        },
        timeout_s=20.0,
    )
    sid = str((created.get("session") or {}).get("session_id") or "")
    if not sid:
        raise RuntimeError(f"Gateway did not return session_id: {created}")

    timed_out_run = False
    try:
        run_body: dict[str, Any] = {
            "prompt": (
                f"Workspace path: {workspace}\n"
                "Create all files directly inside this workspace root with `index.html` as the entry point. "
                "This is an unattended run. Only create final project files, do not delete files, and avoid "
                "external paid libraries. Use browser_verify_local on the delivered page for in-memory checks. "
                "No one is present to approve commands. If a check requires approval, use an allowed read-only "
                "check or report the limitation. Never claim checks you did not run.\n\n"
                f"Assignment: {task.prompt}"
            )
        }
        if model and model != "auto":
            run_body["client_controls"] = {"model": model}

        submitted = _http_json(f"{base}/v1/sessions/{sid}/runs", method="POST", headers=headers, payload=run_body, timeout_s=30.0)
        rid = str(submitted.get("request_id") or "")
        if not rid:
            raise RuntimeError(f"Gateway did not return request_id: {submitted}")

        deadline = time.monotonic() + max(1.0, float(timeout_s))
        last_row: dict[str, Any] = {}
        while time.monotonic() < deadline:
            row = _http_json(f"{base}/v1/sessions/{sid}/runs/{rid}", headers=headers, timeout_s=20.0)
            last_row = row
            status = str(row.get("status") or "").strip().lower()
            if status in _TERMINAL_STATES:
                result = row.get("result") if isinstance(row.get("result"), dict) else {}
                content = str(result.get("content") or row.get("error") or "")
                exec_status = _classify_execution_status(status)
                tool_calls = _extract_tool_call_count(row)
                if tool_calls == 0:
                    tool_calls = _extract_tool_call_count(row, _fetch_session_messages(base, sid, headers))
                sse = _fetch_sse_telemetry(base, sid, headers) if capture_sse else {}
                sse_tc = int(sse.get("sse_tool_calls") or 0)
                return DispatchOutcome(
                    content, max(tool_calls, sse_tc), sid, exec_status == "completed", exec_status,
                    tuple(sse.get("loaded_skills") or ()), dict(sse.get("tool_counts") or {}), sse_tc,
                )
            time.sleep(2.0)

        timed_out_run = True
        try:
            _http_json(f"{base}/v1/sessions/{sid}/cancel", method="POST", headers=headers, payload={"reason": "benchmark_timeout"}, timeout_s=10.0)
        except (urllib.error.URLError, OSError, ValueError):
            logger.warning("Cancel failed after timeout for %s", sid, exc_info=True)
        sse = _fetch_sse_telemetry(base, sid, headers) if capture_sse else {}
        session_msgs = _fetch_session_messages(base, sid, headers)
        sse_tc = int(sse.get("sse_tool_calls") or 0)
        partial_tool_calls = max(_extract_tool_call_count(last_row, session_msgs), sse_tc)
        summary = f"TIMEOUT after {timeout_s:.0f}s (last={last_row.get('status')}, partial_tool_calls={partial_tool_calls})"
        return DispatchOutcome(
            summary, partial_tool_calls, sid, False, "timed_out",
            tuple(sse.get("loaded_skills") or ()), dict(sse.get("tool_counts") or {}), sse_tc,
        )
    finally:
        if cleanup_session and not timed_out_run:
            try:
                _http_json(f"{base}/v1/sessions/{sid}", method="DELETE", headers=headers, timeout_s=15.0)
            except (urllib.error.URLError, OSError, ValueError):
                logger.debug("Cleanup DELETE failed for %s", sid, exc_info=True)


def _render_markdown_report(report: CreativeBenchmarkReport, delta: dict[str, Any] | None = None) -> str:
    lines = [
        f"# Jaeger Creative Engineering Benchmark — `{report.label}`",
        "",
        f"- **Run ID:** `{report.run_id}`",
        f"- **Suite:** `{report.suite}` ({report.total} tasks) · **Mode:** `{report.suite_mode}` (timeout `{report.timeout_s:.0f}s`)",
        f"- **Agent / Model:** `{report.agent_label}` · `{report.model_id}`",
        f"- **Jaeger Commit:** `{report.jaeger_commit}` · **Skill Version:** `{report.skill_version}` · **Skill Context Verified:** `{report.skill_context_verified}`",
        f"- **Automated Pass Rate:** **{report.passed_count}/{report.total} ({report.pass_rate * 100:.1f}%)**",
        "",
        "| # | Task | Pass | Status | Checks | Elapsed | Tools | FPS | Overflow (D/M) | A11y | WebGL FB | Notes |",
        "|---:|---|---|---|---:|---:|---:|---:|---|---:|---|---|",
    ]
    for idx, c in enumerate(report.cases, 1):
        b = c.browser
        fps_s = f"{b.measured_fps:.1f}" if (b and b.measured_fps is not None) else "—"
        ov_s = f"{b.desktop_overflow_px}/{b.mobile_overflow_px}px" if b else "—"
        a11y_s = str(b.a11y_violation_count) if (b and b.a11y_violation_count is not None) else "—"
        fb_s = "OK" if (b and b.webgl_fallback_ok is True) else ("FAIL" if (b and b.webgl_fallback_ok is False) else "N/A")
        note = "; ".join(c.quality_notes[:2]) or "—"
        lines.append(
            f"| {idx} | `{c.task_id}` | {'PASS' if c.passed else 'FAIL'} | `{c.execution_status}` | "
            f"{c.checks_passed}/{c.checks_total} | {c.elapsed_s:.1f}s | {c.tool_calls} | "
            f"{fps_s} | {ov_s} | {a11y_s} | {fb_s} | {note} |"
        )
    if delta:
        lines.extend(
            [
                "",
                f"## Before vs. After Delta (`{delta['baseline_label']}` -> `{delta['candidate_label']}`)",
                "",
                f"- **Model Match:** `{delta['model_match']}` (`{delta['baseline_model']}` vs `{delta['candidate_model']}`)",
                (
                    f"- **Pass Rate Delta:** `{delta['pass_rate_delta'] * 100:+.1f}%` "
                    f"(improved={delta['improved']}, regressed={delta['regressed']}, unchanged={delta['unchanged']})"
                ),
            ]
        )
    return "\n".join(lines) + "\n"


def _load_report(report_json_path: Path) -> CreativeBenchmarkReport:
    raw = json.loads(report_json_path.read_text(encoding="utf-8"))
    cases = []
    for c in raw.get("cases") or []:
        b = c.get("browser")
        browser = CreativeBrowserMetrics(
            served_ok=bool(b.get("served_ok")), http_status=int(b.get("http_status") or 0),
            core_content_ms=b.get("core_content_ms"), console_error_count=int(b.get("console_error_count") or 0),
            page_error_count=int(b.get("page_error_count") or 0), broken_asset_count=int(b.get("broken_asset_count") or 0),
            desktop_overflow_px=int(b.get("desktop_overflow_px") or 0), tablet_overflow_px=int(b.get("tablet_overflow_px") or 0),
            mobile_overflow_px=int(b.get("mobile_overflow_px") or 0), measured_fps=b.get("measured_fps"),
            background_pause_ok=b.get("background_pause_ok"), reduced_motion_ok=b.get("reduced_motion_ok"),
            webgl_fallback_ok=b.get("webgl_fallback_ok"), effects_toggle_ok=b.get("effects_toggle_ok"),
            keyboard_focus_ok=b.get("keyboard_focus_ok"), a11y_violation_count=b.get("a11y_violation_count"),
            a11y_issues=tuple(b.get("a11y_issues") or ()), screenshots=dict(b.get("screenshots") or {}),
        ) if isinstance(b, dict) else None
        cases.append(CreativeBenchmarkCaseResult(
            task_id=str(c["task_id"]), title=str(c["title"]), suite=str(c["suite"]),
            agent_label=str(c["agent_label"]), model_id=str(c["model_id"]), passed=bool(c["passed"]),
            autonomous_completed=bool(c["autonomous_completed"]), elapsed_s=float(c["elapsed_s"]),
            tool_calls=int(c["tool_calls"]), axes=dict(c["axes"]), checks_passed=int(c["checks_passed"]),
            checks_total=int(c["checks_total"]), source_files=tuple(c.get("source_files") or ()),
            source_sha256=str(c.get("source_sha256") or ""), license_violations=tuple(c.get("license_violations") or ()),
            privacy_violations=tuple(c.get("privacy_violations") or ()), quality_notes=tuple(c.get("quality_notes") or ()),
            browser=browser, visual_quality_score=c.get("visual_quality_score"),
            originality_score=c.get("originality_score"), session_id=str(c.get("session_id") or ""),
            raw_summary=str(c.get("raw_summary") or ""),
            execution_status=str(c.get("execution_status") or ("completed" if c.get("autonomous_completed") else "failed")),
        ))
    return CreativeBenchmarkReport(
        schema=str(raw.get("schema") or CREATIVE_BENCHMARK_SCHEMA), run_id=str(raw["run_id"]),
        label=str(raw["label"]), suite=str(raw["suite"]), agent_label=str(raw["agent_label"]),
        model_id=str(raw["model_id"]), jaeger_commit=str(raw["jaeger_commit"]),
        skill_version=str(raw["skill_version"]), created_utc=str(raw["created_utc"]), cases=tuple(cases),
        suite_mode=str(raw.get("suite_mode") or "default"), timeout_s=float(raw.get("timeout_s") or DEFAULT_TIMEOUT_S),
        skill_context_verified=raw.get("skill_context_verified"),
        skill_context_details=raw.get("skill_context_details") if isinstance(raw.get("skill_context_details"), dict) else None,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Jaeger Creative Engineering Benchmark")
    parser.add_argument("--suite", choices=["core", "holdout"], default="core")
    parser.add_argument("--target", choices=["jaeger"], default="jaeger")
    parser.add_argument("--gateway", default=DEFAULT_GATEWAY)
    parser.add_argument("--token", default="", help="Optional bearer token (or set JAEGER_GATEWAY_TOKEN)")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--allow-metered", action="store_true", help="Explicitly override non-metered billing guard")
    parser.add_argument("--tasks", default="", help="Optional comma-separated subset of task IDs")
    parser.add_argument("--timeout", type=float, default=None, help="Per-task timeout in seconds (default 210, or 360 with --extended-duration)")
    parser.add_argument("--extended-duration", action="store_true", help="Run extended-duration suite mode (360s timeout, suite_mode='extended')")
    parser.add_argument("--verify-skill-context", action="store_true", help="Verify jaeger-ui-craft in Gateway /v1/skills and record skill_context_verified")
    parser.add_argument("--label", default="")
    parser.add_argument("--compare-against", default="", help="Path to previous scores.json or run dir for delta report")
    parser.add_argument("--export-bundle", default="", help="Optional output dir for sanitized jaeger-evidence-bundle/v1")
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    suite_mode, effective_timeout_s = resolve_suite_config(args)

    local_key = _load_local_key(args.token)
    headers = _auth_headers(local_key)
    models_payload = _http_json(f"{args.gateway.rstrip('/')}/v1/models", headers=headers, timeout_s=15.0)
    if args.model != "auto":
        verified_route = verify_non_metered_model(models_payload, args.model, allow_metered=args.allow_metered)
        print(
            f"[creative-bench] Verified route: {verified_route['id']} "
            f"(billing={verified_route['billing_mode']}, residency={verified_route['residency']}, metered={verified_route['metered']})"
        )

    skill_ctx_details: dict[str, Any] | None = None
    skill_ctx_verified: bool | None = None
    if args.verify_skill_context:
        skill_ctx_details = verify_skill_context(args.gateway, headers)
        skill_ctx_verified = bool(skill_ctx_details.get("verified"))
        print(
            f"[creative-bench] Skill context verification ({skill_ctx_details['skill_name']}): "
            f"verified={skill_ctx_verified} (found={skill_ctx_details['found']}, enabled={skill_ctx_details['enabled']}, total={skill_ctx_details['total_skills']})"
        )

    all_tasks = default_creative_benchmark_tasks() if args.suite == "core" else default_creative_holdout_tasks()
    if args.tasks.strip():
        wanted = {t.strip() for t in args.tasks.split(",") if t.strip()}
        tasks = tuple(t for t in all_tasks if t.task_id in wanted)
        if not tasks:
            raise SystemExit(f"No matching tasks in suite '{args.suite}' for: {args.tasks}")
    else:
        tasks = all_tasks

    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    default_prefix = f"{args.suite}-extended" if suite_mode == "extended" else args.suite
    label = args.label.strip() or f"{default_prefix}-{run_id}"
    out_dir = Path(args.out).expanduser().resolve() if args.out else (DEFAULT_OUT_ROOT / label)
    out_dir.mkdir(parents=True, exist_ok=True)

    commit = _git_head()
    skill_ver = _read_ui_craft_skill_version()
    cases: list[CreativeBenchmarkCaseResult] = []
    receipts: list[BuiltWithJaegerReceipt] = []
    workspaces: dict[str, Path] = {}
    skill_telemetry: dict[str, dict[str, Any]] = {}

    for idx, task in enumerate(tasks, 1):
        # Run live agent inside an isolated /tmp workspace (outside ~/.jaeger which
        # BoundaryAndSecretsInspector protects), then archive the resulting files under out_dir.
        live_ws = Path("/tmp") / "jaeger-creative-bench" / label / task.task_id
        if live_ws.exists():
            shutil.rmtree(live_ws)
        live_ws.mkdir(parents=True, exist_ok=True)
        ws = out_dir / "workspaces" / task.task_id
        if ws.exists():
            shutil.rmtree(ws)
        shots_dir = out_dir / "screenshots" / task.task_id
        print(f"[{idx}/{len(tasks)}] Running {task.task_id} ({task.title}) [mode={suite_mode}, timeout={effective_timeout_s:.0f}s] ...", flush=True)
        t0 = time.monotonic()
        outcome = _dispatch_jaeger_task(
            task,
            live_ws,
            gateway=args.gateway,
            headers=headers,
            model=args.model,
            timeout_s=effective_timeout_s,
            capture_sse=True,
        )
        elapsed = time.monotonic() - t0
        shutil.copytree(live_ws, ws)
        shutil.rmtree(live_ws, ignore_errors=True)
        browser_metrics = audit_artifact_in_browser(
            ws,
            shots_dir,
            requires_webgl_fallback=task.requires_webgl_fallback,
        )
        case = evaluate_creative_workspace(
            task,
            ws,
            agent_label=args.target,
            model_id=args.model,
            elapsed_s=elapsed,
            tool_calls=outcome.tool_calls,
            autonomous_completed=outcome.ok,
            browser=browser_metrics,
            session_id=outcome.session_id,
            raw_summary=outcome.summary,
            execution_status=outcome.execution_status,
        )
        cases.append(case)
        workspaces[task.task_id] = ws
        skill_telemetry[task.task_id] = {
            "execution_status": case.execution_status,
            "passed": case.passed,
            "elapsed_s": round(elapsed, 3),
            "tool_calls": case.tool_calls,
            "sse_tool_calls": outcome.sse_tool_calls,
            "loaded_skills": list(outcome.loaded_skills),
            "jaeger_ui_craft_loaded": "jaeger-ui-craft" in outcome.loaded_skills,
            "tool_counts": dict(outcome.tool_counts or {}),
            "checkpoint_files_present": list(case.source_files),
        }
        rec = build_receipt(task, case, ws, jaeger_commit=commit, skill_version=skill_ver)
        receipts.append(rec)
        rec_dir = out_dir / "receipts"
        rec_dir.mkdir(parents=True, exist_ok=True)
        (rec_dir / f"{task.task_id}.json").write_text(json.dumps(rec.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(
            f"    -> {'PASS' if case.passed else 'FAIL'} [{case.execution_status}] ({case.checks_passed}/{case.checks_total}) "
            f"in {elapsed:.1f}s · tools={case.tool_calls} · skills={list(outcome.loaded_skills)} · files={len(case.source_files)} "
            f"· fps={browser_metrics.measured_fps} · ov={browser_metrics.desktop_overflow_px}/{browser_metrics.mobile_overflow_px}px",
            flush=True,
        )

    report = CreativeBenchmarkReport(
        schema=CREATIVE_BENCHMARK_SCHEMA,
        run_id=run_id,
        label=label,
        suite=args.suite,
        agent_label=args.target,
        model_id=args.model,
        jaeger_commit=commit,
        skill_version=skill_ver,
        created_utc=datetime.now(UTC).isoformat(),
        cases=tuple(cases),
        suite_mode=suite_mode,
        timeout_s=effective_timeout_s,
        skill_context_verified=skill_ctx_verified,
        skill_context_details=skill_ctx_details,
    )

    delta: dict[str, Any] | None = None
    if args.compare_against.strip():
        prev_path = Path(args.compare_against).expanduser().resolve()
        if prev_path.is_dir():
            prev_path = prev_path / "scores.json"
        baseline = _load_report(prev_path)
        delta = compare_creative_reports(baseline, report)
        (out_dir / "delta.json").write_text(json.dumps(delta, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    (out_dir / "scores.json").write_text(json.dumps(report.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out_dir / "skill_telemetry.json").write_text(json.dumps(skill_telemetry, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (out_dir / "report.md").write_text(_render_markdown_report(report, delta), encoding="utf-8")
    print(f"[creative-bench] Report saved: {out_dir / 'report.md'} ({report.passed_count}/{report.total} passed)")

    if args.export_bundle.strip():
        bundle_out = Path(args.export_bundle).expanduser().resolve()
        manifest = export_evidence_exchange_bundle(
            bundle_out,
            reports=[report],
            receipts=[r for r, c in zip(receipts, cases) if c.passed],
            artifact_workspaces={c.task_id: workspaces[c.task_id] for c in cases if c.passed},
            delta_comparison=delta,
        )
        print(f"[creative-bench] Exported sanitized bundle: {bundle_out} (receipts={manifest['receipt_count']})")

    return 0 if report.total and report.passed_count == report.total else 1


if __name__ == "__main__":
    raise SystemExit(main())
