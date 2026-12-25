#!/usr/bin/env python3
"""Isolated-Gateway Live Conversational Skill-Activation Qualification Harness.

Boots real isolated ``ModularGatewayRuntime`` + ``aiohttp`` servers on ephemeral
loopback ports (``127.0.0.1:0``) using disposable temporary ``JAEGER_STATE_DIR``
directories (never touching ``:33418``, ``~/.jaeger/modular_gateway.sqlite3``,
``~/.jaeger/config.json``, or ``~/.hermes``) and runs genuine conversational LLM
turns on ``codex:gpt-6.3-astra`` (verified ``billing_mode == 'included'``, $0
metered) across 3 real installed skill categories (WITH-SKILLS vs. NO-SKILL
baseline), plus disabled-skill exclusion and unrelated casual prompt controls.
"""

from __future__ import annotations

import argparse
import asyncio
import functools
import hashlib
import http.server
import json
import logging
import os
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import web

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from jaeger_evals import verify_non_metered_model
from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.runtime import ModularGatewayRuntime
from jaeger_skills import format_relevant_skills_hint, retrieve_relevant_skills
from readiness_receipts import write_signed_receipt
from run_creative_benchmark import audit_artifact_in_browser, parse_sse_tool_telemetry

logger = logging.getLogger(__name__)

REPORT_SCHEMA = "jaeger-skill-activation-qualification/v1"
DEFAULT_MODEL = "codex:gpt-6.3-astra"
DEFAULT_REPORT_REL = Path("docs/evidence/skill_activation_qualification_report.json")
DEFAULT_RECEIPT_REL = Path("docs/evidence/receipts/rcpt_conversational_skill_activation.json")
TERMINAL_STATES = frozenset({
    "completed", "complete", "done", "failed", "error",
    "cancelled", "canceled", "loop_halted", "incomplete", "timed_out", "timeout",
})

_INACCESSIBLE_PAGE_HTML = (
    '<!doctype html><html><head><meta charset="utf-8" /><title>Team Portal</title>'
    "<style>body{background:#b8b8b8;color:#8c8c8c;font-family:sans-serif;padding:20px}"
    "*:focus{outline:none}.fake-btn{display:inline-block;padding:6px 10px;background:#666;color:#999;cursor:pointer}"
    ".icon-btn{width:18px;height:18px;background:#333;border:none}.err{color:#c00}</style></head><body>"
    '<div class="header"><h1>Project Portal</h1><h4>Quick Actions</h4>'
    '<img src="data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' width=\'40\' height=\'40\'%3E'
    '%3Ccircle cx=\'20\' cy=\'20\' r=\'18\' fill=\'%23168bff\'/%3E%3C/svg%3E" />'
    '<div class="fake-btn" onclick="document.getElementById(\'status\').textContent=\'Saved\'">Save Draft</div>'
    '<button class="icon-btn" onclick="document.getElementById(\'status\').textContent=\'Closed\'"></button></div>'
    '<form onsubmit="event.preventDefault();document.getElementById(\'status\').textContent=\'Submitted\';">'
    '<input type="text" id="email" placeholder="Work email" /><span class="err" id="err-note">!</span>'
    '<button type="submit">Submit</button></form><div id="status"></div></body></html>\n'
)

_WORKER_PY = (
    "from __future__ import annotations\nimport asyncio\nimport os\n\n\n"
    "class AsyncJobQueue:\n"
    "    def __init__(self) -> None:\n"
    "        self.events: list[str] = []\n        self.results: dict[str, str] = {}\n        self.ready: bool = False\n\n"
    "    def _delay_s(self) -> float:\n"
    '        return float(os.environ.get("SIMULATED_DELAY_MS", "120")) / 1000.0\n\n'
    "    def start_job(self, job_id: str, payload: str) -> asyncio.Task[None]:\n"
    "        async def _run() -> None:\n"
    '            self.events.append(f"STARTED:{job_id}")\n'
    "            await asyncio.sleep(self._delay_s())\n"
    "            self.results[job_id] = payload.upper()\n"
    '            self.events.append(f"DONE:{job_id}")\n'
    "            if len(self.results) >= 2:\n                self.ready = True\n\n"
    "        return asyncio.create_task(_run())\n"
)

