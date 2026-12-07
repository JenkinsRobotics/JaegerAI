"""Pre-bundled verified starter SKILL.md pack for fresh JaegerAI installations.

Gives every new user instant Day-1 competence out of the box (no blank-slate
tinkering) while remaining 100% user-owned: skills are copied into
`<state_dir>/skills/<name>/SKILL.md` only if missing (never overwriting user edits).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .store import validate_skill_markdown

__all__ = ["STARTER_SKILLS", "ensure_starter_skills"]

STARTER_SKILLS: dict[str, str] = {
    "morning-briefing": """---
name: morning-briefing
description: Deliver a concise daily status brief covering goals, scheduled jobs, memory notes, and recent autonomous actions.
---

# Morning Briefing

1. Inspect persistent goals (`persistent_goals`), scheduled jobs (`list_scheduled_jobs`), and recent memory facts (`memory_list`).
2. Summarize what changed since the owner's last session in 3–5 crisp bullets.
3. Highlight anything awaiting owner approval and ask what to focus on first.
""",
    "code-debug-verify": """---
name: code-debug-verify
description: Systematically reproduce a bug with a failing real test, apply a minimal root-cause fix, and empirically verify end-to-end before claiming done.
---

# Code Debug & Verify (Systematic Debugging + Verification Before Completion)

1. **Reproduce before patching:** Read the failing code and tests (`read_file`, `search_files`), then reproduce the exact failure with a real command or failing test (`shell` / `execute_code`) — never guess from memory or mocks alone.
2. **Trace root cause:** Inspect the exact call site, data shape, and integration seam where the error originates rather than silencing exceptions or patching symptoms.
3. **Minimal targeted fix + regression test:** Apply the smallest clean edit (`edit_file` / `apply_patch`) and add a real regression test exercising the actual execution path (not a stubbed no-op).
4. **Verify empirically before reporting:** Re-run the targeted test, static checks (`ruff` / `pyright` / `tsc`), and full relevant suite. Report exact file paths, command results, and counts; never claim fixed without observed passing output.
""",
    "ui-e2e-audit": """---
name: ui-e2e-audit
description: Audit a live web UI end-to-end using browser automation (Chrome DevTools / Playwright MCP) plus API contract checks to catch real console, network, and layout bugs.
---

# UI End-to-End Audit

1. **Check live server & API health:** Verify the local UI and backend ports respond cleanly and inspect API payload shapes against frontend TypeScript types.
2. **Use the right verification harness:** For JaegerAI, run `bash scripts/verify.sh all` (canonical `~/.jaeger/venv` backend + frontend + hygiene) and `bash scripts/verify-studio-ui.sh` (runs Studio under its dedicated `~/.jaeger/venvs/studio-agent-1.6.1/bin/python` runtime for all Studio Playwright E2E specs — do NOT assume `jaeger_agent` is missing just because it lives in the separate Studio venv).
3. **Inspect rendered UI in a real browser:** Use connected browser MCP tools (`chrome_devtools` or `playwright`) to navigate every primary route/tab, take accessibility snapshots, click real interactive controls, and capture console errors plus non-2xx network responses.
4. **Check responsive layout:** Test both desktop and narrow/mobile viewports for horizontal overflow, clipped controls, and dead buttons.
5. **Verify after rebuild:** After patching UI code, rebuild (`jaeger_build(target='ui')`), reload the live page, and re-verify zero console/network errors before reporting completion.
""",
    "web-research-brief": """---
name: web-research-brief
description: Research a topic using web_search and web_fetch, verify claims against primary sources, and return concise takeaways.
---

# Web Research Brief

1. Run targeted queries with `web_search` and inspect primary documentation URLs with `web_fetch`.
2. Separate directly verified facts from assumptions or missing data.
3. Return a crisp summary with source links and clear next options.
""",
    "inbox-triage": """---
name: inbox-triage
description: Inspect macOS Apple Mail mailboxes, categorize clutter vs important threads, and move messages safely with owner confirmation.
---

# Inbox Triage

1. Discover configured accounts and mailboxes via `list_mailboxes`.
2. Summarize urgent vs low-priority messages without deleting anything silently.
3. Confirm target mailbox before calling `batch_move_mail`.
""",
    "goal-progress-check": """---
name: goal-progress-check
description: Review active multi-day persistent goals, verify current state, and update durable checkpoints cleanly.
---

# Goal Progress Check

1. Call `persistent_goals` with `mode="list"` to review active goals by priority.
2. Check workspace or memory state for any recent progress (`session_search`, `memory_list`).
3. Update the goal checkpoint and propose the single clearest next milestone.
""",
    "system-health-check": """---
name: system-health-check
description: Audit Jaeger's live Gateway health, 32 GB memory budget, active model routing, Droid peripherals, and embodiments.
---

# System Health Check

1. Check connected peripherals (`droid_devices`), Minecraft state (`minecraft_status`), and allowlisted remote hosts (`remote_hosts`).
2. Verify any pending scheduled jobs (`list_scheduled_jobs`) or workspace skills (`search_workspace_skills`).
3. Report concrete health status and flag any real blockers clearly.
""",
}


def ensure_starter_skills(skills_dir: Path) -> dict[str, Any]:
    """Seed missing verified starter skills into `<state_dir>/skills/` without overwriting existing ones."""
    root = Path(skills_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    installed: list[str] = []
    skipped: list[str] = []
    for name, markdown in STARTER_SKILLS.items():
        clean_md = validate_skill_markdown(name, markdown)
        target_dir = root / name
        target_file = target_dir / "SKILL.md"
        if target_file.exists():
            skipped.append(name)
            continue
        target_dir.mkdir(parents=True, exist_ok=True)
        target_file.write_text(clean_md, encoding="utf-8")
        installed.append(name)
    return {"installed": installed, "skipped": skipped, "skills_dir": str(root)}
