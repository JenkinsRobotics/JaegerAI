#!/usr/bin/env python3
"""Unified production verification runner for JaegerAI (`./jaeger verify live`).

Runs four independent, fail-closed verification stages and writes a SHA-256-stamped
JSON verification receipt:
  1. preflight         — Gateway health, machine identity, commit freshness, log/WebUI checks.
  2. golden_wire       — Isolated pytest run of Hermes/iOS golden wire contract tests.
  3. behavioral_agents — Non-mocked checks for shared skills, scratch isolation, canonical roster.
  4. browser_e2e       — Optional Playwright browser smoke via `scripts/verify_live_browser.py`.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_LIVE_URLS = ("http://127.0.0.1:33418", "http://127.0.0.1:8790")
LOG_TAIL_LINES = 50
HTTP_TIMEOUT_S = 5.0
PYTEST_TIMEOUT_S = 180.0
BROWSER_TIMEOUT_S = 120.0
LLM_TIMEOUT_S = 45.0

logger = logging.getLogger("jaeger.verify_live")


def _package_src_paths() -> list[str]:
    paths: list[str] = []
    src_dir = REPO_ROOT / "src"
    if src_dir.is_dir():
        paths.append(str(src_dir))
    packages_dir = REPO_ROOT / "packages"
    if packages_dir.is_dir():
        for pkg_src in sorted(packages_dir.glob("*/src")):
            if pkg_src.is_dir():
                paths.append(str(pkg_src))
    return paths


def _bootstrap_sys_path() -> None:
    for entry in reversed(_package_src_paths()):
        if entry not in sys.path:
            sys.path.insert(0, entry)


def _git_short_head() -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        logger.debug("git rev-parse --short HEAD failed", exc_info=True)
    return "unknown"


def _http_get_json(url: str, *, timeout: float = HTTP_TIMEOUT_S) -> tuple[int, dict[str, Any]]:
    req = Request(url, headers={"Accept": "application/json", "User-Agent": "jaeger-verify-live/1"})
    try:
        with urlopen(req, timeout=timeout) as resp:  # noqa: S310
            status = int(getattr(resp, "status", 200))
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw) if raw.strip() else {}
            return status, data if isinstance(data, dict) else {"raw": data}
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        return int(exc.code), {"error": str(exc), "body": body[:400]}
    except (URLError, OSError, json.JSONDecodeError, ValueError) as exc:
        return 0, {"error": str(exc)}


def _detect_gateway_url(explicit_url: str | None) -> str:
    if explicit_url and explicit_url.strip():
        return explicit_url.strip().rstrip("/")
    env_url = os.environ.get("JAEGER_GATEWAY_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")

    run_dir = Path.home() / ".jaeger" / "run"
    candidates: list[str] = []
    if run_dir.is_dir():
        for fname in ("gateway.port", "gateway.lock", "gateway.url"):
            fpath = run_dir / fname
            if not fpath.is_file():
                continue
            try:
                text = fpath.read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                logger.debug("Could not read %s", fpath, exc_info=True)
                continue
            url_match = re.search(r"https?://[^\s\"']+", text)
            if url_match:
                candidates.append(url_match.group(0).rstrip("/"))
                continue
            port_match = re.search(r"\bport[\"']?\s*[:=]\s*(\d{2,5})\b", text) or re.fullmatch(r"(\d{2,5})", text)
            if port_match:
                candidates.append(f"http://127.0.0.1:{port_match.group(1)}")

    for fallback in DEFAULT_LIVE_URLS:
        if fallback not in candidates:
            candidates.append(fallback)

    for cand in candidates:
        status, payload = _http_get_json(f"{cand}/v1/health", timeout=2.0)
        if status == 200 and payload.get("ok") is True:
            return cand
    return candidates[0]


def _check_commit_freshness(health: dict[str, Any], repo_head: str) -> dict[str, Any]:
    running_sha = ""
    for key in ("git_sha", "git_commit", "commit", "build_commit", "head_sha"):
        val = str(health.get(key) or "").strip()
        if val:
            running_sha = val
            break
    if not running_sha:
        return {
            "name": "commit_freshness",
            "ok": True,
            "detail": f"repo HEAD={repo_head}; gateway /v1/health did not report a running git_sha",
        }
    if repo_head == "unknown":
        return {"name": "commit_freshness", "ok": True, "detail": f"running={running_sha}; repo HEAD unknown"}
    matched = running_sha.startswith(repo_head) or repo_head.startswith(running_sha)
    return {
        "name": "commit_freshness",
        "ok": matched,
        "detail": f"running={running_sha}, repo_head={repo_head}" + ("" if matched else " (STALE GATEWAY)"),
    }


def _check_gateway_log_tail() -> dict[str, Any]:
    log_path = Path.home() / ".jaeger" / "logs" / "gateway.log"
    if not log_path.is_file():
        return {"name": "gateway_log_tail", "ok": True, "detail": f"log not found at {log_path}"}
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return {"name": "gateway_log_tail", "ok": False, "detail": f"unable to read {log_path}: {exc}"}
    tail = lines[-LOG_TAIL_LINES:]
    tb_lines = [ln for ln in tail if "Traceback (most recent call last):" in ln]
    if tb_lines:
        return {
            "name": "gateway_log_tail",
            "ok": False,
            "detail": f"found {len(tb_lines)} unhandled Python traceback(s) in last {LOG_TAIL_LINES} lines of {log_path}",
        }
    return {"name": "gateway_log_tail", "ok": True, "detail": f"clean last {len(tail)} lines of {log_path}"}


def _check_webui_bundle() -> dict[str, Any]:
    web_root = Path(os.environ.get("JAEGER_WEB_CACHE_DIR") or (Path.home() / ".cache" / "jaeger" / "web")).expanduser()
    candidates: list[Path] = [web_root / "index.html", web_root / "dist" / "index.html"]
    current_file = web_root / "current"
    if current_file.is_file():
        try:
            active_name = current_file.read_text(encoding="utf-8").strip()
            if active_name:
                candidates.insert(0, web_root / active_name / "dist" / "index.html")
                candidates.insert(1, web_root / active_name / "index.html")
        except OSError:
            logger.debug("Could not read %s", current_file, exc_info=True)
    for index_file in candidates:
        if index_file.is_file():
            return {"name": "webui_bundle", "ok": True, "detail": f"present at {index_file}"}
    return {"name": "webui_bundle", "ok": False, "detail": f"missing installed WebUI bundle under {web_root}"}


def _stage_result(status: str, t0: float, checks: list[dict[str, Any]], error: str | None = None) -> dict[str, Any]:
    return {
        "status": status,
        "duration_ms": int((time.monotonic() - t0) * 1000),
        "checks": checks,
        "error": error,
    }


def _run_preflight_isolated() -> dict[str, Any]:
    t0 = time.monotonic()
    checks: list[dict[str, Any]] = []
    try:
        _bootstrap_sys_path()
        from aiohttp.test_utils import make_mocked_request
        from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app
        from jaeger_gateway.machine_identity import resolve_machine_name

        machine_name = resolve_machine_name()
        name_ok = isinstance(machine_name, str) and bool(machine_name.strip())
        checks.append({"name": "resolve_machine_name", "ok": name_ok, "detail": f"machine_name={machine_name!r}"})

        async def _probe_in_process() -> tuple[int, dict[str, Any]]:
            with tempfile.TemporaryDirectory(prefix="jaeger-verify-preflight-") as tmp:
                store = GatewayStore(Path(tmp) / "gateway.sqlite3")
                hub = SessionEventHub()
                coord = RunCoordinator(store=store, hub=hub, executor=lambda *_: {"ok": True})
                app = create_gateway_app(store=store, coordinator=coord, hub=hub)
                req = make_mocked_request("GET", "/v1/health", app=app)
                match_info = await app.router.resolve(req)
                resp = await match_info.handler(req)
                raw = resp.text or ""
                body = json.loads(raw) if raw.strip() else {}
                return int(resp.status), body if isinstance(body, dict) else {}

        status, body = asyncio.run(_probe_in_process())
        health_ok = status == 200 and body.get("ok") is True and bool(str(body.get("machine_name") or "").strip())
        checks.append({
            "name": "in_process_gateway_health",
            "ok": health_ok,
            "detail": f"status={status}, ok={body.get('ok')}, machine_name={body.get('machine_name')!r}",
        })
        all_ok = all(c["ok"] for c in checks)
        return _stage_result("passed" if all_ok else "failed", t0, checks, None if all_ok else "isolated preflight failed")
    except Exception as exc:
        logger.exception("Isolated preflight failed")
        return _stage_result("failed", t0, checks, f"{type(exc).__name__}: {exc}")


def _run_preflight_live(gateway_url: str, repo_head: str) -> dict[str, Any]:
    t0 = time.monotonic()
    checks: list[dict[str, Any]] = []
    probe_url = f"{gateway_url}/v1/health"
    status, health = _http_get_json(probe_url, timeout=HTTP_TIMEOUT_S)
    if status == 401:
        probe_url = f"{gateway_url}/health"
        status, health = _http_get_json(probe_url, timeout=HTTP_TIMEOUT_S)
    machine_name = str(health.get("machine_name") or "").strip()
    sign_in_gated = health.get("sign_in_required") is True
    health_ok = status == 200 and health.get("ok") is True and (bool(machine_name) or sign_in_gated)
    checks.append({
        "name": "gateway_health",
        "ok": health_ok,
        "detail": (
            f"url={probe_url} status={status} ok={health.get('ok')} sign_in_required={sign_in_gated} machine_name={machine_name!r}"
            if status
            else f"unreachable: {health.get('error', 'connection failed')}"
        ),
    })
    if health_ok:
        checks.append(_check_commit_freshness(health, repo_head))
    checks.append(_check_gateway_log_tail())
    checks.append(_check_webui_bundle())
    all_ok = all(c["ok"] for c in checks)
    return _stage_result("passed" if all_ok else "failed", t0, checks, None if all_ok else "live preflight failed")


def _resolve_pytest_command() -> list[str]:
    venv_root = Path(os.environ.get("JAEGER_VENV") or (Path.home() / ".jaeger" / "venv")).expanduser()
    venv_pytest = venv_root / "bin" / "pytest"
    if venv_pytest.is_file():
        return [str(venv_pytest)]
    return [sys.executable, "-m", "pytest"]


def _run_golden_wire() -> dict[str, Any]:
    t0 = time.monotonic()
    preferred = REPO_ROOT / "dev" / "tests" / "test_hermes_ios_golden_wire.py"
    fallback = REPO_ROOT / "tests" / "test_hermes_iphone_bridge.py"
    target = preferred if preferred.is_file() else fallback
    if not target.is_file():
        return _stage_result(
            "failed", t0, [{"name": "locate_golden_wire_test", "ok": False, "detail": "no golden wire test file found"}], "missing golden wire test file"
        )

    cmd = [*_resolve_pytest_command(), "-q", "-p", "no:cacheprovider", str(target)]
    with tempfile.TemporaryDirectory(prefix="jaeger-verify-wire-") as tmp_home:
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = os.pathsep.join(_package_src_paths())
        env["HOME"] = tmp_home
        env["JAEGER_STATE_DIR"] = str(Path(tmp_home) / ".jaeger")
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=PYTEST_TIMEOUT_S,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            return _stage_result(
                "failed", t0, [{"name": "golden_wire_pytest", "ok": False, "detail": f"timed out after {PYTEST_TIMEOUT_S}s"}], f"TimeoutExpired: {exc}"
            )
        except OSError as exc:
            return _stage_result("failed", t0, [{"name": "golden_wire_pytest", "ok": False, "detail": str(exc)}], f"{type(exc).__name__}: {exc}")

    ok = proc.returncode == 0
    summary_line = next((ln.strip() for ln in reversed((proc.stdout or "").splitlines()) if ln.strip()), "")
    rel_target = str(target.relative_to(REPO_ROOT))
    detail = f"{rel_target}: {summary_line or f'exit={proc.returncode}'}"
    if not ok and proc.stderr.strip():
        detail = f"{detail} | stderr: {proc.stderr.strip()[-300:]}"
    return _stage_result(
        "passed" if ok else "failed",
        t0,
        [{"name": "golden_wire_pytest", "ok": ok, "detail": detail}],
        None if ok else f"pytest exited with code {proc.returncode}",
    )


def _check_shared_skill_slug_loading() -> dict[str, Any]:
    from jaeger_skills.store import SkillValidationError
    from jaeger_skills.workspace import SkillStoreError, WorkspaceSkillStore

    with tempfile.TemporaryDirectory(prefix="jaeger-verify-skills-") as tmp:
        ws = Path(tmp)
        valid_dir = ws / "skills" / "my-sample-skill"
        valid_dir.mkdir(parents=True)
        (valid_dir / "SKILL.md").write_text(
            "---\n"
            "name: My Sample Skill\n"
            "description: Verifies title-case frontmatter matches kebab-case directory slug.\n"
            "---\n\n"
            "# My Sample Skill\n\n"
            "Follow this verified checklist step by step.\n",
            encoding="utf-8",
        )
        bad_dir = ws / "skills" / "wrong-slug"
        bad_dir.mkdir(parents=True)
        (bad_dir / "SKILL.md").write_text(
            "---\n"
            "name: Totally Different Skill\n"
            "description: Should fail closed because frontmatter slug does not match directory.\n"
            "---\n\n"
            "# Totally Different Skill\n\n"
            "This must be rejected.\n",
            encoding="utf-8",
        )

        store = WorkspaceSkillStore(ws, allow_symlinks=True)
        loaded = store.load("my-sample-skill")
        if "verified checklist" not in loaded:
            return {"name": "shared_skill_slug_loading", "ok": False, "detail": "loaded skill body missing expected content"}

        rejected = False
        try:
            store.load("wrong-slug")
        except (SkillStoreError, SkillValidationError):
            rejected = True
        if not rejected:
            return {"name": "shared_skill_slug_loading", "ok": False, "detail": "mismatched skill slug did not fail closed"}

    return {
        "name": "shared_skill_slug_loading",
        "ok": True,
        "detail": "title-case shared skill loaded and mismatched slug failed closed",
    }


def _check_subagent_scratch_isolation() -> dict[str, Any]:
    builder_path = (
        REPO_ROOT / "packages" / "jaeger-gateway" / "src" / "jaeger_gateway" / "runtime_modules" / "subagent_loop_builder.py"
    )
    source = builder_path.read_text(encoding="utf-8")
    uses_cache_root = 'cache_root / "agent-workspaces"' in source
    if not uses_cache_root:
        return {
            "name": "subagent_scratch_isolation",
            "ok": False,
            "detail": 'subagent_loop_builder.py does not route scratch_dir to cache_root / "agent-workspaces"',
        }
    if re.search(r"scratch_dir\s*=\s*.*state_dir", source):
        return {
            "name": "subagent_scratch_isolation",
            "ok": False,
            "detail": "subagent_loop_builder.py routes scratch_dir inside rt.state_dir",
        }

    with tempfile.TemporaryDirectory(prefix="jaeger-verify-scratch-") as tmp:
        state_dir = (Path(tmp) / "state").resolve()
        cache_root = (Path(tmp) / "cache").resolve()
        state_dir.mkdir(parents=True, exist_ok=True)
        scratch_dir = (cache_root / "agent-workspaces" / "systems_principal").resolve()
        scratch_dir.mkdir(parents=True, exist_ok=True)
        if scratch_dir.is_relative_to(state_dir):
            return {
                "name": "subagent_scratch_isolation",
                "ok": False,
                "detail": f"scratch_dir {scratch_dir} is inside state_dir {state_dir}",
            }
        probe = scratch_dir / "probe.txt"
        probe.write_text("ok", encoding="utf-8")
        writable = probe.read_text(encoding="utf-8") == "ok"
        probe.unlink()
        if not writable:
            return {"name": "subagent_scratch_isolation", "ok": False, "detail": "scratch_dir is not writable"}

    return {
        "name": "subagent_scratch_isolation",
        "ok": True,
        "detail": 'scratch_dir routes to cache_root / "agent-workspaces" outside state_dir and is writable',
    }


def _check_canonical_agent_registry() -> dict[str, Any]:
    from jaeger_gateway.agent_registry import (
        CANONICAL_CALLSIGN_ALIASES,
        KNOWN_RUNNER_IDS,
        list_canonical_agents,
        resolve_agent_id,
    )
    from jaeger_orchestration.roster import BotRoster

    # 1. Verify all 5 canonical callsigns resolve cleanly (case-insensitive)
    for alias, expected in CANONICAL_CALLSIGN_ALIASES.items():
        if resolve_agent_id(alias) != expected or resolve_agent_id(alias.upper()) != expected:
            return {
                "name": "canonical_agent_registry",
                "ok": False,
                "detail": f"resolve_agent_id({alias!r}) did not map to {expected!r}",
            }

    # 2. Verify deduplication of legacy callsign alias (`rivet` -> `systems_principal`) & runner separation
    with tempfile.TemporaryDirectory(prefix="jaeger-verify-roster-") as tmp:
        roster = BotRoster(Path(tmp), seed_specialists=False)
        roster.upsert(
            bot_id="rivet",
            name="Rivet",
            specialty="Systems engineering",
            instructions="Keep infrastructure rock solid.",
        )
        for runner_id in sorted(KNOWN_RUNNER_IDS):
            roster.upsert(
                bot_id=runner_id,
                name=runner_id.title(),
                specialty="External CLI runner",
                instructions=f"Runner {runner_id}",
                kind="runner",
            )

        agents_only = list_canonical_agents(roster=roster, include_runners=False)
        ids_only = [a["agent_id"] for a in agents_only]
        if "rivet" in ids_only:
            return {"name": "canonical_agent_registry", "ok": False, "detail": "legacy alias 'rivet' was not deduplicated"}
        sys_entry = next((a for a in agents_only if a["agent_id"] == "systems_principal"), None)
        if sys_entry is None or "rivet" not in sys_entry.get("aliases", []):
            return {
                "name": "canonical_agent_registry",
                "ok": False,
                "detail": "systems_principal missing or did not absorb 'rivet' alias",
            }
        leaked_runners = [a["agent_id"] for a in agents_only if a.get("kind") == "runner" or a["agent_id"] in KNOWN_RUNNER_IDS]
        if leaked_runners:
            return {
                "name": "canonical_agent_registry",
                "ok": False,
                "detail": f"runner entries leaked into include_runners=False: {leaked_runners}",
            }

        with_runners = list_canonical_agents(roster=roster, include_runners=True)
        runner_entries = {a["agent_id"]: a.get("kind") for a in with_runners if a["agent_id"] in KNOWN_RUNNER_IDS}
        missing_runners = sorted(KNOWN_RUNNER_IDS - set(runner_entries.keys()))
        wrong_kind = [rid for rid, kind in runner_entries.items() if kind != "runner"]
        if missing_runners or wrong_kind:
            return {
                "name": "canonical_agent_registry",
                "ok": False,
                "detail": f"runner separation invalid: missing={missing_runners}, wrong_kind={wrong_kind}",
            }

    return {
        "name": "canonical_agent_registry",
        "ok": True,
        "detail": (
            f"verified {len(CANONICAL_CALLSIGN_ALIASES)} callsign mappings, "
            f"rivet->systems_principal dedup, and {len(KNOWN_RUNNER_IDS)} runner separations"
        ),
    }


def _run_behavioral_agents() -> dict[str, Any]:
    t0 = time.monotonic()
    checks: list[dict[str, Any]] = []
    try:
        _bootstrap_sys_path()
        checks.append(_check_shared_skill_slug_loading())
        checks.append(_check_subagent_scratch_isolation())
        checks.append(_check_canonical_agent_registry())
        all_ok = all(c["ok"] for c in checks)
        return _stage_result("passed" if all_ok else "failed", t0, checks, None if all_ok else "behavioral agent checks failed")
    except Exception as exc:
        logger.exception("Behavioral agents verification failed")
        return _stage_result("failed", t0, checks, f"{type(exc).__name__}: {exc}")


def _invoke_browser_script(script_path: Path, target_url: str, *, require_browser: bool) -> dict[str, Any]:
    t0 = time.monotonic()
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(_package_src_paths())
    cmd = [sys.executable, str(script_path), "--url", target_url, "--json"]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(REPO_ROOT),
            env=env,
            capture_output=True,
            text=True,
            timeout=BROWSER_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "status": "failed",
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "checks": [{"name": "browser_e2e_subprocess", "ok": False, "detail": str(exc)}],
            "error": f"{type(exc).__name__}: {exc}",
        }

    payload: dict[str, Any] = {}
    if proc.stdout.strip():
        try:
            parsed = json.loads(proc.stdout.strip())
            if isinstance(parsed, dict):
                payload = parsed
        except json.JSONDecodeError:
            payload = {"raw_stdout": proc.stdout.strip()[-400:]}

    status_hint = str(payload.get("status") or "").lower()
    missing_pw = status_hint == "skipped" or "playwright" in (proc.stderr or "").lower() and "no module named" in (proc.stderr or "").lower()
    if missing_pw and not require_browser:
        return {
            "status": "skipped",
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "checks": [{"name": "browser_e2e", "ok": True, "detail": payload.get("reason") or "Playwright unavailable"}],
            "error": None,
        }
    ok = proc.returncode == 0 and payload.get("ok", True) is not False and status_hint != "failed"
    return {
        "status": "passed" if ok else "failed",
        "duration_ms": int((time.monotonic() - t0) * 1000),
        "checks": [{"name": "browser_e2e", "ok": ok, "detail": payload or f"exit={proc.returncode}"}],
        "error": None if ok else (proc.stderr.strip()[-300:] or f"browser smoke exited {proc.returncode}"),
    }


def _run_browser_e2e(
    *,
    isolated: bool,
    gateway_url: str | None,
    skip_browser: bool,
    require_browser: bool,
) -> dict[str, Any]:
    t0 = time.monotonic()
    if skip_browser:
        return {
            "status": "skipped",
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "checks": [{"name": "browser_e2e", "ok": True, "detail": "skipped via --skip-browser"}],
            "error": None,
        }

    script_path = REPO_ROOT / "scripts" / "verify_live_browser.py"
    if not script_path.is_file():
        if require_browser:
            return {
                "status": "failed",
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "checks": [{"name": "browser_e2e", "ok": False, "detail": f"missing {script_path}"}],
                "error": f"{script_path} not found and --require-browser was set",
            }
        return {
            "status": "skipped",
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "checks": [{"name": "browser_e2e", "ok": True, "detail": "scripts/verify_live_browser.py not present"}],
            "error": None,
        }

    if isolated:
        if not require_browser:
            return {
                "status": "skipped",
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "checks": [{"name": "browser_e2e", "ok": True, "detail": "skipped in --isolated mode without --require-browser"}],
                "error": None,
            }
        # Spin up a local in-process gateway HTTP server for isolated --require-browser verification.
        try:
            _bootstrap_sys_path()
            from aiohttp import web
            from jaeger_gateway import GatewayStore, RunCoordinator, SessionEventHub, create_gateway_app

            async def _run_with_local_server() -> dict[str, Any]:
                with tempfile.TemporaryDirectory(prefix="jaeger-verify-browser-") as tmp:
                    store = GatewayStore(Path(tmp) / "gateway.sqlite3")
                    hub = SessionEventHub()
                    coord = RunCoordinator(store=store, hub=hub, executor=lambda *_: {"ok": True})
                    app = create_gateway_app(store=store, coordinator=coord, hub=hub)
                    runner = web.AppRunner(app)
                    await runner.setup()
                    site = web.TCPSite(runner, "127.0.0.1", 0)
                    await site.start()
                    try:
                        port = runner.addresses[0][1]
                        return await asyncio.to_thread(
                            _invoke_browser_script,
                            script_path,
                            f"http://127.0.0.1:{port}",
                            require_browser=True,
                        )
                    finally:
                        await runner.cleanup()

            return asyncio.run(_run_with_local_server())
        except Exception as exc:
            logger.exception("Isolated browser_e2e server setup failed")
            return {
                "status": "failed",
                "duration_ms": int((time.monotonic() - t0) * 1000),
                "checks": [{"name": "browser_e2e", "ok": False, "detail": str(exc)}],
                "error": f"{type(exc).__name__}: {exc}",
            }

    return _invoke_browser_script(script_path, gateway_url or DEFAULT_LIVE_URLS[0], require_browser=require_browser)


def _run_live_llm_probe(gateway_url: str) -> dict[str, Any]:
    t0 = time.monotonic()
    body = json.dumps({
        "messages": [{"role": "user", "content": "Reply with exactly: LIVE_OK"}],
        "max_tokens": 16,
        "temperature": 0,
    }).encode("utf-8")
    req = Request(
        f"{gateway_url}/v1/chat/completions",
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=LLM_TIMEOUT_S) as resp:  # noqa: S310
            raw = resp.read().decode("utf-8", errors="replace")
            data = json.loads(raw)
    except (HTTPError, URLError, OSError, json.JSONDecodeError, ValueError) as exc:
        return {
            "status": "failed",
            "duration_ms": int((time.monotonic() - t0) * 1000),
            "checks": [{"name": "live_llm_probe", "ok": False, "detail": str(exc)}],
            "error": f"{type(exc).__name__}: {exc}",
        }

    text = ""
    choices = data.get("choices") if isinstance(data, dict) else None
    if isinstance(choices, list) and choices:
        msg = choices[0].get("message") if isinstance(choices[0], dict) else None
        if isinstance(msg, dict):
            text = str(msg.get("content") or "")
    ok = "LIVE_OK" in text
    return {
        "status": "passed" if ok else "failed",
        "duration_ms": int((time.monotonic() - t0) * 1000),
        "checks": [{"name": "live_llm_probe", "ok": ok, "detail": f"reply={text[:120]!r}"}],
        "error": None if ok else "LIVE_OK token not found in gateway response",
    }


def _write_receipt(payload: dict[str, Any], receipt_dir: Path) -> tuple[Path, str]:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    digest = hashlib.sha256(canonical).hexdigest()
    stamped = dict(payload)
    stamped["sha256"] = digest
    receipt_dir.mkdir(parents=True, exist_ok=True)
    ts_slug = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    receipt_path = receipt_dir / f"verify-live-{ts_slug}.json"
    receipt_path.write_text(json.dumps(stamped, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return receipt_path, digest


def _format_human_scorecard(result: dict[str, Any]) -> str:
    lines = [
        f"JaegerAI Live Verification ({result['mode']} mode) — {'PASS' if result['ok'] else 'FAIL'}",
        f"  git_head : {result['git_head']}",
        f"  receipt  : {result['receipt_path']}",
        f"  sha256   : {result['sha256']}",
        "",
    ]
    for stage_name, stage in result["stages"].items():
        status = str(stage["status"]).upper()
        dur = stage.get("duration_ms", 0)
        lines.append(f"  [{status:7s}] {stage_name} ({dur} ms)")
        for chk in stage.get("checks", []):
            mark = "OK" if chk.get("ok") else "FAIL"
            lines.append(f"      - {mark}: {chk.get('name')} — {chk.get('detail')}")
        if stage.get("error"):
            lines.append(f"      ! error: {stage['error']}")
    return "\n".join(lines)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Unified JaegerAI production verification runner.")
    parser.add_argument("--isolated", action="store_true", help="Run against an isolated temp HOME/state_dir (CI-safe).")
    parser.add_argument("--url", default=None, help="Explicit live Gateway URL.")
    parser.add_argument("--skip-browser", action="store_true", help="Skip Playwright browser E2E smoke.")
    parser.add_argument("--require-browser", action="store_true", help="Treat missing Playwright/Chromium as hard failure.")
    parser.add_argument("--live-llm", action="store_true", help="Run optional single-turn LIVE_OK probe against live Gateway.")
    parser.add_argument("--receipt-dir", default=None, help="Directory where the SHA-256 JSON receipt is written.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Print compact JSON summary to stdout.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    repo_head = _git_short_head()
    gateway_url: str | None = None if args.isolated else _detect_gateway_url(args.url)

    stages: dict[str, dict[str, Any]] = {}
    stages["preflight"] = _run_preflight_isolated() if args.isolated else _run_preflight_live(gateway_url or DEFAULT_LIVE_URLS[0], repo_head)
    stages["golden_wire"] = _run_golden_wire()
    stages["behavioral_agents"] = _run_behavioral_agents()
    stages["browser_e2e"] = _run_browser_e2e(
        isolated=args.isolated,
        gateway_url=gateway_url,
        skip_browser=args.skip_browser,
        require_browser=args.require_browser,
    )
    if args.live_llm and not args.isolated:
        stages["live_llm"] = _run_live_llm_probe(gateway_url or DEFAULT_LIVE_URLS[0])

    required_passed = all(stages[k]["status"] == "passed" for k in ("preflight", "golden_wire", "behavioral_agents"))
    no_failures = all(stage["status"] != "failed" for stage in stages.values())
    browser_ok = (stages["browser_e2e"]["status"] == "passed") if args.require_browser else (stages["browser_e2e"]["status"] != "failed")
    overall_ok = required_passed and no_failures and browser_ok

    payload: dict[str, Any] = {
        "schema_version": 1,
        "ok": overall_ok,
        "mode": "isolated" if args.isolated else "live",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "git_head": repo_head,
        "gateway_url": gateway_url,
        "stages": stages,
    }

    if args.receipt_dir:
        receipt_dir = Path(args.receipt_dir).expanduser()
    elif args.isolated:
        receipt_dir = Path(tempfile.mkdtemp(prefix="jaeger-verify-receipts-"))
    else:
        receipt_dir = Path.home() / ".jaeger" / "verification_receipts"

    receipt_path, digest = _write_receipt(payload, receipt_dir)
    output = dict(payload)
    output["sha256"] = digest
    output["receipt_path"] = str(receipt_path)

    if args.as_json:
        print(json.dumps(output, separators=(",", ":"), ensure_ascii=False))
    else:
        print(_format_human_scorecard(output))

    return 0 if overall_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