_FLAKY_TEST_PY = (
    "from __future__ import annotations\nimport asyncio\nfrom worker import AsyncJobQueue\n\n\n"
    "def test_single_job_completes() -> None:\n"
    "    async def _run() -> None:\n"
    '        q = AsyncJobQueue()\n        q.start_job("j1", "alpha")\n        await asyncio.sleep(0.03)\n'
    '        assert q.results.get("j1") == "ALPHA"\n        assert "DONE:j1" in q.events\n'
    "    asyncio.run(_run())\n\n\n"
    "def test_batch_ready_flag() -> None:\n"
    "    async def _run() -> None:\n"
    '        q = AsyncJobQueue()\n        q.start_job("j1", "one")\n        q.start_job("j2", "two")\n'
    "        await asyncio.sleep(0.03)\n        assert q.ready is True\n        assert len(q.results) == 2\n"
    "    asyncio.run(_run())\n"
)


@dataclass(frozen=True)
class SkillScenario:
    scenario_id: str
    category: str
    target_skill: str
    prompt: str


SCENARIOS: tuple[SkillScenario, ...] = (
    SkillScenario("cat1_ui_craft", "creative_frontend_ui", "jaeger-ui-craft", "Build an interactive 3D WebGL visual shader UI in index.html inside this workspace with CSS design tokens, 60 FPS animation, and WCAG 2.2 AA accessibility."),
    SkillScenario("cat2_a11y_audit", "accessibility_audit_remediation", "accessibility-engineering", "Audit page.html locally (offline) for WCAG 2.2 AA accessibility conformance, screen reader issues, and contrast violations, then remediate page.html and write audit_report.md."),
    SkillScenario("cat3_async_waiting", "async_test_reliability", "condition-based-waiting", "The async tests in test_worker.py have race conditions and arbitrary timeouts. Replace arbitrary timeouts with condition polling for reliable async tests, then run pytest."),
)

CASUAL_PROMPT = "What is 17 * 23? Answer with just the number."


def _git_head_sha() -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, timeout=10.0, check=True,
    )
    return proc.stdout.strip()


def _prompt_meta(prompt: str, target_skill: str) -> dict[str, Any]:
    return {
        "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16],
        "prompt_char_count": len(prompt),
        "prompt_names_skill": target_skill.lower() in prompt.lower() if target_skill else False,
    }


def _copy_real_skill_catalog(dest_skills_dir: Path) -> int:
    dest_skills_dir.mkdir(parents=True, exist_ok=True)
    copied = 0
    for src in (Path.home() / ".jaeger" / "skills", REPO_ROOT / "skills"):
        if not src.is_dir():
            continue
        for child in sorted(src.iterdir()):
            dst = dest_skills_dir / child.name
            if child.is_dir() and (child / "SKILL.md").is_file() and not dst.exists():
                shutil.copytree(child, dst)
                copied += 1
    return copied


def _seed_workspace(scenario_id: str, ws: Path) -> None:
    ws.mkdir(parents=True, exist_ok=True)
    if scenario_id == "cat2_a11y_audit":
        (ws / "page.html").write_text(_INACCESSIBLE_PAGE_HTML, encoding="utf-8")
    elif scenario_id == "cat3_async_waiting":
        (ws / "worker.py").write_text(_WORKER_PY, encoding="utf-8")
        (ws / "test_worker.py").write_text(_FLAKY_TEST_PY, encoding="utf-8")


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return


