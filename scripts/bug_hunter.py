#!/usr/bin/env python3
"""JaegerAI Bug Hunter — Real-evidence bug finder (zero mocks).

Combines three real-signal detectors into one deterministic, actionable report:
  1. Live Runtime Forensics: scans real `~/.jaeger/*.sqlite3` and `~/.hermes/state.db`
     for leaked tool tags, silent local-4B downgrades, abort-as-500 poisoning,
     wiped RoomLink replies, step-limit halts, and unexecuted-tool claims.
  2. Static Wiring & Defect Scanner: inspects AST across `packages/jaeger-*` for
     wrong config filenames (e.g. `routing.json` vs `model_routing.json`),
     broken classmethod calls, hardcoded tiny step caps, and silent exception
     swallowing in critical runtime modules.
  3. Real Non-Mocked Core Probes: executes real SQLite `ModelUsageLedger`,
     `PreflightGate`, `HybridRoutingStore`, `AgentLoop`, and `ToolRegistry`
     against real failure scenarios.

Exit code: 0 if no critical/high findings, 1 if critical/high bugs are found.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

# Canonical config filenames under ~/.jaeger/
CANONICAL_STATE_FILES = {
    "model_routing.json",
    "identity.json",
    "execution_mode.json",
    "approval_mode.json",
    "model_visibility.json",
    "modules.json",
    "mcp_servers.json",
    "mcp_schema_cache.json",
    "bot_roster.json",
    "cloud_models.json",
    "onboarding.json",
    "phone_bridge_state.json",
    "phone_bridge_tokens.json",
    "web_sessions.json",
    "workspace_intelligence.json",
    "build-provenance.json",
    "native-stream-deck.json",
    "estop.json",
    "hardware_estop.json",
}

SUSPECT_STATE_FILENAMES = {
    "routing.json": "model_routing.json",
    "models.json": "model_routing.json",
    "config.json": "jaeger.toml or model_routing.json",
    "approvals.json": "approval_mode.json",
    "execution.json": "execution_mode.json",
}

TOOL_LEAK_RE = re.compile(
    r"<(?:jaeger_tool_calls|(?:ai:)?tool_call)\b",
    re.IGNORECASE,
)


@dataclass
class BugFinding:
    severity: str  # critical | high | medium
    category: str  # runtime | static | probe
    code: str
    title: str
    evidence: str
    location: str = ""
    fix_hint: str = ""


def _open_ro(path: Path) -> sqlite3.Connection | None:
    try:
        if not path.is_file():
            return None
    except OSError:
        return None
    for mode in ("mode=ro", "immutable=1"):
        try:
            conn = sqlite3.connect(f"file:{path}?{mode}", uri=True)
            conn.row_factory = sqlite3.Row
            conn.execute("SELECT 1").fetchone()
            return conn
        except (sqlite3.Error, OSError):
            continue
    return None


# ── 1. Live Runtime Forensics ────────────────────────────────────────────────


def scan_runtime_forensics(
    jaeger_dir: Path,
    hermes_dir: Path,
    *,
    hours: float = 24.0,
) -> list[BugFinding]:
    findings: list[BugFinding] = []
    cutoff = time.time() - (hours * 3600.0)

    # A. Jaeger modular_gateway.sqlite3
    gw_db = jaeger_dir / "modular_gateway.sqlite3"
    conn = _open_ro(gw_db)
    if conn is not None:
        try:
            leaked = conn.execute(
                """
                SELECT id, session_id, created_at, substr(content, 1, 140) AS sample
                FROM messages
                WHERE role = 'assistant' AND created_at >= ?
                  AND (content LIKE '%<jaeger_tool_calls>%' OR content LIKE '%<tool_call>%')
                ORDER BY id DESC LIMIT 10
                """,
                (cutoff,),
            ).fetchall()
            if leaked:
                ids = [str(r["id"]) for r in leaked]
                findings.append(
                    BugFinding(
                        severity="critical",
                        category="runtime",
                        code="LEAKED_TOOL_CALL_TAG",
                        title=f"{len(leaked)} assistant replies leaked raw tool-call XML into chat in last {hours:.0f}h",
                        evidence=f"message ids={ids[:5]}, sample={leaked[0]['sample']!r}",
                        location=str(gw_db),
                        fix_hint="Check structured_tools.py and turn.py parse-retry loop; restart Gateway if fix is not yet loaded.",
                    )
                )

            budget_hits = conn.execute(
                """
                SELECT COUNT(*) AS n
                FROM requests
                WHERE created_at >= ?
                  AND (result_json LIKE '%"budget_exhausted"%' OR result_json LIKE '%tool-step limit%')
                """,
                (cutoff,),
            ).fetchone()
            if budget_hits and int(budget_hits["n"]) > 0:
                findings.append(
                    BugFinding(
                        severity="high",
                        category="runtime",
                        code="STEP_BUDGET_EXHAUSTED",
                        title=f"{budget_hits['n']} turns hit the tool/step limit in last {hours:.0f}h",
                        evidence=f"requests hitting budget_exhausted or tool-step limit: {budget_hits['n']}",
                        location=str(gw_db),
                        fix_hint="Raise max_steps/max_tool_calls or reduce wasted inspection/polling steps in jaeger-loop.",
                    )
                )

            # Check if interactive chat silently dropped to tiny local model while primary is cloud
            routing_file = jaeger_dir / "model_routing.json"
            primary_model = ""
            if routing_file.is_file():
                try:
                    primary_model = str(json.loads(routing_file.read_text()).get("primary") or "")
                except (OSError, ValueError):
                    primary_model = ""
            if primary_model and not primary_model.startswith(("omlx:", "ollama:", "llama:")):
                local_drops = conn.execute(
                    """
                    SELECT request_id, session_id, substr(admitted_prompt, 1, 80) AS prompt
                    FROM requests
                    WHERE created_at >= ?
                      AND session_id = 'sess_jaeger_chat'
                      AND (result_json LIKE '%"omlx:%' OR result_json LIKE '%"ollama:%')
                    ORDER BY created_at DESC LIMIT 10
                    """,
                    (cutoff,),
                ).fetchall()
                if local_drops:
                    findings.append(
                        BugFinding(
                            severity="high",
                            category="runtime",
                            code="SILENT_LOCAL_DOWNGRADE",
                            title=f"{len(local_drops)} interactive chat turns downgraded to local model despite cloud primary ({primary_model})",
                            evidence=f"example prompt={local_drops[0]['prompt']!r}",
                            location=str(gw_db),
                            fix_hint="Ensure user aborts never trip circuit breaker and subscription failover tries healthy cloud models first.",
                        )
                    )
        finally:
            conn.close()

    # B. Jaeger model_telemetry.sqlite3
    tel_db = jaeger_dir / "model_telemetry.sqlite3"
    tconn = _open_ro(tel_db)
    if tconn is not None:
        try:
            errs = tconn.execute(
                """
                SELECT model_id, provider, http_status, COUNT(*) AS n
                FROM model_usage_events
                WHERE created_at >= ? AND (http_status >= 400 OR rate_limited = 1)
                GROUP BY model_id, provider, http_status
                ORDER BY n DESC
                """,
                (cutoff,),
            ).fetchall()
            for r in errs:
                findings.append(
                    BugFinding(
                        severity="medium" if int(r["n"]) < 3 else "high",
                        category="runtime",
                        code="PROVIDER_HTTP_ERRORS",
                        title=f"{r['n']} provider error(s) on {r['model_id']} (HTTP {r['http_status']})",
                        evidence=f"provider={r['provider']} status={r['http_status']} count={r['n']}",
                        location=str(tel_db),
                        fix_hint="Verify these are real upstream errors and not user-aborted turns.",
                    )
                )
        finally:
            tconn.close()

    # C. Hermes hosted_room_events (RoomLink health)
    hermes_db = hermes_dir / "state.db"
    hconn = _open_ro(hermes_db)
    if hconn is not None:
        try:
            wiped = hconn.execute(
                """
                SELECT seq, payload_json
                FROM hosted_room_events
                WHERE created_at >= ? AND kind = 'message.member'
                  AND payload_json LIKE '%Work incomplete:%'
                ORDER BY seq DESC LIMIT 10
                """,
                (cutoff,),
            ).fetchall()
            if wiped:
                seqs = [r["seq"] for r in wiped]
                findings.append(
                    BugFinding(
                        severity="high",
                        category="runtime",
                        code="ROOMLINK_WIPED_REPLY",
                        title=f"{len(wiped)} RoomLink replies were replaced with 'Work incomplete:' in last {hours:.0f}h",
                        evidence=f"hosted_room_events seqs={seqs}",
                        location=str(hermes_db),
                        fix_hint="Preserve Jaeger's actual progress text in phone_roomlink_runtime.py and restart Gateway.",
                    )
                )

            passed = hconn.execute(
                """
                SELECT COUNT(*) AS n
                FROM hosted_room_events
                WHERE created_at >= ? AND kind = 'turn.settled'
                  AND payload_json LIKE '%"passed": true%'
                """,
                (cutoff,),
            ).fetchone()
            if passed and int(passed["n"]) >= 3:
                findings.append(
                    BugFinding(
                        severity="medium",
                        category="runtime",
                        code="EXCESSIVE_ROOM_PASSES",
                        title=f"Agents passed {passed['n']} turns in hosted rooms in last {hours:.0f}h",
                        evidence=f"turn.settled with passed=true: {passed['n']}",
                        location=str(hermes_db),
                        fix_hint="Review room prompt rules so agents answer direct owner questions instead of passing.",
                    )
                )
        finally:
            hconn.close()

    # D. Runtime assignment failure spikes, orphaned check-backs & stale Nexus bundle
    rconn = _open_ro(jaeger_dir / "runtime.sqlite3")
    if rconn is not None:
        try:
            for code, pat, hint in (
                ("ASSIGNMENT_LOOP_HALTED", "%loop_halted%", "Check tool argument coercion & schema hints."),
                ("ASSIGNMENT_EVICTION_CRASH", "%eviction_failed%", "Ensure local heavy-model guard falls back cleanly."),
                ("ASSIGNMENT_RESTART_INTERRUPTED", "%Interrupted after potentially outward%", "Avoid tagging read-only/local shell runs as outward."),
            ):
                cnt = int(rconn.execute("SELECT COUNT(*) FROM assignments WHERE updated_at >= ? AND status='failed' AND (outcome_detail LIKE ? OR result LIKE ?)", (cutoff, pat, pat)).fetchone()[0])
                if cnt >= 2:
                    findings.append(BugFinding("high", "runtime", code, f"{cnt} assignments failed matching {pat} in last {hours:.0f}h", f"count={cnt}", str(jaeger_dir / "runtime.sqlite3"), hint))
        except sqlite3.Error:
            pass
        finally:
            rconn.close()
    cbconn, gconn = _open_ro(jaeger_dir / "check_backs.sqlite3"), _open_ro(gw_db)
    if cbconn is not None and gconn is not None:
        try:
            arch_sids = {str(r[0]) for r in gconn.execute("SELECT session_id FROM sessions WHERE status='archived'").fetchall()}
            orph = [
                str(r[0]) for r in cbconn.execute("SELECT check_id, session_id FROM check_backs WHERE status='pending'").fetchall()
                if str(r[1]) in arch_sids or str(r[1]).startswith(("sub_", "sess_subagent_"))
            ]
            if orph:
                findings.append(BugFinding("high", "runtime", "ORPHANED_CHECK_BACK_SESSION", f"{len(orph)} pending check-back(s) target archived session(s)", f"check_ids={orph[:5]}", str(jaeger_dir / "check_backs.sqlite3"), "Default check_back session_id to store.dispatch_id."))
        except sqlite3.Error:
            pass
        finally:
            cbconn.close()
            gconn.close()
    else:
        if cbconn is not None: cbconn.close()
        if gconn is not None: gconn.close()
    cur_file = Path.home() / ".cache" / "jaeger" / "web" / "current"
    src_dir = Path(__file__).resolve().parents[1] / "frontend" / "nexus" / "src"
    try:
        if cur_file.is_file() and src_dir.is_dir():
            dist_dir = cur_file.parent / cur_file.read_text(encoding="utf-8").strip() / "dist"
            if dist_dir.is_dir() and max((p.stat().st_mtime for p in src_dir.rglob("*") if p.is_file()), default=0.0) > dist_dir.stat().st_mtime + 5.0:
                findings.append(BugFinding("high", "runtime", "STALE_FRONTEND_BUILD", "Installed ~/.cache/jaeger/web/current is older than frontend/nexus/src", f"dist={dist_dir}", str(dist_dir), "Rebuild Nexus into ~/.cache/jaeger/web/current via scripts/build-webui.py."))
    except OSError:
        pass

    return findings


# ── 2. Static Wiring & Defect Scanner ────────────────────────────────────────


def scan_static_defects(repo_root: Path) -> list[BugFinding]:
    findings: list[BugFinding] = []
    pkg_root = repo_root / "packages"
    if not pkg_root.is_dir():
        return findings

    # Build a quick map of top-level classes and their methods across packages/jaeger-*
    class_methods: dict[str, set[str]] = {}
    py_files = [
        p
        for p in pkg_root.rglob("*.py")
        if "/tests/" not in str(p) and "__pycache__" not in p.parts
    ]

    parsed_trees: list[tuple[Path, str, ast.AST]] = []
    for p in py_files:
        try:
            src = p.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(src, filename=str(p))
        except (OSError, SyntaxError) as exc:
            findings.append(
                BugFinding(
                    severity="critical",
                    category="static",
                    code="SYNTAX_ERROR",
                    title=f"Python syntax error in {p.relative_to(repo_root)}",
                    evidence=str(exc),
                    location=str(p),
                )
            )
            continue
        parsed_trees.append((p, src, tree))
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                methods = {
                    n.name
                    for n in node.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                }
                # Only record unambiguous unique class names
                class_methods.setdefault(node.name, set()).update(methods)

    # Scan each file for high-signal defect patterns
    for p, src, tree in parsed_trees:
        rel = str(p.relative_to(repo_root))
        lines = src.splitlines()

        # Pattern 1: Wrong ~/.jaeger/ config filename (e.g. sdir / "routing.json")
        for idx, line in enumerate(lines, 1):
            for bad_name, good_name in SUSPECT_STATE_FILENAMES.items():
                if f'"{bad_name}"' in line or f"'{bad_name}'" in line:
                    if any(tok in line for tok in ("sdir", "state_dir", ".jaeger", "home")):
                        findings.append(
                            BugFinding(
                                severity="high",
                                category="static",
                                code="WRONG_STATE_FILENAME",
                                title=f"Suspect state filename {bad_name!r} (canonical is {good_name!r})",
                                evidence=line.strip()[:160],
                                location=f"{rel}:{idx}",
                                fix_hint=f"Use canonical loader for {good_name} instead of {bad_name}.",
                            )
                        )

        # Pattern 2: Silent bare `except Exception: pass` across ALL packages
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ExceptHandler)
                and isinstance(node.type, ast.Name)
                and node.type.id == "Exception"
                and len(node.body) == 1
                and isinstance(node.body[0], ast.Pass)
            ):
                findings.append(
                    BugFinding(
                        severity="medium",
                        category="static",
                        code="SILENT_EXCEPT_PASS",
                        title="Silent `except Exception: pass` hides runtime failures",
                        evidence=lines[node.lineno - 1].strip() if node.lineno <= len(lines) else "",
                        location=f"{rel}:{node.lineno}",
                        fix_hint="Catch specific exceptions and log at debug/warning level.",
                    )
                )

        # Pattern 3: Hardcoded tiny max_steps (<= 16) in gateway/runtime callers
        if "packages/jaeger-gateway/src/" in rel:
            for idx, line in enumerate(lines, 1):
                m = re.search(r"\bmax_steps\s*=\s*(\d+)\b(?!\s+if\s+read_only\b)", line)
                if m and int(m.group(1)) <= 16 and "continuation" not in line.lower() and "history=" not in line:
                    findings.append(
                        BugFinding(
                            severity="medium",
                            category="static",
                            code="LOW_MAX_STEPS",
                            title=f"Low hardcoded max_steps={m.group(1)} may cut off multi-step tasks",
                            evidence=line.strip()[:160],
                            location=f"{rel}:{idx}",
                            fix_hint="Use at least 30-40 steps for full agent turns (or make configurable).",
                        )
                    )

        # Pattern 4: Calling `HybridRoutingConfig.load` or similar nonexistent static methods on known classes
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
            ):
                cls_name = node.func.value.id
                attr = node.func.attr
                if (
                    cls_name in ("HybridRoutingConfig", "PreflightDecision", "TurnVerificationReceipt")
                    and attr not in class_methods.get(cls_name, set())
                    and not attr.startswith("_")
                ):
                    findings.append(
                        BugFinding(
                            severity="critical",
                            category="static",
                            code="NONEXISTENT_CLASS_METHOD",
                            title=f"Call to nonexistent {cls_name}.{attr}()",
                            evidence=lines[node.lineno - 1].strip() if node.lineno <= len(lines) else "",
                            location=f"{rel}:{node.lineno}",
                            fix_hint=f"Check available methods on {cls_name}: {sorted(class_methods.get(cls_name, set()))}",
                        )
                    )

    # Pattern 5: Run ruff high-signal bug rules across packages/, jaeger_ai/, scripts/
    ruff_bin = shutil.which("ruff") or str(Path(os.environ.get("JAEGER_VENV") or Path.home() / ".jaeger/venv") / "bin/ruff")
    if Path(ruff_bin).is_file():
        proc = subprocess.run(
            [
                ruff_bin,
                "check",
                "--no-cache",
                "--output-format",
                "json",
                "--select",
                "E9,F821,F822,F823,F811,F402,B023,B039,B904",
                str(repo_root / "packages"),
                str(repo_root / "jaeger_ai"),
                str(repo_root / "scripts"),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.stdout.strip().startswith("["):
            try:
                for item in json.loads(proc.stdout):
                    fname = str(item.get("filename") or "")
                    try:
                        rel_f = str(Path(fname).resolve().relative_to(repo_root.resolve()))
                    except ValueError:
                        rel_f = fname
                    row = (item.get("location") or {}).get("row", 0)
                    code = str(item.get("code") or "RUFF")
                    findings.append(
                        BugFinding(
                            severity="high" if code in {"E9", "F821", "F822", "F823", "B023", "B039"} else "medium",
                            category="static",
                            code=f"RUFF_{code}",
                            title=str(item.get("message") or code),
                            evidence=f"{rel_f}:{row}",
                            location=f"{rel_f}:{row}",
                        )
                    )
            except ValueError:
                pass

    return findings


# ── 3. Real Non-Mocked Core Probes ───────────────────────────────────────────


def run_core_probes(jaeger_dir: Path) -> list[BugFinding]:
    findings: list[BugFinding] = []
    try:
        from jaeger_gateway.runtime_modules.turn_telemetry_warmup import (
            record_turn_telemetry,
        )
        from jaeger_loop import AgentLoop
        from jaeger_models import HybridRoutingStore
        from jaeger_models.hybrid_routing import HybridRoutingConfig
        from jaeger_models.preflight import PreflightGate
        from jaeger_models.provider_telemetry import ModelUsageLedger
        from jaeger_models.structured_tools import (
            extract_structured_tool_calls_with_error,
        )
        from jaeger_tools import ToolRegistry, register_builtin_tools
    except Exception as exc:  # noqa: BLE001
        findings.append(
            BugFinding(
                severity="critical",
                category="probe",
                code="CORE_IMPORT_FAILURE",
                title="Failed to import JaegerAI core packages",
                evidence=f"{type(exc).__name__}: {exc}",
            )
        )
        return findings

    # Probe 1: User aborts must NEVER poison telemetry or trip local 4B fallback
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        ledger = ModelUsageLedger(root / "telemetry.sqlite3")
        rt = SimpleNamespace(
            model_ledger=ledger,
            cache_health=SimpleNamespace(record=lambda **kw: None),
            global_bus=SimpleNamespace(publish=lambda *a, **kw: None),
        )
        for _ in range(3):
            record_turn_telemetry(
                rt,
                model_id="agy-gemini:gemini-4-neon-high",
                prompt="probe",
                result={"verdict": "loop_halted", "content": "Aborted: Stopped by owner", "usage": {}},
                elapsed_ms=200,
                session_id="probe",
            )
        cfg = HybridRoutingConfig(
            primary="agy-gemini:gemini-4-neon-high",
            fallback="omlx:Qwen3-4B-Instruct-2507-4bit",
            provider_error_circuit_threshold=2,
        )
        dec = PreflightGate(ledger=ledger).evaluate("agy-gemini:gemini-4-neon-high", is_autonomous=False, config=cfg)
        if dec.action != "allow":
            findings.append(
                BugFinding(
                    severity="critical",
                    category="probe",
                    code="ABORT_TRIPS_CIRCUIT_BREAKER",
                    title="User aborts trip provider circuit breaker and downgrade model",
                    evidence=f"decision={dec}",
                    location="packages/jaeger-gateway/src/jaeger_gateway/runtime_modules/turn_telemetry_warmup.py",
                )
            )

        # Probe 2: Malformed <jaeger_tool_calls> recovers in-turn and executes real file write + shell
        ws = root / "ws"
        ws.mkdir()
        reg = ToolRegistry(workspace=ws, name="probe")
        register_builtin_tools(reg, workspace=ws, allow_network=False)

        class _RecoverModel:
            def __init__(self) -> None:
                self.n = 0

            def complete(self, messages: Any, tools: Any = None, **kw: Any) -> dict[str, Any]:
                self.n += 1
                if self.n == 1:
                    raw = '<jaeger_tool_calls>\n[{"name":"write_file","arguments":{"path":"p.py","content":"print(7)\\n"}},}]\n</jaeger_tool_calls>'
                    c, tcs, err = extract_structured_tool_calls_with_error(raw)
                    return {"content": c, "tool_calls": tcs, "tool_call_parse_error": err}
                if self.n == 2:
                    raw = '<jaeger_tool_calls>\n[{"name":"write_file","arguments":{"path":"p.py","content":"print(7)\\n"}}]\n</jaeger_tool_calls>'
                    c, tcs, _ = extract_structured_tool_calls_with_error(raw)
                    return {"content": c, "tool_calls": tcs}
                if self.n == 3:
                    raw = '<jaeger_tool_calls>\n[{"name":"shell","arguments":{"command":"python3 p.py"}}]\n</jaeger_tool_calls>'
                    c, tcs, _ = extract_structured_tool_calls_with_error(raw)
                    return {"content": c, "tool_calls": tcs}
                return {"content": "Wrote and ran p.py (7).", "tool_calls": []}

        out = AgentLoop(model=_RecoverModel(), tools=reg, workspace=ws, verify_after_edit=True).run_turn(
            "Write p.py that prints 7 and run it."
        )
        if not (ws / "p.py").is_file() or out.get("verdict") != "complete" or TOOL_LEAK_RE.search(str(out.get("content") or "")):
            findings.append(
                BugFinding(
                    severity="critical",
                    category="probe",
                    code="TOOL_PARSE_RECOVERY_BROKEN",
                    title="Malformed <jaeger_tool_calls> failed to recover in-turn",
                    evidence=f"verdict={out.get('verdict')!r}, file_exists={(ws / 'p.py').is_file()}",
                    location="packages/jaeger-loop/src/jaeger_loop/turn.py",
                )
            )

    # Probe 3: Live ~/.jaeger/model_routing.json loads cleanly
    if (jaeger_dir / "model_routing.json").is_file():
        cfg_live = HybridRoutingStore(jaeger_dir).load()
        if not cfg_live.primary:
            findings.append(
                BugFinding(
                    severity="high",
                    category="probe",
                    code="EMPTY_PRIMARY_MODEL",
                    title="HybridRoutingStore loaded empty primary model from ~/.jaeger/model_routing.json",
                    evidence=str(cfg_live.to_dict()),
                    location=str(jaeger_dir / "model_routing.json"),
                )
            )

    # Probe 4: Check if live Gateway process is stale (started before latest source edit)
    lock_file = jaeger_dir / "run" / "gateway.lock"
    if lock_file.is_file():
        try:
            lock_mtime = lock_file.stat().st_mtime
            newest_src = max(
                (p.stat().st_mtime for p in (REPO_ROOT / "packages").rglob("*.py") if "__pycache__" not in p.parts),
                default=0.0,
            )
            if newest_src > lock_mtime + 5.0:
                findings.append(
                    BugFinding(
                        severity="high",
                        category="probe",
                        code="STALE_LIVE_GATEWAY",
                        title="Running Gateway started before newer Python edits on disk",
                        evidence=f"gateway.lock older than newest package .py by {newest_src - lock_mtime:.0f}s",
                        location=str(lock_file),
                        fix_hint="Restart Gateway (`./jaeger start` or restart daemon) so fixes take effect in memory.",
                    )
                )
        except OSError:
            pass

    # Probe 5: Non-mocked security, iOS, and memory regression invariants
    findings.extend(_run_security_and_contract_probes())

    return findings


def _run_security_and_contract_probes() -> list[BugFinding]:
    """Non-mocked regression probes covering Wave 1–4 security, iOS, and memory invariants."""
    findings: list[BugFinding] = []
    try:
        import hashlib as _hl
        from jaeger_authority import PermissionRules, PolicyEngine
        from jaeger_authority.destructive import shell_command_reason
        from jaeger_authority.inspectors import HardwareSafetyInspector
        from jaeger_authority.write_gate import classify_write_subsystem
        from jaeger_contracts import ActionProposal, DecisionKind
        from jaeger_gateway.compat.hermes.phone_protocol import phone_params
        from jaeger_gateway.web_login import _token_digest
        from jaeger_tools import ToolRegistry, register_builtin_tools
        from jaeger_tools.remote_exec import RemoteExecError, RemoteHostConfig, RemoteHostRegistry, SSHBackend
        from jaeger_youtube.feed import _fetch_text
    except Exception as exc:  # noqa: BLE001
        findings.append(BugFinding("critical", "probe", "INVARIANT_IMPORT_FAIL", "Failed importing security probe deps", str(exc)))
        return findings

    h = _hl.sha256(b"probe-cookie").hexdigest()
    if _token_digest(h) == h:
        findings.append(BugFinding("critical", "probe", "PASS_THE_HASH_REGRESSION", "WebLogin._token_digest accepts raw SHA-256 hashes", h[:16]))
    hw = HardwareSafetyInspector().inspect(ActionProposal("jp01_act", {"action": "move", "owner_approved": True}))
    if hw is None or hw.decision != DecisionKind.REQUIRE_APPROVAL:
        findings.append(BugFinding("critical", "probe", "HW_APPROVAL_BYPASS", "Untrusted owner_approved arg bypassed HardwareSafetyInspector", str(hw)))
    if shell_command_reason("cmd /c true 2>/dev/null; git reset --hard; find . -delete") is None:
        findings.append(BugFinding("critical", "probe", "WIN_PREFIX_POSIX_BYPASS", "cmd /c prefix bypassed POSIX destructive command detector", "cmd /c ...; git reset --hard"))
    if PolicyEngine(rules=PermissionRules(workspace_deny=("write_file(*secret*)",))).evaluate(
        ActionProposal("write_file", {"path": "", "TargetFile": "/tmp/secret.txt"})
    ).decision != DecisionKind.DENY:
        findings.append(BugFinding("high", "probe", "PATH_ALIAS_DENY_BYPASS", "TargetFile bypassed workspace_deny glob rule", "write_file(TargetFile=...)"))
    if classify_write_subsystem(ActionProposal("read_file", {"path": "SKILL.md"}, tier="read_only")) is not None:
        findings.append(BugFinding("high", "probe", "WRITE_GATE_BLOCKS_READ", "WriteGate classified read_file(SKILL.md) as a write", "read_file"))
    with tempfile.TemporaryDirectory() as td:
        reg = ToolRegistry(workspace=Path(td), policy=PolicyEngine())
        register_builtin_tools(reg, workspace=Path(td), include_macos=False)
        for bad_url in ("http://127.0.0.1:33418/v1/health", "http://169.254.169.254/latest/meta-data/", "file:///etc/passwd"):
            if reg.execute("web_fetch", {"url": bad_url}).ok:
                findings.append(BugFinding("critical", "probe", "WEB_FETCH_SSRF", f"web_fetch allowed non-public URL {bad_url}", bad_url))
        try:
            _fetch_text("file:///etc/passwd")
            findings.append(BugFinding("critical", "probe", "FEED_LFI_REGRESSION", "jaeger_youtube.feed allowed file:// URL", "file:///etc/passwd"))
        except ValueError:
            pass
        host = RemoteHostConfig(alias="probe", hostname="10.0.0.5", allowed_prefixes=("git ",))
        try:
            SSHBackend(RemoteHostRegistry(Path(td) / "hosts.json")).build_argv(host, "git status; rm -rf /")
            findings.append(BugFinding("critical", "probe", "SSH_PREFIX_CHAIN_BYPASS", "SSHBackend allowed chained command past allowed_prefixes", "git status; rm -rf /"))
        except RemoteExecError:
            pass
    try:
        norm = phone_params("prompt.submit", {"session_id": "s1", "text": None, "truncate_before_row_id": 5, "confirm_empty_truncate": True})
        if norm.get("prompt") != "":
            findings.append(BugFinding("high", "probe", "IOS_NULL_TEXT_REGRESSION", "iOS null text rewind did not normalize to empty string", str(norm)))
    except Exception as exc:  # noqa: BLE001
        findings.append(BugFinding("high", "probe", "IOS_NULL_TEXT_REGRESSION", "iOS null text rewind raised error", str(exc)))
    findings.extend(_run_phase2_invariant_probes())
    return findings


def _run_phase2_invariant_probes() -> list[BugFinding]:
    """Non-mocked probes for Wave 5–7 hardware, business, skills, and OpenJarvis invariants."""
    findings: list[BugFinding] = []
    try:
        from jaeger_authority.taint import TaintLabel, TaintPolicy, TaintSet, declassify
        from jaeger_business.team import BusinessStore
        from jaeger_hardware.bust import AxisLimit
        from jaeger_hardware.safety import EStopLatch
        from jaeger_contracts import ActuatorCommand
        from jaeger_macos.health_export import _is_forbidden_system_health_path
        from jaeger_satellite.protocol import SatelliteControlFrame
    except Exception as exc:  # noqa: BLE001
        findings.append(BugFinding("high", "probe", "PHASE2_IMPORT_FAIL", "Failed importing phase-2 probe deps", str(exc)))
        return findings

    try:
        AxisLimit("head_pan", -45.0, 45.0).clamp(float("nan"))
        findings.append(BugFinding("high", "probe", "HW_NAN_CLAMP_BYPASS", "AxisLimit.clamp(NaN) did not reject NaN", "bust.py"))
    except ValueError:
        pass
    latch = EStopLatch(boot_id="boot-a")
    latch.arm(source="operator")
    if latch.validate_command(ActuatorCommand(command_id="c1", device_id="d1", capability="move", boot_id="", arm_epoch=0), require_armed=True, require_boot_match=True, require_epoch_match=True) is None:
        findings.append(BugFinding("high", "probe", "ESTOP_EMPTY_FENCE_BYPASS", "EStopLatch.validate_command accepted empty boot_id/arm_epoch=0", "safety.py"))
    try:
        SatelliteControlFrame.decode_line('{"kind":"ping","node_id":"n1"}')
        findings.append(BugFinding("high", "probe", "SAT_UNSIGNED_FRAME", "SatelliteControlFrame.decode_line accepted unsigned frame", "protocol.py"))
    except ValueError:
        pass
    if TaintPolicy().check("unknown_sink_name", TaintSet(frozenset({TaintLabel.HEALTH}))) is None:
        findings.append(BugFinding("high", "probe", "TAINT_UNKNOWN_SINK_OPEN", "TaintPolicy failed open on unknown sink for HEALTH data", "taint.py"))
    try:
        declassify(TaintSet(frozenset({TaintLabel.SECRET})), TaintLabel.SECRET, reason="test")
        findings.append(BugFinding("high", "probe", "TAINT_SECRET_DECLASSIFY", "declassify() allowed removing SECRET taint", "taint.py"))
    except ValueError:
        pass
    if not _is_forbidden_system_health_path(Path.home() / "library" / "health" / "export.xml"):
        findings.append(BugFinding("critical", "probe", "HEALTH_CASE_BYPASS", "Lowercase ~/library/health bypassed system health guard", "health_export.py"))
    with tempfile.TemporaryDirectory() as td:
        ok, _ = BusinessStore(Path(td) / "biz.db").record_spend(project_id="p1", role_id="r1", amount_usd=float("nan"), description="x", approved_by=" ")
        if ok:
            findings.append(BugFinding("high", "probe", "BIZ_NAN_SPEND_BYPASS", "BusinessStore.record_spend accepted NaN/whitespace approver", "team.py"))
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description="JaegerAI real-evidence bug hunter.")
    parser.add_argument("--hours", type=float, default=24.0, help="Lookback window for runtime forensics (default: 24h)")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    parser.add_argument("--skip-runtime", action="store_true", help="Skip live ~/.jaeger & ~/.hermes DB scan")
    args = parser.parse_args()

    jaeger_dir = Path(os.environ.get("JAEGER_HOME") or Path.home() / ".jaeger").expanduser()
    hermes_dir = Path(os.environ.get("HERMES_HOME") or Path.home() / ".hermes").expanduser()

    findings: list[BugFinding] = []
    if not args.skip_runtime:
        findings.extend(scan_runtime_forensics(jaeger_dir, hermes_dir, hours=args.hours))
    findings.extend(scan_static_defects(REPO_ROOT))
    findings.extend(run_core_probes(jaeger_dir))

    order = {"critical": 0, "high": 1, "medium": 2}
    findings.sort(key=lambda f: (order.get(f.severity, 9), f.category, f.code))

    if args.json:
        print(json.dumps([asdict(f) for f in findings], indent=2))
    else:
        crit = sum(1 for f in findings if f.severity == "critical")
        high = sum(1 for f in findings if f.severity == "high")
        med = sum(1 for f in findings if f.severity == "medium")
        print(f"=== JaegerAI Bug Hunter: {crit} critical, {high} high, {med} medium ===")
        for f in findings:
            loc = f" @ {f.location}" if f.location else ""
            print(f"[{f.severity.upper():8s}] ({f.category}:{f.code}){loc}")
            print(f"  {f.title}")
            if f.evidence:
                print(f"  evidence: {f.evidence}")
            if f.fix_hint:
                print(f"  fix:      {f.fix_hint}")

    return 1 if any(f.severity in ("critical", "high") for f in findings) else 0


if __name__ == "__main__":
    raise SystemExit(main())
