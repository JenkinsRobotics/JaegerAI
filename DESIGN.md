# Jaeger AI — Live Design Contract (`0.0.9+`)

> **Status:** Active design & engineering contract for `frontend/nexus/`. Enforced automatically by `.agents/skills/jaeger-design-gate` and `.agents/skills/hermes-ui-parity`.

---

## 1. Visual Architecture & Material Separation

Jaeger AI uses a strict two-layer surface hierarchy so long reading/coding sessions remain crisp while floating controls feel optical and tactile:

- **Layer 0 — Solid Content Substrate (Zero Blur Haze):**
  - Chat transcripts (`68ch` measure), code blocks, review diffs, file trees, settings forms, and data tables MUST remain 100% opaque solid surfaces (`--workspace-background`, `--inspector-background`).
  - **Banned:** `backdrop-filter: blur(...)` on scrolling transcripts or dense tables.
- **Layer 1 — Dual-Rim Liquid Glass Floating Chrome:**
  - Applied strictly to floating chrome (`dialog.jg-layouts-dialog`, `.jg-wb-add-menu`, `.nx-panel-menu`, `.nx-agent-ctx-menu`, floating composer / mobile capsule).
  - Combines `--glass-fill-strong` (strict WCAG contrast floors: **`>= 76%` dark tint**, **`>= 82%` light tint**), dual-layer specular rim lighting (`--glass-rim-top` convex highlight + `--glass-rim-bottom` inner occlusion), and concentric radii (`--radius-pop-outer: 14px` → `--radius-pop-inner: 8px`; `--radius-lens-outer: 22px` → `--radius-lens-inner: 16px`).
  - **Apple Silicon 32 GB Budget & Accessibility Fallbacks:** `:root[data-glass="thermal"]` drops blur to `10px / 120%`; `:root[data-glass="opaque"]` and `@media (prefers-reduced-transparency: reduce)` step cleanly to solid `--elevated-background` with zero layout shift.

---

## 2. Token Hierarchy & CSS Cascade Order

Single source of truth: `packages/jaeger-design-tokens/tokens/jaeger-tokens.json` and `frontend/nexus/src/styles/tokens.css`.

```css
@layer vendor, tokens, base, legacy, shell, workbench, components;
```

- **Default Theme:** Deep-Navy Obsidian (`--navigation-background: #0b0b18`, `--workspace-background: #0d0d20`, `--inspector-background: #08081c`), ONE primary Cobalt accent (`--accent-primary: #3b4dff`).
- **Light Theme:** Frosted Alabaster (`:root[data-theme="light"]`), full WCAG 2.2 AA (`>= 4.5:1`) contrast across every chip, tab, and button.
- **Typography Ramp:** `Oswald` (display identity), `Mona Sans` (UI & `68ch` body), `JetBrains Mono` (`tabular-nums` for metrics, timestamps, memory readouts, and code).

---

## 3. Declarative Extensibility (Zero Hardcoding)

- **Navigation:** Register new destinations in `frontend/nexus/src/registry/destinations.ts` (core 7 Hermes primary + 2 secondary + toggleable Jaeger Market add-ons).
- **Dockable Panels:** Register new workbench panels in `frontend/nexus/src/registry/panels.ts` (recursive split-tree in `src/workbench/model.ts`; never hardcode fixed 4-zone CSS grids).
- **Commands & Shortcuts:** Register in `frontend/nexus/src/registry/commands.ts`.
- **Network Boundary:** Every backend call goes through `frontend/nexus/src/gateway/` (enforced by `frontend/nexus/scripts/check-boundary.mjs`).

---

## 4. Interaction & Motion Discipline

- **Frequency-Gated Motion:** Zero animation on 100+/day actions (tab switching, keyboard navigation). Overlays & drawers use `< 220ms` ease-out (`--motion-ease`), respecting `prefers-reduced-motion` and `[data-nexus-reduce]`.
- **Per-Agent Session Organization:** Group sessions under **Running** (with animated 4-dot `glyph-spinner-advance` activity indicator and running-only filter) and **Idle** (relative timestamps + progressive `Show N more` disclosure).
- **Hover Controls:** Gate `:hover` reveals behind `@media (hover: hover)` with `display: none` at rest (never stealing dead space that truncates agent names) and always reachable on touch (`@media (hover: none)`) and keyboard `:focus-within`.
- **Action-Specific Microcopy:** Every button names its exact verb (`Revert 3 Files`, `Open in Right Panel`, `Hide from chat list`, `Latch E-Stop`) — never generic `"Submit"` or `"Continue"`.

---

## 5. Automated Anti-Slop & Parity Gates

Run before marking any frontend slice complete:

```bash
node .agents/skills/jaeger-design-gate/scripts/audit_design_gate.mjs --self-test --fail-on-regression
node .agents/skills/hermes-ui-parity/scripts/run_parity_audit.mjs --self-test --out /tmp/jaeger-parity
cd frontend/nexus && npx tsc --noEmit && node scripts/check-boundary.mjs && npm run build
```

**Explicitly Banned:**
1. Raw hex color literals inside governed `src/styles/` stylesheets (outside `tokens.css` / `light-theme.css`).
2. New `!important` declarations inside `@layer` stylesheets.
3. `backdrop-filter` on scrolling transcripts or dense tables.
4. Direct `fetch()`, `WebSocket`, or `EventSource` calls outside `src/gateway/`.
5. Hardcoded personal names, channels, or founder narratives (`AGENTS.md` Golden Rule #5).