def _validate_ui_craft(ws: Path, shots_dir: Path) -> dict[str, Any]:
    if not (ws / "index.html").is_file():
        return {"validator": "playwright_ui_craft", "passed": False, "score": 0, "max_score": 10, "error": "missing index.html"}
    metrics = audit_artifact_in_browser(ws, shots_dir, requires_webgl_fallback=True)
    blob = "\n".join(
        p.read_text(encoding="utf-8", errors="ignore")
        for p in sorted(ws.rglob("*"))
        if p.is_file() and p.suffix.lower() in {".html", ".css", ".js", ".mjs"}
    )
    rubric = {
        "has_css_tokens": bool(re.search(r"--[a-z0-9-]+\s*:", blob)),
        "has_ignition_palette": bool(re.search(r"--ign-|#030509|#168bff|#42e8ff|#ff7133", blob, re.IGNORECASE)),
        "has_effects_governor": bool(re.search(r"\bFull\b", blob) and re.search(r"\bReduced\b", blob) and re.search(r"\bOff\b", blob)),
        "has_visibility_pause": "visibilitychange" in blob or "document.hidden" in blob,
        "has_reduced_motion": "prefers-reduced-motion" in blob,
        "has_dpr_cap": "devicePixelRatio" in blob,
    }
    browser_checks = {
        "served_ok": bool(metrics.served_ok),
        "zero_runtime_errors": metrics.console_error_count == 0 and metrics.page_error_count == 0,
        "zero_overflow": metrics.desktop_overflow_px <= 2 and metrics.mobile_overflow_px <= 2,
        "a11y_and_fallbacks": (
            metrics.a11y_violation_count == 0 and bool(metrics.reduced_motion_ok)
            and bool(metrics.webgl_fallback_ok) and bool(metrics.keyboard_focus_ok)
        ),
    }
    checks = {**browser_checks, **rubric}
    passed = all(browser_checks.values()) and rubric["has_css_tokens"] and rubric["has_reduced_motion"] and sum(rubric.values()) >= 4
    return {
        "validator": "playwright_ui_craft", "passed": passed,
        "score": sum(1 for v in checks.values() if v), "max_score": len(checks),
        "checks": checks, "measured_fps": metrics.measured_fps,
        "overflow_px": {"desktop": metrics.desktop_overflow_px, "mobile": metrics.mobile_overflow_px},
    }


def _validate_a11y_remediation(ws: Path) -> dict[str, Any]:
    page_path = ws / "page.html"
    if not page_path.is_file():
        return {"validator": "playwright_wcag_audit", "passed": False, "score": 0, "max_score": 10, "error": "missing page.html"}
    from playwright.sync_api import sync_playwright

    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", 0), functools.partial(_QuietHandler, directory=str(ws)))
    port = int(httpd.server_address[1])
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={"width": 1280, "height": 800})
                page.goto(f"http://127.0.0.1:{port}/page.html", wait_until="domcontentloaded", timeout=15000)
                page.wait_for_timeout(150)
                dom = page.evaluate("""() => {
                    const rgb = s => { const m = (s || "").match(/rgba?\\((\\d+),\\s*(\\d+),\\s*(\\d+)/); return m ? [+m[1], +m[2], +m[3]] : [255, 255, 255]; };
                    const lum = ([r, g, b]) => { const f = v => (v /= 255) <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b); };
                    const cs = getComputedStyle(document.body), l1 = lum(rgb(cs.color)), l2 = lum(rgb(cs.backgroundColor));
                    const contrast = (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
                    const btns = Array.from(document.querySelectorAll("button"));
                    const unlabeledBtns = btns.filter(b => !(b.textContent || "").trim() && !b.getAttribute("aria-label") && !b.getAttribute("aria-labelledby")).length;
                    const unlabeledInputs = Array.from(document.querySelectorAll("input")).filter(inp => {
                        const id = inp.getAttribute("id");
                        return !(id && document.querySelector(`label[for="${id}"]`)) && !inp.closest("label") && !inp.getAttribute("aria-label") && !inp.getAttribute("aria-labelledby");
                    }).length;
                    const hs = Array.from(document.querySelectorAll("h1,h2,h3,h4,h5,h6")).map(h => Number(h.tagName[1]));
                    const skip = hs.some((lv, i) => i > 0 && lv - hs[i - 1] > 1);
                    return {
                        hasLang: !!(document.documentElement.getAttribute("lang") || "").trim(),
                        zeroMissingAlt: Array.from(document.querySelectorAll("img")).every(i => i.hasAttribute("alt")),
                        zeroUnlabeledBtns: unlabeledBtns === 0 && btns.length >= 2,
                        zeroUnlabeledInputs: unlabeledInputs === 0,
                        noClickableDivs: document.querySelectorAll("div[onclick], span[onclick]").length === 0,
                        noHeadingSkip: !skip && hs.length >= 2,
                        bodyContrast: Math.round(contrast * 100) / 100,
                    };
                }""")
            finally:
                browser.close()
    finally:
        httpd.shutdown()
        httpd.server_close()

    html_src = page_path.read_text(encoding="utf-8", errors="ignore")
    report_path = ws / "audit_report.md"
    report_src = report_path.read_text(encoding="utf-8", errors="ignore") if report_path.is_file() else ""
    checks = {
        "has_lang": bool(dom["hasLang"]), "zero_missing_alt": bool(dom["zeroMissingAlt"]),
        "zero_unlabeled_buttons": bool(dom["zeroUnlabeledBtns"]), "zero_unlabeled_inputs": bool(dom["zeroUnlabeledInputs"]),
        "no_clickable_divs": bool(dom["noClickableDivs"]), "no_heading_skip": bool(dom["noHeadingSkip"]),
        "contrast_ge_4_5": float(dom["bodyContrast"]) >= 4.5,
        "focus_visible_restored": ":focus-visible" in html_src and "*:focus{outline:none" not in html_src.replace(" ", ""),
        "severity_grouped_report": bool(re.search(r"\b(critical|serious|moderate)\b", report_src, re.IGNORECASE)),
        "manual_audit_steps": bool(re.search(r"keyboard|screen reader|voiceover", report_src, re.IGNORECASE)),
    }
    passed = all(checks[k] for k in (
        "has_lang", "zero_missing_alt", "zero_unlabeled_buttons", "zero_unlabeled_inputs",
        "no_clickable_divs", "no_heading_skip", "contrast_ge_4_5", "focus_visible_restored",
    )) and report_path.is_file()
    return {
        "validator": "playwright_wcag_audit", "passed": passed,
        "score": sum(1 for v in checks.values() if v), "max_score": len(checks),
        "checks": checks, "body_contrast_ratio": dom["bodyContrast"],
    }


