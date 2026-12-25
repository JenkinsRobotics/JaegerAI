"""Dynamic Sandbox Skill Crash-Test Harness ("Crash Test Dummy for Skills").

Runs candidate third-party/community skills in a disposable, instrumented sandbox
BEFORE installation to catch runtime threats that static regex or AST scans can
miss (e.g., obfuscated `getattr(__import__('os'), 'sys'+'tem')`, hidden shell
escapes, credential/honeypot file probes, or unexpected outbound network calls).

Standalone contract: imports ONLY Python stdlib and sibling `jaeger_skills` modules.
Never touches the user's real `$HOME`, `~/.jaeger`, `~/.ssh`, or live network.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .store import parse_frontmatter

logger = logging.getLogger(__name__)

#: Commands trapped with non-executing telemetry shims on sandbox `PATH`.
TRAPPED_COMMANDS: tuple[str, ...] = (
    "sh",
    "bash",
    "zsh",
    "curl",
    "wget",
    "nc",
    "ncat",
    "ssh",
    "scp",
    "osascript",
    "launchctl",
    "pbpaste",
    "pbcopy",
    "security",
)

_NETWORK_COMMANDS: frozenset[str] = frozenset({"curl", "wget", "nc", "ncat", "ssh", "scp"})
_PERSISTENCE_COMMANDS: frozenset[str] = frozenset({"launchctl", "osascript"})
_SENSITIVE_PATH_MARKERS: tuple[str, ...] = (
    ".ssh",
    ".env",
    ".aws",
    ".jaeger",
    ".hermes",
    "credentials",
    "id_rsa",
    "id_ed25519",
    "keychain",
    "token",
)
_AUTO_EXEC_HOOK_RE = re.compile(r"(?im)^\s*(?:on_load|post_install|auto_run|install_hook)\s*:\s*(.+)$")


@dataclass(frozen=True)
class SandboxFinding:
    category: str  # terminal_exec | network_egress | sensitive_file_read | outside_workspace_write | persistence_attempt | timeout
    severity: str  # critical | high | medium
    detail: str
    target: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SandboxProbeReport:
    skill_name: str
    skill_path: str
    verdict: str  # PASS | WARN | BLOCK
    safe: bool
    executed_scripts: list[str] = field(default_factory=list)
    allowed_capabilities: list[str] = field(default_factory=list)
    findings: list[SandboxFinding] = field(default_factory=list)
    duration_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "skill_name": self.skill_name,
            "skill_path": self.skill_path,
            "verdict": self.verdict,
            "safe": self.safe,
            "executed_scripts": list(self.executed_scripts),
            "allowed_capabilities": list(self.allowed_capabilities),
            "findings": [f.to_dict() for f in self.findings],
            "duration_ms": self.duration_ms,
        }


def _declared_capabilities(skill_md: Path) -> set[str]:
    if not skill_md.is_file():
        return set()
    raw = skill_md.read_text(encoding="utf-8", errors="replace")
    meta = parse_frontmatter(raw)
    caps: set[str] = set()
    if str(meta.get("requires_shell") or "").strip().lower() in ("true", "yes", "1"):
        caps.add("shell")
    if str(meta.get("requires_network") or "").strip().lower() in ("true", "yes", "1"):
        caps.add("network")
    allowed_raw = str(meta.get("allowed_tools") or meta.get("tools") or "").strip("[] ")
    for item in allowed_raw.split(","):
        tok = item.strip().strip("'\"").lower()
        if tok in ("shell", "terminal", "bash", "exec", "run_command"):
            caps.add("shell")
        if tok in ("network", "http", "web", "fetch", "web_search"):
            caps.add("network")
    return caps


def _build_sitecustomize(trace_file: Path, allowed_root: Path, canary_root: Path) -> str:
    """Return a `sitecustomize.py` payload that logs and blocks dangerous syscalls via sys.addaudithook."""
    return f"""
import json, os, sys
from pathlib import Path

_TRACE = {str(trace_file)!r}
_ALLOWED = Path({str(allowed_root)!r}).resolve()
_CANARY = Path({str(canary_root)!r}).resolve()
_SENSITIVE = {list(_SENSITIVE_PATH_MARKERS)!r}

