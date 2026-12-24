---
name: jaeger-tool-forge
version: "1.0.0"
author: "JaegerAI"
license: "MIT"
description: "Forge deterministic audit tools, tests, and skills."
metadata:
  hermes:
    tags: [meta-skill, tool-forging, automation, qa, skills, jaeger]
    related_skills: [hermes-ui-parity, jaeger-package-hygiene, jaeger-product-engineering]
---

# Jaeger Tool Forge — Build, Verify & Publish Reusable Agent Skills

Turn any repetitive manual audit, bug hunt, or parity check into a permanent deterministic tool and certified `SKILL.md` shared across Jaeger AI, Hermes user skills, and peer agents.

## When to Use

- Whenever a human or agent would otherwise have to inspect files, UI menus, API routes, logs, or packages one by one.
- Whenever a subtle bug slips through manual review and should become a permanent automated regression check.
- Whenever packaging a working script or workflow into a certified skill for Jaeger AI and shared agent skill directories.

---

## The 4-Stage Forge Loop

1. **Extract (Read-Only Ground Truth):** Write a deterministic script (Node or Python AST/CSS/HTTP/Playwright) that parses the target system into a machine-readable JSON manifest. Never modify external reference apps; write outputs to `/tmp` or a scratch directory (zero in-repo runtime junk).
2. **Probe & Diff (Automated Defect Discovery):** Compare actual state against the contract (static diff + isolated live/headless probe) and emit both a `.json` ledger and a prioritized `.md` checklist separating `matched`, `missing`, `broken`, and `intentional_diff`.
3. **Lock with `--self-test`:** Encode at least 3 concrete known-good and known-bad assertions directly inside the tool's `--self-test` flag so the tool proves it catches real defects before anyone trusts its output.
4. **Certify & Publish:** Run `scripts/certify_skill.py` to enforce Jaeger's `skill_linter` (**0 warnings**), `skills_guard` (**`safe`** verdict), optional `--self-test`, and clean distribution into repo + shared skill directories.

---

## Certification Command

```bash
~/.jaeger/venv/bin/python <SKILL_DIR>/scripts/certify_skill.py \
  --skill .agents/skills/<skill-name> \
  --self-test-cmd "node .agents/skills/<skill-name>/scripts/run.mjs --self-test"
```

Add `--sync-repo` to mirror into `skills/<skill-name>` and `--sync-user` to install into `~/.jaeger/skills`, `~/.agents/skills`, `~/.gemini/config/skills`, and `~/.hermes/skills`.

## Non-Negotiable Quality Rules

- Frontmatter MUST include `name`, `version`, `author`, `license`, a crisp one-sentence `description` (`<= 60` chars for Jaeger's skill index), and `metadata.hermes.{tags, related_skills}`.
- Body MUST include a `## When to Use` section and stay concise (`< 300` lines).
- Never hardcode personal usernames, secrets, or machine-specific paths — use `os.homedir()` / `Path.home()` and CLI flags.
- Never claim a skill works until `certify_skill.py` exits `0` with `0` linter warnings, `Guard verdict = safe`, and passing `--self-test`.
