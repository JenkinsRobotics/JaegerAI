---
name: jaeger-ui-craft
version: "1.0.0"
author: "JaegerAI"
license: "MIT"
description: "Build non-slop UIs with vetted 100% free MIT/Apache-2.0 React, motion, AI chat, and chart libraries—and autonomously discover/verify new open-source UI tools."
metadata:
  hermes:
    tags: [ui, ux, frontend, design, motion, charts, ai-ui, anti-slop, open-source, mit, jaeger]
    related_skills: [jaeger-design-gate, hermes-ui-parity, ux-audit]
---

# Jaeger UI Craft, Motion & Open-Source Registry Skill

Build polished, distinctive, zero-paywall web and desktop interfaces—both for **JaegerAI (`frontend/nexus`)** and for **any app or dashboard the owner asks Jaeger to build**.

Core principle: **Never rely on paid UI subscriptions or proprietary kits.** Use 100% free, OSI-permissive (**MIT** or **Apache-2.0**) copy-paste registries and native CSS/motion craft.

---

## 1. Vetted 100% Free & Permissive Open-Source UI Stack

Every library below is verified **MIT** or **Apache-2.0** (free for commercial products, modification, and redistribution—zero accounts, zero subscriptions):

| Category | Library / Repo | License | Best Used For |
| --- | --- | --- | --- |
| **Core Primitives** | **shadcn/ui** (`shadcn-ui/ui`) + **Radix UI** | MIT | Accessible dialogs, menus, tabs, command palettes, token-driven copy-paste components |
| **Fluid Micro-Interactions** | **Motion Primitives** (`ibelick/motion-primitives`) + **Motion** (`motion.dev`) | MIT | Subtle layout morphs, tabs, tooltips, panels, and spring transitions that inherit CSS tokens |
| **AI Chat & Agent UI** | **prompt-kit** (`ibelick/prompt-kit`) | MIT | Streaming AI chat surfaces, reasoning blocks, tool-call cards, prompt composers |
| **AI Chat Runtime** | **assistant-ui** (`assistant-ui/assistant-ui`) | MIT | Full conversational thread primitives and tool-UI bindings (use core frontend only; skip hosted cloud) |
| **AI SDK Components** | **AI Elements** (`vercel/ai-elements`) | Apache-2.0 | Copy-paste shadcn registry components for LLM reasoning, citations, and code outputs |
| **Animated Charts** | **EvilCharts** (`legions-developer/evilcharts`) + **Shadcn Charts** | MIT | Handcrafted, animated React/Tailwind charts (built on Recharts & Apache ECharts) |
| **Data Viz & Dashboards** | **Tremor** (`tremorlabs/tremor`) · **Apache ECharts** · **visx** (`airbnb/visx`) | Apache-2.0 / MIT | Telemetry, quota, eval scorecards, and custom D3/SVG visualizations |
| **App-Level Widgets** | **Kibo UI** (`haydenbleasel/kibo`) · **Cult UI** · **Magic UI** | MIT | Code blocks, dropzones, Kanban boards, Gantt timelines, and tasteful accents |
| **Free AI Visuals** | **affectUI (free tier only)** (`flohoeller/affectui`) | MIT *(free tier only)* | Lightweight voice orbs and agent state indicators (never copy Pro-tier files) |

### License Red Lines (Check Before Adopting)
- **Skip subscription/freemium-locked kits** (e.g., HorizonX, paid Transitions.dev Pro, paid affectUI Pro).
- **Watch out for `MIT + Commons Clause`** (e.g., `react-bits`, `animate-ui`): free to use inside end-user apps, **NOT** allowed to redistribute inside a reusable UI kit or component pack. Prefer pure **MIT** or **Apache-2.0** for anything bundled into JaegerAI itself.

---

## 2. Autonomous Discovery Protocol (Don't Wait for the User)

When building a new UI surface (or improving Jaeger's own UI) and a better open-source pattern may exist:

1. **Search proactively** for modern open-source React/Tailwind/shadcn registries matching the exact UI need (e.g., timeline, diff viewer, voice orb, telemetry chart).
2. **Verify the actual GitHub `LICENSE` file** before recommending or copying any code:
   - Accept: `MIT`, `Apache-2.0`, `BSD-2-Clause`, `BSD-3-Clause`, `ISC`.
   - Reject for JaegerAI repo inclusion: `GPL`, `AGPL`, `Commons Clause`, or custom "no redistribution" terms.
3. **Prefer copy-paste source ownership** over heavy black-box npm dependencies, and adapt every copied component to `packages/jaeger-design-tokens` CSS variables so visual identity stays cohesive.
4. **Record attribution** in `THIRD_PARTY_NOTICES.md` whenever external MIT/Apache-2.0 source code is copied into JaegerAI.

---

## 3. Anti-AI-Slop Design & Motion Rules

Never ship generic LLM-default UI (purple/indigo gradient spam, 3-card glassmorphism walls, unstyled default charts, jarring pop-ins):

- **Token discipline:** Use CSS design tokens exclusively—never scatter raw hex literals across components.
- **Typography & spacing:** Clear visual hierarchy, `tabular-nums` for metrics/quotas/timers, generous breathing room, and zero truncated/overlapping controls.
- **Motion craft:**
  - Animate only GPU-composited properties (`transform`, `opacity`) — never `width`, `height`, `top`, or `left`.
  - Keep UI micro-transitions crisp (`120ms–220ms` ease-out for exits/hovers; subtle spring physics for layout shifts).
  - Always honor `@media (prefers-reduced-motion: reduce)`.
  - Never apply `backdrop-filter` blur on scrolling chat transcripts.
- **Real states everywhere:** Every view must handle `loading`, `empty` (that teaches the next action), `error` (with recovery action), and `populated` states.
- **Visual verification before done:** Inspect rendered output across desktop (`1440px`) and mobile (`390px`) in both light and dark modes with zero console errors or horizontal overflow.
