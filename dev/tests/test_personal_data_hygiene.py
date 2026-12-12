"""CI guard enforcing AGENTS.md Golden Rule 5: zero hardcoded personal data, paths, or machine IPs."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

# Patterns that MUST NEVER appear in tracked runtime/platform source code.
FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("personal_mac_home", re.compile(r"/Users/(?!Shared\b|test\b|me\b|foo\b|x\b|t\b|jaeger-test-home\b|\.\.\.)[A-Za-z][A-Za-z0-9_.-]{2,}")),
    ("personal_win_home", re.compile(r"C:\\\\?Users\\\\?(?!Public\b|Default\b|test\b|example\b)[A-Za-z][A-Za-z0-9_.-]{2,}", re.I)),
    ("personal_lan_ip", re.compile(r"\b10\.15\.0\.\d+\b")),
    ("personal_tailnet_ip", re.compile(r"\b100\.(?:74|78)\.\d+\.\d+\b")),
    ("personal_hostname", re.compile(r"\b(?:RackPC001|SpiralMK)\b", re.I)),
    ("personal_narrative", re.compile(r"\b(?:Egypt\s+2026|Matthew\s+Walks|matthewjenkins|annanaki|annunaki)\b", re.I)),
)

SCANNED_PREFIXES = ("packages/", "jaeger_ai/", "scripts/")
SCANNED_SUFFIXES = (".py", ".ts", ".tsx", ".js", ".mjs", ".sh", ".ps1", ".cmd", ".yaml", ".yml", ".toml")


def _tracked_source_files() -> list[Path]:
    proc = subprocess.run(
        ["git", "ls-files"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=True,
    )
    out: list[Path] = []
    for rel in proc.stdout.splitlines():
        guide = rel.startswith(".agents/") and rel.endswith(".md")
        if not guide and not rel.startswith(SCANNED_PREFIXES):
            continue
        if "/tests/" in rel or rel.endswith((".test.ts", ".test.tsx", ".spec.ts")):
            continue
        if not guide and not rel.endswith(SCANNED_SUFFIXES):
            continue
        p = REPO_ROOT / rel
        if p.is_file():
            out.append(p)
    return out


def test_no_hardcoded_personal_data_or_machine_paths_in_platform_code() -> None:
    violations: list[str] = []
    for path in _tracked_source_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        for label, pattern in FORBIDDEN_PATTERNS:
            for match in pattern.finditer(text):
                line_no = text.count("\n", 0, match.start()) + 1
                violations.append(f"{rel}:{line_no} [{label}]")
    assert not violations, "Hardcoded personal data/paths found in platform code:\n" + "\n".join(violations[:25])
