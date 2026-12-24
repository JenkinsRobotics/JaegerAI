---
name: jaeger-design-gate
version: "1.0.0"
author: "JaegerAI"
license: "MIT"
description: "Audit Jaeger Nexus CSS tokens, cascade, and API boundary."
metadata:
  hermes:
    tags: [design-system, css, tokens, anti-slop, boundary, frontend, jaeger]
    related_skills: [hermes-ui-parity, jaeger-tool-forge, design-engineering-craft]
---

# Jaeger Design System & Boundary Gate

Prevents "AI slop" and CSS cascade regressions permanently across `frontend/nexus/src/` by scanning for unlayered `!important` rules, raw hex literals inside token-governed `src/styles/`, `backdrop-filter` on scrolling transcripts, and direct `fetch()`/`WebSocket` leaks outside `src/gateway/`.

## When to Use

- Before committing any UI, CSS, token, or component edit in `frontend/nexus/`.
- When auditing how close `frontend/nexus/src/` is to zero legacy CSS/network exemptions.
- Alongside `hermes-ui-parity` before shipping a Liquid Glass or layout upgrade.

---

## Quick-Start Command

```bash
node <SKILL_DIR>/scripts/audit_design_gate.mjs \
  --out /tmp/jaeger-design-gate \
  --self-test
```

Pass `--fail-on-regression` to enforce zero raw hexes in `src/styles/shell.css`, `workbench.css`, and `light-theme.css`, zero new `!important` rules in `@layer` stylesheets, and passing `scripts/check-boundary.mjs`.