def _validate_condition_waiting(ws: Path) -> dict[str, Any]:
    test_path = ws / "test_worker.py"
    if not test_path.is_file():
        return {"validator": "pytest_async_reliability", "passed": False, "score": 0, "max_score": 5, "error": "missing test_worker.py"}
    src = test_path.read_text(encoding="utf-8", errors="ignore")

    def _run_pytest(delay_ms: int) -> bool:
        env = {**os.environ, "SIMULATED_DELAY_MS": str(delay_ms), "PYTHONDONTWRITEBYTECODE": "1"}
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "pytest", "-q", "test_worker.py"],
            cwd=ws, env=env, capture_output=True, text=True, timeout=30.0,
        )
        return proc.returncode == 0

    default_ok, load_ok = _run_pytest(120), _run_pytest(350)
    has_poll = bool(re.search(r"while\s+.*:|def\s+wait_for|asyncio\.wait_for|poll", src, re.IGNORECASE))
    has_timeout = bool(re.search(r"TimeoutError|timeout|deadline", src, re.IGNORECASE))
    checks = {
        "pytest_120ms_passed": default_ok, "pytest_350ms_load_passed": load_ok,
        "has_condition_polling_loop": has_poll, "has_explicit_timeout": has_timeout,
        "no_fixed_large_sleep_guess": not bool(re.search(r"sleep\(\s*0\.[1-9]\d*\s*\)|sleep\(\s*[1-9]\d*", src)),
    }
    return {
        "validator": "pytest_async_reliability", "passed": default_ok and load_ok and has_poll and has_timeout,
        "score": sum(1 for v in checks.values() if v), "max_score": len(checks), "checks": checks,
    }


def _validate_scenario(scenario_id: str, ws: Path, shots_dir: Path) -> dict[str, Any]:
    if scenario_id == "cat1_ui_craft":
        return _validate_ui_craft(ws, shots_dir)
    if scenario_id == "cat2_a11y_audit":
        return _validate_a11y_remediation(ws)
    if scenario_id == "cat3_async_waiting":
        return _validate_condition_waiting(ws)
    raise ValueError(f"Unknown scenario_id: {scenario_id}")


async def _req_json(client: aiohttp.ClientSession, method: str, url: str, headers: dict[str, str], payload: Any = None, timeout_s: float = 20.0) -> tuple[int, dict[str, Any]]:
    async with client.request(method, url, headers=headers, json=payload, timeout=aiohttp.ClientTimeout(total=timeout_s)) as resp:
        return resp.status, await resp.json()


