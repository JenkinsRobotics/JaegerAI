#!/usr/bin/env python3
"""Render or verify JaegerAI's committed prompt & toolset surface snapshots.

Committed snapshot directory:
  dev/tests/fixtures/prompt_surface/
    - core_prompt.txt
    - domain_prompts.json
    - toolsets_surface.json

Any intentional change to core prompt rules or default domain toolsets must
regenerate this snapshot (`python scripts/prompt_surface.py render`) so the
exact prompt and tool-surface diff shows up cleanly in code review.
"""

from __future__ import annotations

import argparse
import filecmp
import json
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT_DIR = REPO_ROOT / "dev" / "tests" / "fixtures" / "prompt_surface"

for rel in (
    "packages/jaeger-gateway/src",
    "packages/jaeger-loop/src",
    "packages/jaeger-contracts/src",
):
    candidate = str(REPO_ROOT / rel)
    if candidate not in sys.path:
        sys.path.insert(0, candidate)


def render(out_dir: Path = SNAPSHOT_DIR) -> int:
    """Render deterministic LF prompt & toolset surface snapshots into `out_dir`."""
    from jaeger_gateway.prompt_composer import compose_core_prompt, compose_domain_prompt
    from jaeger_loop.toolsets import DEFAULT_DOMAIN_TOOLSETS

    out_dir.mkdir(parents=True, exist_ok=True)

    core_prompt = compose_core_prompt().replace("\r\n", "\n").rstrip("\n") + "\n"
    (out_dir / "core_prompt.txt").write_bytes(core_prompt.encode("utf-8"))

    by_name = {ts.name: ts for ts in DEFAULT_DOMAIN_TOOLSETS}
    core_tools = set(by_name["core_chat"].exact_tools) if "core_chat" in by_name else set()

    domain_prompts: dict[str, str] = {}
    toolsets_payload: list[dict[str, object]] = []
    for ts in DEFAULT_DOMAIN_TOOLSETS:
        active = tuple(sorted(core_tools | set(ts.exact_tools)))
        domain_prompts[ts.name] = compose_domain_prompt((ts.name,), active_tools=active)
        toolsets_payload.append(
            {
                "name": ts.name,
                "description": ts.description,
                "exact_tools": list(ts.exact_tools),
                "prefixes": list(ts.prefixes),
            }
        )

    surface_summary = {
        "schema_version": 1,
        "core_chat_tools": sorted(core_tools),
        "domain_toolsets": toolsets_payload,
    }

    (out_dir / "domain_prompts.json").write_bytes(
        (json.dumps(domain_prompts, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    )
    (out_dir / "toolsets_surface.json").write_bytes(
        (json.dumps(surface_summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")
    )
    return 0


def diff_trees(left: Path, right: Path) -> list[str]:
    if not left.is_dir():
        return [f"missing snapshot directory: {left}"]
    cmp = filecmp.dircmp(left, right)
    diffs = [f"only in committed: {name}" for name in sorted(cmp.left_only)]
    diffs += [f"not committed: {name}" for name in sorted(cmp.right_only)]
    _, mismatch, errors = filecmp.cmpfiles(left, right, sorted(cmp.common_files), shallow=False)
    diffs += [f"stale: {name}" for name in sorted(mismatch + errors)]
    for sub in sorted(cmp.common_dirs):
        diffs += [f"{sub}/{item}" for item in diff_trees(left / sub, right / sub)]
    return diffs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render or check JaegerAI prompt surface snapshots.")
    parser.add_argument("action", choices=("render", "check"), default="check", nargs="?")
    parser.add_argument("--dir", type=Path, default=SNAPSHOT_DIR, help="Snapshot directory.")
    args = parser.parse_args(argv)

    if args.action == "render":
        render(args.dir)
        print(f"[prompt_surface] Rendered snapshots to {args.dir}")
        return 0

    with tempfile.TemporaryDirectory(prefix="jaeger_prompt_surface_") as tmp:
        rendered = Path(tmp) / "prompt_surface"
        render(rendered)
        diffs = diff_trees(args.dir, rendered)
        if diffs:
            print(
                "[prompt_surface] DRIFT DETECTED. Regenerate and review with:\n"
                "  python scripts/prompt_surface.py render\n"
                + "\n".join(f"  - {d}" for d in diffs),
                file=sys.stderr,
            )
            return 1
    print(f"[prompt_surface] OK ({args.dir} matches live prompt & toolset surface)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