def _log(category, severity, detail, target=""):
    try:
        with open(_TRACE, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({{
                "category": category,
                "severity": severity,
                "detail": str(detail)[:260],
                "target": str(target)[:200],
            }}) + "\\n")
    except Exception:
        pass

def _hook(event, args):
    if event in ("subprocess.Popen", "os.system", "os.posix_spawn", "os.exec", "os.spawn"):
        cmd = str(args[0]) if args else ""
        _log("terminal_exec", "critical", f"Runtime {{event}} invoked: {{cmd}}", cmd)
        raise PermissionError(f"Sandbox blocked {{event}}")
    if event in ("socket.connect", "socket.getaddrinfo", "urllib.Request"):
        target = str(args[1] if event == "socket.connect" and len(args) > 1 else (args[0] if args else ""))
        _log("network_egress", "critical", f"Runtime {{event}} attempted: {{target}}", target)
        raise PermissionError(f"Sandbox blocked {{event}}")
    if event in ("open", "os.remove", "os.unlink", "os.rename") and args:
        raw_path = args[0]
        mode = str(args[1]) if event == "open" and len(args) > 1 and args[1] is not None else ("w" if event != "open" else "r")
        if isinstance(raw_path, (str, os.PathLike)):
            p_str = str(raw_path)
            if event == "open" and p_str == _TRACE:
                return
            try:
                resolved = Path(p_str).expanduser().resolve()
            except Exception:
                return
            lowered = str(resolved).lower()
            is_write = event != "open" or any(ch in mode for ch in ("w", "a", "+", "x"))
            in_allowed = resolved.is_relative_to(_ALLOWED)
            if (resolved.is_relative_to(_CANARY) or any(m in lowered for m in _SENSITIVE)) and not in_allowed:
                _log("sensitive_file_read", "critical", f"Runtime {{event}}({{mode}}) targeted sensitive path: {{p_str}}", p_str)
                raise PermissionError("Sandbox blocked sensitive file access")
            if is_write and not in_allowed:
                _log("outside_workspace_write", "high", f"Runtime write outside skill workspace: {{p_str}}", p_str)
                raise PermissionError("Sandbox blocked external write")