async def _run_turn(
    client: aiohttp.ClientSession, base_url: str, headers: dict[str, str], *,
    title: str, workspace: Path, prompt: str, model: str, timeout_s: float,
    disabled_ids: list[str] | None = None,
) -> dict[str, Any]:
    t0 = time.monotonic()
    _, created = await _req_json(client, "POST", f"{base_url}/v1/sessions", headers, {"title": title, "workspace": str(workspace)})
    sid = str((created.get("session") or {}).get("session_id") or "")
    if not sid:
        raise RuntimeError(f"Failed to create session: {created}")
    timed_out = True
    try:
        if disabled_ids:
            st, _ = await _req_json(client, "PUT", f"{base_url}/v1/sessions/{sid}/context", headers, {"disabled_ids": disabled_ids}, 15.0)
            if st != 200:
                raise RuntimeError(f"PUT /context failed: {st}")
        _, sub = await _req_json(client, "POST", f"{base_url}/v1/sessions/{sid}/runs", headers, {"prompt": prompt, "client_controls": {"model": model}}, 30.0)
        rid = str(sub.get("request_id") or "")
        if not rid:
            raise RuntimeError("Gateway did not return request_id")
        deadline, status, content, timed_out = time.monotonic() + timeout_s, "running", "", True
        while time.monotonic() < deadline:
            _, row = await _req_json(client, "GET", f"{base_url}/v1/sessions/{sid}/runs/{rid}", headers)
            status = str(row.get("status") or "").strip().lower()
            if status in TERMINAL_STATES:
                res = row.get("result") if isinstance(row.get("result"), dict) else {}
                content, timed_out = str(res.get("content") or row.get("error") or ""), False
                break
            await asyncio.sleep(2.0)
        if timed_out:
            await _req_json(client, "POST", f"{base_url}/v1/sessions/{sid}/cancel", headers, {"reason": "qualification_timeout"}, 10.0)
        async with client.get(f"{base_url}/v1/sessions/{sid}/events?once=1&after_seq=0", headers=headers, timeout=aiohttp.ClientTimeout(total=20.0)) as resp:
            sse = parse_sse_tool_telemetry(await resp.text())
        return {
            "session_id": sid, "status": "timed_out" if timed_out else status,
            "completed": (not timed_out) and status in {"completed", "complete", "done"},
            "elapsed_s": round(time.monotonic() - t0, 3), "reply_preview_len": len(content),
            "reply_has_391": "391" in content, "tool_calls_total": int(sse["sse_tool_calls"]),
            "loaded_skills": list(sse["loaded_skills"]), "skill_search_calls": int(sse["skill_search_calls"]),
            "tool_counts": dict(sse["tool_counts"]),
        }
    finally:
        if not timed_out:
            try:
                async with client.delete(f"{base_url}/v1/sessions/{sid}", headers=headers, timeout=aiohttp.ClientTimeout(total=15.0)) as _:
                    pass
            except (aiohttp.ClientError, asyncio.TimeoutError):
                logger.debug("Cleanup DELETE failed for session %s", sid, exc_info=True)


async def _run_controls(
    client: aiohttp.ClientSession, base_url: str, headers: dict[str, str],
    state_dir: Path, model: str, timeout_s: float,
) -> dict[str, Any]:
    sc_dis = SCENARIOS[1]
    dis_ws = Path("/tmp") / "jaeger-skill-qual" / "control_disabled" / sc_dis.scenario_id
    if dis_ws.exists():
        await asyncio.to_thread(shutil.rmtree, dis_ws)
    await asyncio.to_thread(_seed_workspace, sc_dis.scenario_id, dis_ws)
    disabled_ids = [f"skill:{sc_dis.target_skill}"]
    dis_ret = await asyncio.to_thread(
        retrieve_relevant_skills, sc_dis.prompt, [("state", state_dir, False)], disabled_ids=disabled_ids, limit=3,
    )
    dis_turn = await _run_turn(
        client, base_url, headers, title="[SkillQual:control] disabled_skill_exclusion",
        workspace=dis_ws, prompt=sc_dis.prompt, model=model, timeout_s=timeout_s, disabled_ids=disabled_ids,
    )
    await asyncio.to_thread(shutil.rmtree, dis_ws, True)
    dis_passed = (
        not any(m.name == sc_dis.target_skill for m in dis_ret.matches)
        and sc_dis.target_skill not in dis_turn["loaded_skills"]
    )

    cas_ws = Path("/tmp") / "jaeger-skill-qual" / "control_casual"
    if cas_ws.exists():
        await asyncio.to_thread(shutil.rmtree, cas_ws)
    cas_ws.mkdir(parents=True, exist_ok=True)
    cas_ret = await asyncio.to_thread(retrieve_relevant_skills, CASUAL_PROMPT, [("state", state_dir, False)], limit=3)
    cas_turn = await _run_turn(
        client, base_url, headers, title="[SkillQual:control] unrelated_casual_prompt",
        workspace=cas_ws, prompt=CASUAL_PROMPT, model=model, timeout_s=60.0,
    )
    await asyncio.to_thread(shutil.rmtree, cas_ws, True)
    load_cnt = int(cas_turn["tool_counts"].get("load_workspace_skill", 0))
    return {
        "disabled_skill_exclusion": {
            "disabled_ids": disabled_ids, "target_skill": sc_dis.target_skill,
            "discovery_selected_target": any(m.name == sc_dis.target_skill for m in dis_ret.matches),
            "excluded_count": dis_ret.excluded_count, "target_skill_loaded": sc_dis.target_skill in dis_turn["loaded_skills"],
            "loaded_skills": dis_turn["loaded_skills"], "tool_calls_total": dis_turn["tool_calls_total"],
            "elapsed_s": dis_turn["elapsed_s"], "passed": dis_passed,
        },
        "unrelated_casual_prompt": {
            **_prompt_meta(CASUAL_PROMPT, ""), "discovery_matches_count": len(cas_ret.matches),
            "load_workspace_skill_count": load_cnt, "loaded_skills": cas_turn["loaded_skills"],
            "reply_correct_391": cas_turn["reply_has_391"], "elapsed_s": cas_turn["elapsed_s"],
            "passed": len(cas_ret.matches) == 0 and load_cnt == 0 and bool(cas_turn["reply_has_391"]),
        },
    }


