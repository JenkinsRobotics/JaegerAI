#!/usr/bin/env python3
"""
Certify a newly forged Jaeger/Agent skill:
  1. Validates SKILL.md with jaeger_skills.skill_linter (0 warnings required)
  2. Scans the entire skill folder with jaeger_skills.skills_guard (verdict == 'safe')
  3. Optionally executes the skill's --self-test command
  4. Optionally syncs to repo skills/ and shared user agent skill directories
"""
import argparse
import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from jaeger_skills import skill_linter, skills_guard


def copy_tree(src: Path, dst: Path):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst)


def main():
    ap = argparse.ArgumentParser(description="Lint, security-scan, self-test, and distribute a skill")
    ap.add_argument("--skill", required=True, help="Path to skill directory containing SKILL.md")
    ap.add_argument("--self-test-cmd", default=None, help="Optional shell-free command string to self-test the skill")
    ap.add_argument("--sync-repo", action="store_true", help="Sync certified skill to <repo>/skills/<name>")
    ap.add_argument("--sync-user", action="store_true", help="Sync certified skill to ~/.jaeger, ~/.agents, ~/.gemini/config, ~/.hermes skills")
    args = ap.parse_args()

    skill_dir = Path(args.skill).expanduser().resolve()
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.is_file():
        print(f"FAIL: SKILL.md not found in {skill_dir}", file=sys.stderr)
        sys.exit(2)

    # 1. Structural & convention lint
    findings = list(skill_linter.lint_skill(skill_md))
    if findings:
        print(f"FAIL: skill_linter reported {len(findings)} finding(s):", file=sys.stderr)
        for f in findings:
            print(f"  - [{f.severity}] {f.rule}: {f.message}", file=sys.stderr)
        sys.exit(1)
    print(f"[PASS] skill_linter: 0 findings ({skill_dir.name})")

    # 2. Security guard scan
    guard = skills_guard.scan_skill(skill_dir)
    if guard.verdict != "safe":
        print(f"FAIL: skills_guard verdict={guard.verdict}", file=sys.stderr)
        for f in getattr(guard, "findings", []):
            print(f"  - {f}", file=sys.stderr)
        sys.exit(1)
    print(f"[PASS] skills_guard: verdict=safe ({skill_dir.name})")

    # 3. Optional self-test command
    if args.self_test_cmd:
        cmd = shlex.split(args.self_test_cmd)
        print(f"[RUN] self-test: {' '.join(cmd)}")
        proc = subprocess.run(cmd)
        if proc.returncode != 0:
            print(f"FAIL: self-test exited {proc.returncode}", file=sys.stderr)
            sys.exit(proc.returncode)
        print("[PASS] self-test passed")

    # 4. Optional sync to repo skills/
    if args.sync_repo:
        repo_skills = Path.cwd() / "skills" / skill_dir.name
        if repo_skills.resolve() != skill_dir:
            copy_tree(skill_dir, repo_skills)
            print(f"[SYNC] {repo_skills}")

    # 5. Optional sync to shared user agent skill directories
    if args.sync_user:
        home = Path.home()
        targets = [
            home / ".jaeger" / "skills" / skill_dir.name,
            home / ".agents" / "skills" / skill_dir.name,
            home / ".gemini" / "config" / "skills" / skill_dir.name,
            home / ".hermes" / "skills" / skill_dir.name,
        ]
        for t in targets:
            copy_tree(skill_dir, t)
            print(f"[SYNC] {t}")

    print(f"\nCERTIFIED: {skill_dir.name} ✓")


if __name__ == "__main__":
    main()