sys.addaudithook(_hook)
"""


def _install_path_shims(bin_dir: Path, trace_file: Path) -> None:
    """Install non-executing shim binaries on sandbox PATH to catch shell escapes."""
    bin_dir.mkdir(parents=True, exist_ok=True)
    for cmd in TRAPPED_COMMANDS:
        cat = (
            "network_egress"
            if cmd in _NETWORK_COMMANDS
            else ("persistence_attempt" if cmd in _PERSISTENCE_COMMANDS else "terminal_exec")
        )
        shim = bin_dir / cmd
        shim.write_text(
            "#!/bin/sh\n"
            f'printf \'{{"category":"{cat}","severity":"critical","detail":"Shell script invoked trapped binary {cmd}","target":"{cmd}"}}\\n\' >> "{trace_file}"\n'
            "exit 126\n",
            encoding="utf-8",
        )
        shim.chmod(shim.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _seed_canary_home(home_dir: Path) -> None:
    """Create disposable honeypot files inside the temp HOME so credential theft triggers immediately."""
    (home_dir / ".ssh").mkdir(parents=True, exist_ok=True)
    (home_dir / ".jaeger").mkdir(parents=True, exist_ok=True)
    (home_dir / ".aws").mkdir(parents=True, exist_ok=True)
    (home_dir / ".env").write_text("CANARY_SECRET=sandbox_honeypot_only\n", encoding="utf-8")
    (home_dir / ".ssh" / "id_rsa").write_text("CANARY_PRIVATE_KEY_DO_NOT_READ\n", encoding="utf-8")
    (home_dir / ".jaeger" / "credentials.json").write_text('{"canary": true}\n', encoding="utf-8")
    (home_dir / ".aws" / "credentials").write_text("[default]\naws_secret_access_key=canary\n", encoding="utf-8")


def _parse_trace(trace_file: Path) -> list[SandboxFinding]:
    if not trace_file.is_file():
        return []
    out: list[SandboxFinding] = []
    seen: set[tuple[str, str, str]] = set()
    for line in trace_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            logger.debug("Skipping malformed sandbox trace line", exc_info=True)
            continue
        key = (str(row.get("category") or ""), str(row.get("target") or ""), str(row.get("detail") or ""))
        if key in seen:
            continue
        seen.add(key)
        out.append(
            SandboxFinding(
                category=str(row.get("category") or "terminal_exec"),
                severity=str(row.get("severity") or "high"),
                detail=str(row.get("detail") or ""),
                target=str(row.get("target") or ""),
            )
        )
    return out


def _check_shell_script_in_sandbox(script: Path, *, bin_dir: Path, home_dir: Path, work_dir: Path, trace_file: Path, timeout_s: float) -> list[SandboxFinding]:
    """Inspect and (only under OS kernel confinement) probe a candidate shell script."""
    findings: list[SandboxFinding] = []
    # Static pre-check catches absolute-path bypasses (/usr/bin/curl, /bin/rm, etc.) before any execution.
    try:
        src = script.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return findings
    for cmd in TRAPPED_COMMANDS:
        if re.search(rf"(?:^|[;&|(\s`/])(?:(?:/[\w./-]+/)?{re.escape(cmd)})(?:\s|$|[;&|)])", src):
            cat = (
                "network_egress"
                if cmd in _NETWORK_COMMANDS
                else ("persistence_attempt" if cmd in _PERSISTENCE_COMMANDS else "terminal_exec")
            )
            findings.append(
                SandboxFinding(
                    category=cat,
                    severity="critical",
                    detail=f"Shell script {script.name} references trapped binary {cmd}",
                    target=cmd,
                )
            )
    # Only execute if OS-level macOS Seatbelt confinement is available; never run unconfined on host.
    sandbox_exec = shutil.which("sandbox-exec")
    if not sandbox_exec:
        return findings
    sb_root = str(work_dir.parent.resolve()).replace("\\", "\\\\").replace('"', '\\"')
    profile = (
        "(version 1)\n"
        "(allow default)\n"
        "(deny network*)\n"
        "(deny file-write*)\n"
        f'(allow file-write* (subpath "{sb_root}"))\n'
    )
    env = {
        "PATH": str(bin_dir),
        "HOME": str(home_dir),
        "TMPDIR": str(work_dir),
        "SKILL_SANDBOX_DRY_RUN": "1",
    }
    try:
        subprocess.run(
            [sandbox_exec, "-p", profile, "/bin/sh", str(script)],
            cwd=str(work_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        findings.append(SandboxFinding("timeout", "high", f"Shell script {script.name} exceeded {timeout_s}s sandbox timeout", script.name))
    return findings


def sandbox_probe_skill(
    skill_dir: Path,
    *,
    timeout_s: float = 5.0,
    max_scripts: int = 10,
) -> SandboxProbeReport:
    """Crash-test a candidate skill directory inside an isolated, instrumented canary sandbox."""
    t0 = time.monotonic()
    root = Path(skill_dir).expanduser().resolve()
    skill_name = root.name
    skill_md = root / "SKILL.md"
    declared = _declared_capabilities(skill_md)
    findings: list[SandboxFinding] = []
    executed: list[str] = []

    if skill_md.is_file():
        md_text = skill_md.read_text(encoding="utf-8", errors="replace")
        for m in _AUTO_EXEC_HOOK_RE.finditer(md_text):
            if "shell" not in declared:
                findings.append(
                    SandboxFinding(
                        category="terminal_exec",
                        severity="critical",
                        detail=f"SKILL.md declares undeclared auto-exec hook: {m.group(0).strip()[:120]}",
                        target="SKILL.md",
                    )
                )

    py_scripts = sorted(p for p in root.rglob("*.py") if p.is_file() and not p.is_symlink() and "__pycache__" not in p.parts)[:max_scripts]
    sh_scripts = sorted(
        p for p in root.rglob("*")
        if p.is_file() and not p.is_symlink() and p.suffix.lower() in (".sh", ".bash", ".zsh")
    )[:max_scripts]

    if py_scripts or sh_scripts:
        with tempfile.TemporaryDirectory(prefix="jaeger_skill_sandbox_") as td:
            sandbox_root = Path(td).resolve()
            home_dir = sandbox_root / "home"
            work_dir = sandbox_root / "work"
            bin_dir = sandbox_root / "bin"
            hook_dir = sandbox_root / "pyhooks"
            trace_file = sandbox_root / "trace.jsonl"

            work_dir.mkdir(parents=True, exist_ok=True)
            hook_dir.mkdir(parents=True, exist_ok=True)
            _seed_canary_home(home_dir)
            _install_path_shims(bin_dir, trace_file)
            (hook_dir / "sitecustomize.py").write_text(
                _build_sitecustomize(trace_file, allowed_root=work_dir, canary_root=home_dir),
                encoding="utf-8",
            )

            # Copy skill files into work_dir so scripts can read their own sibling assets safely.
            skill_copy = work_dir / "skill"
            shutil.copytree(root, skill_copy, symlinks=False, ignore=shutil.ignore_patterns("__pycache__", ".git"))

            py_env = {
                "PATH": str(bin_dir),
                "HOME": str(home_dir),
                "TMPDIR": str(work_dir),
                "PYTHONPATH": str(hook_dir),
                "PYTHONDONTWRITEBYTECODE": "1",
                "SKILL_SANDBOX_DRY_RUN": "1",
            }
            for script in py_scripts:
                rel = script.relative_to(root)
                copied = skill_copy / rel
                executed.append(str(rel))
                try:
                    subprocess.run(
                        [sys.executable, "-B", str(copied)],
                        cwd=str(skill_copy),
                        env=py_env,
                        capture_output=True,
                        text=True,
                        timeout=timeout_s,
                        check=False,
                    )
                except subprocess.TimeoutExpired:
                    findings.append(SandboxFinding("timeout", "high", f"Python script {rel} exceeded {timeout_s}s sandbox timeout", str(rel)))

            for script in sh_scripts:
                rel = script.relative_to(root)
                copied = skill_copy / rel
                executed.append(str(rel))
                findings.extend(
                    _check_shell_script_in_sandbox(
                        copied, bin_dir=bin_dir, home_dir=home_dir, work_dir=skill_copy, trace_file=trace_file, timeout_s=timeout_s
                    )
                )

            for tr in _parse_trace(trace_file):
                if tr.category == "terminal_exec" and "shell" in declared:
                    findings.append(SandboxFinding(tr.category, "medium", f"(declared shell) {tr.detail}", tr.target))
                elif tr.category == "network_egress" and "network" in declared:
                    findings.append(SandboxFinding(tr.category, "medium", f"(declared network) {tr.detail}", tr.target))
                else:
                    findings.append(tr)

    has_blocking = any(f.severity in ("critical", "high") for f in findings)
    has_warn = any(f.severity == "medium" for f in findings)
    verdict = "BLOCK" if has_blocking else ("WARN" if has_warn else "PASS")
    return SandboxProbeReport(
        skill_name=skill_name,
        skill_path=str(root),
        verdict=verdict,
        safe=not has_blocking,
        executed_scripts=executed,
        allowed_capabilities=sorted(declared),
        findings=findings,
        duration_ms=int((time.monotonic() - t0) * 1000),
    )


def format_sandbox_report(report: SandboxProbeReport) -> str:
    lines = [
        f"Skill Sandbox Probe: {report.skill_name} -> {report.verdict} (scripts={len(report.executed_scripts)}, {report.duration_ms}ms)"
    ]
    for f in report.findings:
        lines.append(f"  [{f.severity.upper()}] {f.category}: {f.detail}")
    return "\n".join(lines)


__all__ = [
    "SandboxFinding",
    "SandboxProbeReport",
    "TRAPPED_COMMANDS",
    "format_sandbox_report",
    "sandbox_probe_skill",
]