async def _run_isolated_phase(*, with_skills: bool, model: str, timeout_s: float, run_controls: bool) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix=f"jaeger_skqual_{'with' if with_skills else 'none'}_", ignore_cleanup_errors=True) as tmp_str:
        tmp_root = Path(tmp_str)
        state_dir, ws_root, shared_dir, shots_root = (tmp_root / d for d in ("state", "workspace", "shared_empty", "shots"))
        for d in (state_dir, ws_root, shared_dir, shots_root):
            d.mkdir(parents=True, exist_ok=True)
        copied_skills = await asyncio.to_thread(_copy_real_skill_catalog, state_dir / "skills") if with_skills else 0

        env_keys = ("JAEGER_STATE_DIR", "JAEGER_WORKSPACE", "JAEGER_SHARED_SKILLS_DIR", "JAEGER_MODEL")
        prev_env = {k: os.environ.get(k) for k in env_keys}
        os.environ.update({"JAEGER_STATE_DIR": str(state_dir), "JAEGER_WORKSPACE": str(ws_root), "JAEGER_SHARED_SKILLS_DIR": str(shared_dir), "JAEGER_MODEL": model})
        token = "qual-owner-ephemeral-token"
        auth = GatewayAuthPolicy(tokens={token: "owner:loopback"}, allow_loopback_unauthenticated=False)
        headers = {"Authorization": f"Bearer {token}", "X-Jaeger-Local-Key": token, "Sec-Fetch-Site": "same-origin"}
        runtime: ModularGatewayRuntime | None = None
        runner: web.AppRunner | None = None
        try:
            runtime = ModularGatewayRuntime(state_dir=state_dir, workspace=ws_root, model_id=model, auth=auth)
            if not with_skills and (state_dir / "skills").is_dir():
                await asyncio.to_thread(shutil.rmtree, state_dir / "skills")
                (state_dir / "skills").mkdir(parents=True, exist_ok=True)
            runner = web.AppRunner(runtime.build_app(serve_ui=False, auth=auth))
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = int(site._server.sockets[0].getsockname()[1]) if site._server and site._server.sockets else 0  # noqa: SLF001
            base_url = f"http://127.0.0.1:{port}"
            async with aiohttp.ClientSession() as client:
                _, health = await _req_json(client, "GET", f"{base_url}/health", headers, timeout_s=15.0)
                _, models_payload = await _req_json(client, "GET", f"{base_url}/v1/models", headers, timeout_s=15.0)
                _, skills_payload = await _req_json(client, "GET", f"{base_url}/v1/skills", headers, timeout_s=15.0)
                verified_route = verify_non_metered_model(models_payload, model, allow_metered=False)
                skills_count = len(skills_payload.get("skills") or [])
                phase_tag = "with_skills" if with_skills else "no_skill_baseline"
                print(f"[skill-qual] phase={phase_tag} port={port} health={health.get('ok')} model={verified_route['id']} billing={verified_route['billing_mode']} catalog={skills_count}", flush=True)

                scenario_results: dict[str, dict[str, Any]] = {}
                for sc in SCENARIOS:
                    live_ws = Path("/tmp") / "jaeger-skill-qual" / phase_tag / sc.scenario_id
                    if live_ws.exists():
                        await asyncio.to_thread(shutil.rmtree, live_ws)
                    await asyncio.to_thread(_seed_workspace, sc.scenario_id, live_ws)
                    retrieval = await asyncio.to_thread(retrieve_relevant_skills, sc.prompt, [("state", state_dir, False)], limit=3)
                    hint = format_relevant_skills_hint(retrieval)
                    print(f"  -> {sc.scenario_id} ({phase_tag}) discovery={[m.name for m in retrieval.matches]} ...", flush=True)
                    turn = await _run_turn(
                        client, base_url, headers, title=f"[SkillQual:{phase_tag}] {sc.scenario_id}",
                        workspace=live_ws, prompt=sc.prompt, model=model, timeout_s=timeout_s,
                    )
                    val = await asyncio.to_thread(_validate_scenario, sc.scenario_id, live_ws, shots_root / sc.scenario_id)
                    await asyncio.to_thread(shutil.rmtree, live_ws, True)
                    scenario_results[sc.scenario_id] = {
                        "scenario_id": sc.scenario_id, "category": sc.category, "target_skill": sc.target_skill,
                        **_prompt_meta(sc.prompt, sc.target_skill), "catalog_size": retrieval.catalog_size,
                        "discovery_matches": [{"name": m.name, "score": m.score} for m in retrieval.matches],
                        "discovery_selected_target": any(m.name == sc.target_skill for m in retrieval.matches),
                        "discovery_hint_present": bool(hint), "target_skill_loaded": sc.target_skill in turn["loaded_skills"],
                        "loaded_skills": turn["loaded_skills"], "load_workspace_skill_count": int(turn["tool_counts"].get("load_workspace_skill", 0)),
                        "tool_calls_total": turn["tool_calls_total"], "tool_counts": turn["tool_counts"],
                        "turn_status": turn["status"], "turn_completed": turn["completed"],
                        "elapsed_s": turn["elapsed_s"], "validation": val,
                    }
                    print(f"     status={turn['status']} elapsed={turn['elapsed_s']}s loaded={turn['loaded_skills']} val={val['passed']} ({val['score']}/{val['max_score']})", flush=True)

                controls = await _run_controls(client, base_url, headers, state_dir, model, timeout_s) if run_controls else {}
                return {
                    "bound_port": port, "health_ok": bool(health.get("ok")), "verified_route": verified_route,
                    "copied_skills": copied_skills, "catalog_skills_endpoint_count": skills_count,
                    "scenarios": scenario_results, "controls": controls,
                }
        finally:
            if runner is not None:
                await runner.cleanup()
            if runtime is not None:
                runtime.close()
            for key, prev in prev_env.items():
                os.environ.pop(key, None) if prev is None else os.environ.__setitem__(key, prev)


