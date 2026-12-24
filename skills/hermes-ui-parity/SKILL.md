---
name: hermes-ui-parity
version: "1.0.0"
author: "JaegerAI"
license: "MIT"
description: "Audit Jaeger vs Hermes UI menus, animations, and layout."
metadata:
  hermes:
    tags: [ui-parity, frontend, qa, playwright, animations, accessibility, jaeger]
    related_skills: [jaeger-product-engineering, design-engineering-craft, ux-audit]
---

# Hermes vs Jaeger AI — Automated UI & Animation Parity Auditor

Eliminate manual element-by-element auditing. This skill pairs **static extraction** (zero blind spots on hidden context menus, checkboxes, shortcuts, hover CSS rules, and `@keyframes`) with a **live Playwright crawler** (proving hover-revealed buttons, popovers, toggle behaviors, accessible names, and zero layout overlaps across Desktop, Laptop, Tablet, and iPhone).

## When to Use

- Auditing Jaeger AI's Nexus WebUI against Hermes Agent for missing menus, submenus, checkboxes, hover-reveal actions, keyboard shortcuts, or CSS animations.
- Verifying any UI refactor, new tab, or isolated HTML preview for padding, overlap, overflow, collapsed-sidebar width, or unnamed accessibility controls.
- Running before claiming UI parity or closing a frontend work packet.

> **Safety rule:** Reads `/Applications/Hermes Agent.app/Contents/Resources/agent-payload/hermes-agent/apps/desktop/dist-webapp/` **strictly read-only**. Never modify the installed Hermes Agent app, and never write generated audit reports inside the Git repository (output to `/tmp` or a scratch directory).

---

## Bundled Scripts & References

All paths below are relative to this skill directory (`<SKILL_DIR>`):

- `scripts/run_parity_audit.mjs` — One-command orchestrator + `--self-test` verification suite.
- `scripts/extract_hermes_ui.mjs` — Read-only static extractor for Hermes WebUI JS + CSS (`hermes-ui-manifest.json`).
- `scripts/extract_jaeger_ui.mjs` — Static extractor for `frontend/nexus/src` (`jaeger-ui-manifest.json`).
- `scripts/diff_ui_parity.mjs` — Deterministic differ producing `ui-parity-report.json` and `ui-parity-report.md`.
- `scripts/crawl_ui_live.py` — Headless Chromium crawler checking hover reveals, open menus, sidebar/Chats toggles, animations, a11y names, overflows, crushed inputs, and bounding-box overlaps across `[1440x900, 1280x800, 780x900, 392x820]`.
- `references/intentional-diffs.json` — Brand synonyms (`Hermes → Jaeger`, `Bot → Agent`) and explicitly approved product differences (per `docs/release-0.0.9/PRODUCT_SCOPE.md`).

---

## Quick-Start Workflow

### 1. Run Full Static Parity Audit (Hermes vs Jaeger `frontend/nexus/src`)

```bash
node <SKILL_DIR>/scripts/run_parity_audit.mjs \
  --out /tmp/jaeger-parity-audit
```

Outputs in `/tmp/jaeger-parity-audit/`:
- `ui-parity-report.md` — Prioritized gap checklist grouped by domain (`agent_menu_and_rail`, `session_menu`, `workbench_and_layouts`, `screen_and_tools`, `routines`, `settings`, etc.) plus missing CSS `@keyframes` and shortcuts.
- `ui-parity-report.json` — Machine-readable ledger (`matched`, `missing`, `intentional_diff`).
- `hermes-ui-manifest.json` & `jaeger-ui-manifest.json` — Full extracted inventories.

### 2. Run Static Audit + Live Playwright Crawler + Self-Test

Pass `--url` pointing to a running Jaeger WebUI (`http://127.0.0.1:4173`), live Gateway UI, or isolated HTML preview (`file:///...`):

```bash
node <SKILL_DIR>/scripts/run_parity_audit.mjs \
  --self-test \
  --out /tmp/jaeger-parity-audit \
  --url file:///path/to/preview.html
```

Or run the live crawler directly on any URL with custom viewports:

```bash
~/.jaeger/venv/bin/python <SKILL_DIR>/scripts/crawl_ui_live.py \
  --url http://127.0.0.1:4173 \
  --out /tmp/jaeger-live-crawl \
  --viewports 1440x900,1280x800,780x900,392x820 \
  --fail-on-defect
```

---

## Triage & Parity-Closing Loop

When closing gaps from `ui-parity-report.md`, follow this order:

1. **Pick one domain slice** (e.g., `agent_menu_and_rail`, `session_menu`, or `animations/streaming`).
2. **Verify against `references/intentional-diffs.json`:**
   - If a Hermes control belongs to a dropped feature (e.g., Group Rooms, Hermes Cloud hosted-only copy, companion pet egg), record it in `references/intentional-diffs.json` with the product rationale instead of cloning it.
3. **Implement in Jaeger's clean architecture (never hardcode):**
   - Register new commands/panels/destinations in `frontend/nexus/src/registry/`.
   - Define animations and hover-reveal transitions using semantic tokens inside `@layer` CSS (`frontend/nexus/src/styles/`), respecting `prefers-reduced-motion` and `@media (hover: hover)`.
   - Wire every menu action through typed `src/gateway/` methods (no direct `fetch()`).
4. **Re-run the audit + live Playwright crawl:**
   - Confirm the `missing` count dropped for the targeted slice.
   - Confirm `crawl_ui_live.py --fail-on-defect` reports `overlaps=0 overflows=0 crushed=0 unnamed=0` and passes sidebar-collapse + Chats-toggle checks across all viewports.
   - Visually inspect the generated `crawl-*.png` screenshots before claiming completion.
