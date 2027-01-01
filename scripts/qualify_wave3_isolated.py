#!/usr/bin/env python3
"""Wave 3 Isolated-Runtime Qualification Harness for JaegerAI.

Boots a real isolated ``ModularGatewayRuntime`` and ``aiohttp`` HTTP server on
an ephemeral loopback port (``127.0.0.1:0``) using a disposable temporary
``JAEGER_STATE_DIR`` and workspace, executes 10 end-to-end operational probes
with fresh SQLite WAL read-backs, writes a structured qualification report, and
emits a SHA-256-signed ``jaeger-verification-receipt/v1`` receipt.
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, datetime
import hashlib
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from typing import Any, Awaitable, Callable

import aiohttp
from aiohttp import web

SCRIPTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPTS_DIR.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from jaeger_gateway.auth import GatewayAuthPolicy
from jaeger_gateway.runtime import ModularGatewayRuntime
from wave3_qualification_checks import (
    ProbeContext,
    probe_01_core_auth_models_settings,
    probe_02_skill_activation_and_tools,
    probe_03_personal_assistant_e2e,
    probe_04_core_groups_and_relay,
)
from wave3_qualification_checks_ext import (
    probe_05_hermes_importer_and_backup,
    probe_06_computer_use_and_browser,
    probe_07_autonomous_intelligence,
)
from wave3_qualification_checks_ops import (
    probe_08_task_recovery_cancel_steering,
    probe_09_projects_providers_plugins,
    probe_10_embodiment_spatial_privacy,
)

logger = logging.getLogger(__name__)

RECEIPT_SCHEMA = "jaeger-verification-receipt/v1"
REPORT_SCHEMA = "jaeger-wave3-isolated-qualification/v1"
DEFAULT_REPORT_REL = Path("docs/evidence/wave3_isolated_qualification_report.json")
DEFAULT_RECEIPT_REL = Path("docs/evidence/receipts/rcpt_wave3_isolated_runtime_qualification.json")

ProbeFn = Callable[[ProbeContext], Awaitable[dict[str, Any]]]

PROBE_SPECS: tuple[tuple[str, str, tuple[str, ...], ProbeFn], ...] = (
    ("probe_01", "Core Auth, Model Awareness & Effective/Configured Settings", ("A-02", "A-09"), probe_01_core_auth_models_settings),
    ("probe_02", "Automatic Skill Context Activation & Native Tool Discovery", ("A-09", "D-01"), probe_02_skill_activation_and_tools),
    ("probe_03", "Personal Assistant E2E (Finance, Shopping, Travel, Intake, Life Briefing)", ("C-03", "C-04", "C-05", "C-06", "C-07"), probe_03_personal_assistant_e2e),
    ("probe_04", "Native Core /v1/groups GroupChat & Guarded Relay", ("B-04",), probe_04_core_groups_and_relay),
    ("probe_05", "Safe Read-Only Hermes Importer & Portable WAL Backup", ("B-10",), probe_05_hermes_importer_and_backup),
    ("probe_06", "Controlled Computer-Use & Multi-Domain Browser", ("A-05",), probe_06_computer_use_and_browser),
    ("probe_07", "Autonomous Intelligence (AutoDream Sandbox Gate, SelfImprovementPipeline, RoadmapStore)", ("D-03", "D-04", "D-05"), probe_07_autonomous_intelligence),
    ("probe_08", "Long-Running Task Recovery, Cancellation & Mid-Task Steering", ("A-07", "A-08"), probe_08_task_recovery_cancel_steering),
    ("probe_09", "Projects CRUD, Settings->Providers & PluginRuntime Hook Dispatch", ("B-03", "B-05", "B-07"), probe_09_projects_providers_plugins),
    ("probe_10", "Embodiment Optional Bridge, REP-103 Vision-Spatial & All-Path Privacy Kill-Switches", ("E-02", "E-04"), probe_10_embodiment_spatial_privacy),
)


def _git_head_sha(repo_root: Path = REPO_ROOT) -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=10.0,
        check=True,
    )
    return proc.stdout.strip()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def compute_receipt_integrity_sha256(payload: dict[str, Any]) -> str:
    """Compute canonical SHA-256 matching ``jaeger-verification-receipt/v1``."""
    body = {k: v for k, v in payload.items() if k != "integrity_sha256"}
    canonical = json.dumps(
        body,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def _artifact_ref_for(path: Path, repo_root: Path) -> dict[str, str]:
    resolved = path.resolve()
    root = repo_root.resolve()
    sha = _sha256_file(resolved)
    try:
        rel = resolved.relative_to(root).as_posix()
        return {"path": rel, "sha256": sha, "kind": "repo_artifact"}
    except ValueError:
        return {"path": str(resolved), "sha256": sha, "kind": "external_snapshot"}


def _build_signed_receipt(
    *,
    receipt_path: Path,
    report_path: Path,
    repo_root: Path,
    git_commit: str,
    executed_utc: str,
    outcome: str,
    requirement_ids: list[str],
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema": RECEIPT_SCHEMA,
        "receipt_id": receipt_path.stem,
        "requirement_ids": requirement_ids,
        "outcome": outcome,
        "evidence_tier": "gateway_api_integration",
        "test_identity": "scripts/qualify_wave3_isolated.py::wave3_isolated_runtime_qualification",
        "methodology": (
            "Booted an isolated ModularGatewayRuntime and aiohttp HTTP server on an ephemeral loopback "
            "port (127.0.0.1:0) backed by a disposable tmp JAEGER_STATE_DIR and tmp workspace, then "
            "executed 10 real end-to-end operational probes with fresh SQLite WAL read-backs and zero "
            "touches to ~/.jaeger, ~/.hermes, live servers, physical hardware, or metered LLM endpoints."
        ),
        "git_commit": git_commit,
        "runtime_build_id": f"0.0.9+{git_commit[:12]}",
        "executed_utc": executed_utc,
        "environment_class": "isolated_runtime",
        "artifact_refs": [_artifact_ref_for(report_path, repo_root)],
        "remaining_limitations": [
            "Executed in isolated_runtime with disposable SQLite WAL state and deterministic stubs for physical hardware, OS GUI quartz events, and external browser networking.",
            "Physical hardware HIL bench verification (ESP32/STM32 serial, motors, sensors, LED rings) remains Wave 4.",
            "Live macOS TCC desktop/browser pilots and sustained real-world owner acceptance remain Wave 4.",
        ],
        "owner_acceptance": "pending",
    }
    payload["integrity_sha256"] = compute_receipt_integrity_sha256(payload)
    _write_json(receipt_path, payload)
    return payload


async def _execute_probes_against_isolated_server(tmp_root: Path) -> dict[str, Any]:
    state_dir = tmp_root / "state"
    workspace = tmp_root / "workspace"
    shared_skills = tmp_root / "shared_skills"
    scratch_dir = tmp_root / "scratch"
    for d in (state_dir, workspace, shared_skills, scratch_dir):
        d.mkdir(parents=True, exist_ok=True)

    env_keys = ("JAEGER_STATE_DIR", "JAEGER_WORKSPACE", "JAEGER_SHARED_SKILLS_DIR")
    prev_env = {k: os.environ.get(k) for k in env_keys}
    os.environ["JAEGER_STATE_DIR"] = str(state_dir)
    os.environ["JAEGER_WORKSPACE"] = str(workspace)
    os.environ["JAEGER_SHARED_SKILLS_DIR"] = str(shared_skills)

    auth = GatewayAuthPolicy(
        tokens={"owner-tok": "owner:loopback", "guest-tok": "guest:viewer"},
        allow_loopback_unauthenticated=False,
    )
    runtime: ModularGatewayRuntime | None = None
    runner: web.AppRunner | None = None
    results: list[dict[str, Any]] = []
    bound_port = 0

    try:
        runtime = ModularGatewayRuntime(
            state_dir=state_dir,
            workspace=workspace,
            auth=auth,
            portable_core=False,
        )
        # Qualify optional workflows in this disposable profile only.
        for plugin_id in ("personal-finance", "shopping-travel"):
            runtime.plugin_runtime.install(plugin_id)
            if not runtime.plugin_runtime.set_enabled(plugin_id, True)["loaded"]:
                raise RuntimeError(f"Could not enable isolated workflow {plugin_id}")
        app = runtime.build_app(serve_ui=False, auth=auth)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        sockets = site._server.sockets if site._server is not None else ()  # noqa: SLF001
        bound_port = int(sockets[0].getsockname()[1]) if sockets else 0
        if bound_port <= 0:
            raise RuntimeError("Failed to bind isolated ephemeral loopback port")

        base_url = f"http://127.0.0.1:{bound_port}"
        async with aiohttp.ClientSession() as client:
            ctx = ProbeContext(
                runtime=runtime,
                base_url=base_url,
                client=client,
                owner_headers={"Authorization": "Bearer owner-tok"},
                guest_headers={"Authorization": "Bearer guest-tok"},
                state_dir=state_dir,
                workspace=workspace,
                scratch_dir=scratch_dir,
            )
            for probe_id, title, req_ids, fn in PROBE_SPECS:
                t0 = time.monotonic()
                try:
                    details = await fn(ctx)
                    results.append({
                        "probe_id": probe_id,
                        "title": title,
                        "requirement_ids": list(req_ids),
                        "passed": True,
                        "elapsed_s": round(time.monotonic() - t0, 3),
                        "details": details,
                    })
                except Exception as exc:  # noqa: BLE001
                    logger.exception("Qualification probe %s failed", probe_id)
                    results.append({
                        "probe_id": probe_id,
                        "title": title,
                        "requirement_ids": list(req_ids),
                        "passed": False,
                        "elapsed_s": round(time.monotonic() - t0, 3),
                        "error": f"{type(exc).__name__}: {exc}",
                    })
    finally:
        if runner is not None:
            await runner.cleanup()
        if runtime is not None:
            runtime.close()
        for key, prev in prev_env.items():
            if prev is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = prev

    return {"bound_port": bound_port, "probes": results}


def run_wave3_qualification(
    *,
    report_path: Path | None = None,
    receipt_path: Path | None = None,
    repo_root: Path = REPO_ROOT,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run all 10 isolated qualification probes and write report + signed receipt."""
    target_report = (report_path or (repo_root / DEFAULT_REPORT_REL)).resolve()
    target_receipt = (receipt_path or (repo_root / DEFAULT_RECEIPT_REL)).resolve()
    git_commit = _git_head_sha(repo_root)
    executed_utc = datetime.now(UTC).isoformat().replace("+00:00", "Z")

    with tempfile.TemporaryDirectory(prefix="jaeger_wave3_qual_") as tmp_str:
        run_out = asyncio.run(_execute_probes_against_isolated_server(Path(tmp_str)))

    probes: list[dict[str, Any]] = run_out["probes"]
    passed_count = sum(1 for p in probes if p["passed"])
    total_count = len(probes)
    outcome = "pass" if passed_count == total_count else "fail"
    req_ids = sorted({rid for p in probes for rid in p["requirement_ids"]})

    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "git_commit": git_commit,
        "runtime_build_id": f"0.0.9+{git_commit[:12]}",
        "executed_utc": executed_utc,
        "environment_class": "isolated_runtime",
        "loopback_ephemeral_port": run_out["bound_port"],
        "outcome": outcome,
        "passed_count": passed_count,
        "total_count": total_count,
        "requirement_ids": req_ids,
        "probes": probes,
    }
    _write_json(target_report, report)
    receipt = _build_signed_receipt(
        receipt_path=target_receipt,
        report_path=target_report,
        repo_root=repo_root,
        git_commit=git_commit,
        executed_utc=executed_utc,
        outcome=outcome,
        requirement_ids=req_ids,
    )
    return report, receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Wave 3 isolated-runtime qualification suite.")
    parser.add_argument("--report", type=Path, default=None, help="Output path for qualification report JSON.")
    parser.add_argument("--receipt", type=Path, default=None, help="Output path for signed verification receipt JSON.")
    args = parser.parse_args(argv)

    report, receipt = run_wave3_qualification(report_path=args.report, receipt_path=args.receipt)
    for item in report["probes"]:
        status = "PASS" if item["passed"] else "FAIL"
        print(f"[{status}] {item['probe_id']} ({item['elapsed_s']:.3f}s) - {item['title']}")
        if not item["passed"]:
            print(f"       error: {item.get('error')}")
    print(
        f"[wave3_qualification] {report['outcome'].upper()} "
        f"({report['passed_count']}/{report['total_count']} probes, "
        f"receipt={receipt['receipt_id']}, sha256={receipt['integrity_sha256'][:16]}...)"
    )
    return 0 if report["outcome"] == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