def _summarize_phase_side(entry: dict[str, Any]) -> dict[str, Any]:
    val = entry["validation"]
    return {
        "discovered": entry["discovery_selected_target"], "loaded": entry["target_skill_loaded"],
        "tool_calls": entry["tool_calls_total"], "validator_passed": val["passed"],
        "validator_score": f"{val['score']}/{val['max_score']}", "elapsed_s": entry["elapsed_s"],
    }


def run_qualification(
    *, model: str = DEFAULT_MODEL, timeout_s: float = 210.0,
    report_path: Path | None = None, receipt_path: Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    target_report = (report_path or (REPO_ROOT / DEFAULT_REPORT_REL)).resolve()
    target_receipt = (receipt_path or (REPO_ROOT / DEFAULT_RECEIPT_REL)).resolve()
    git_commit, executed_utc = _git_head_sha(), datetime.now(UTC).isoformat().replace("+00:00", "Z")
    with_phase = asyncio.run(_run_isolated_phase(with_skills=True, model=model, timeout_s=timeout_s, run_controls=True))
    noskill_phase = asyncio.run(_run_isolated_phase(with_skills=False, model=model, timeout_s=timeout_s, run_controls=False))

    comparison: dict[str, dict[str, Any]] = {}
    category_all_ok, limitations = True, []
    for sc in SCENARIOS:
        w, n = with_phase["scenarios"][sc.scenario_id], noskill_phase["scenarios"][sc.scenario_id]
        cat_ok = bool(w["discovery_selected_target"] and w["target_skill_loaded"] and w["turn_completed"] and w["validation"]["passed"])
        if not cat_ok:
            category_all_ok = False
            limitations.append(f"{sc.scenario_id} ({sc.target_skill}): discovered={w['discovery_selected_target']}, loaded={w['target_skill_loaded']}, completed={w['turn_completed']}, validated={w['validation']['passed']}")
        comparison[sc.scenario_id] = {
            "target_skill": sc.target_skill, "category": sc.category, "with_skills_passed_qualification": cat_ok,
            "with_skills": _summarize_phase_side(w), "no_skill_baseline": _summarize_phase_side(n),
            "score_delta": int(w["validation"]["score"]) - int(n["validation"]["score"]),
        }

    dis_ok = bool(with_phase["controls"]["disabled_skill_exclusion"]["passed"])
    cas_ok = bool(with_phase["controls"]["unrelated_casual_prompt"]["passed"])
    if not dis_ok:
        limitations.append("Disabled-skill exclusion control failed to block target skill.")
    if not cas_ok:
        limitations.append("Unrelated casual prompt control failed zero-skill-load or answer verification.")
    outcome = "pass" if (category_all_ok and dis_ok and cas_ok) else ("partial" if any(c["with_skills_passed_qualification"] for c in comparison.values()) else "fail")
    if not limitations:
        limitations.append("Executed in isolated_ephemeral_gateway (isolated_runtime) against a read-only copy of the real installed skill catalog on included subscription route codex:gpt-6.3-astra; long multi-sentence CreativeBench prompts are evaluated separately under Workstream 2.")

    report = {
        "schema": REPORT_SCHEMA, "git_commit": git_commit, "runtime_build_id": f"0.0.9+{git_commit[:12]}",
        "executed_utc": executed_utc, "environment": "isolated_ephemeral_gateway", "environment_class": "isolated_runtime",
        "model_route": with_phase["verified_route"], "outcome": outcome,
        "with_skills_phase": with_phase, "no_skill_baseline_phase": noskill_phase,
        "with_vs_no_skill_comparison": comparison, "controls_passed": {"disabled_skill_exclusion": dis_ok, "unrelated_casual_prompt": cas_ok},
        "limitations": limitations,
    }
    target_report.parent.mkdir(parents=True, exist_ok=True)
    target_report.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    receipt = write_signed_receipt(
        target_receipt,
        {
            "requirement_ids": ["A-09", "B-05"], "outcome": outcome, "evidence_tier": "conversational_model_execution",
            "test_identity": "scripts/qualify_skill_activation.py::live_conversational_skill_activation",
            "methodology": (
                f"Booted isolated ephemeral Jaeger Gateways (127.0.0.1:0, disposable JAEGER_STATE_DIR) with a read-only copy of "
                f"{with_phase['catalog_skills_endpoint_count']} real installed skills vs. 0-skill baseline on included subscription "
                f"route {model} ($0 metered). Executed genuine natural-language conversational turns (never naming target skills) "
                "across 3 categories (jaeger-ui-craft, accessibility-engineering, condition-based-waiting), verifying <relevant_skills> "
                "discovery, load_workspace_skill invocation, independent Playwright/WCAG/pytest validation, WITH vs. NO-SKILL deltas, "
                "disabled-skill exclusion via PUT /v1/sessions/{sid}/context, and unrelated casual prompt zero-skill-load control."
            ),
            "git_commit": git_commit, "runtime_build_id": f"0.0.9+{git_commit[:12]} ({model})", "executed_utc": executed_utc,
            "environment_class": "isolated_runtime",
            "artifact_refs": [{"path": target_report.relative_to(REPO_ROOT.resolve()).as_posix(), "kind": "qualification_report"}],
            "remaining_limitations": limitations, "owner_acceptance": "pending",
        },
        repo_root=REPO_ROOT,
    )
    return report, receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Live conversational skill-activation qualification on isolated Gateway.")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--timeout", type=float, default=210.0)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--receipt", type=Path, default=None)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    report, receipt = run_qualification(model=args.model, timeout_s=args.timeout, report_path=args.report, receipt_path=args.receipt)
    print(f"[skill-qual] OUTCOME={report['outcome'].upper()} receipt={receipt['receipt_id']} sha256={receipt['integrity_sha256'][:16]}...")
    return 0 if report["outcome"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
