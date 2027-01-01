---
name: jaeger-ui-craft
version: "2.0.0"
author: "JaegerAI"
license: "MIT"
description: "Build intentional, high-craft web UIs, interactive 3D/WebGL visuals, and product experiences ('Flashy by intention. Professional in execution.') with vetted 100% free MIT/Apache-2.0 libraries, CSS design tokens, 60 FPS discipline, and WCAG 2.2 AA accessibility."
metadata:
  hermes:
    tags: [ui, ux, frontend, design, motion, webgl, threejs, shaders, charts, ai-ui, ignition, open-source, mit, jaeger]
    related_skills: [jaeger-design-gate, hermes-ui-parity, ux-audit]
---

# Jaeger UI Craft, Creative Engineering & Open-Source Registry Skill (v2.0)

Core design philosophy:

> **Flashy by intention. Professional in execution.**

Retain genuine technical spectacle—interactive 3D scenes, volumetric lighting, procedural shaders, custom robotics visuals, and tactile motion—while eliminating generic AI slop (unearned purple gradients, repetitive card walls, fake telemetry, inaccessible overlays, and janky 20 FPS loops).

---

## 0. Brand Personality & Surface Contract

Match the visual energy to the target surface instead of forcing one aesthetic everywhere:

| Surface | Personality | Default Visual Direction |
| --- | --- | --- |
| **Jenkins Robotics** | Ambitious, futuristic, experimental, unapologetically flashy | Procedural 3D robotics, exploded views, LED matrices, reactor-orange highlights |
| **Jaeger AI Website & Interactive Demos** | Cinematic, interactive, impressive, approachable | **IGNITION** light-and-depth palette (void black + electric blue/cyan light + selective reactor orange) |
| **Jaeger AI Application (Nexus)** | Powerful, precise, customizable, calm for daily work | Solid Layer 0 substrate + Layer 1 floating Liquid Glass chrome only (`DESIGN.md`) |
| **Jaeger AI GitHub** | Visually distinctive, technically credible, developer-friendly | Adaptive light/dark custom SVGs, real demos, verified benchmark tables |

### Brand Naming & Palette Discipline
- **Jaeger AI** is the platform. **Jaeger** is the primary personal AI agent. **Jenkins Robotics** is the organization.
- Never invent random placeholder brand names (`Phase Lab`, `Synapse`, `Forma`, `Relay`) when building for Jaeger AI or Jenkins Robotics unless the user explicitly asks for a fictional third-party brand.
- Unless the user requests another color scheme, default interactive showcases and Jaeger AI brand work to the **IGNITION** token palette (never drift to generic purple/violet or acid lime):
  - `--ign-void: #030509` (cinematic background)
  - `--ign-midnight: #080F1C` (environmental depth)
  - `--ign-gunmetal: #17202D` (mechanical surfaces)
  - `--ign-electric: #168BFF` (primary intelligence light source)
  - `--ign-plasma: #42E8FF` (energy & high-contrast accents)
  - `--ign-titanium: #EDF5FF` (primary typography)
  - `--ign-reactor: #FF7133` (robotics & selective contrast)

---

## 1. Vetted 100% Free & Permissive Open-Source UI & Creative Stack

Every library below is verified **MIT**, **Apache-2.0**, or **ISC** (zero paid subscriptions, zero proprietary kits):

| Category | Library / Repo | License | Best Used For |
| --- | --- | --- | --- |
| **Core Primitives** | **shadcn/ui** + **Radix UI** | MIT | Accessible dialogs, menus, tabs, command palettes |
| **Interactive 3D & Shaders** | **Three.js** (`mrdoob/three.js`) · **Vanilla WebGL2 / GLSL** · **Canvas 2D** | MIT | 3D particle systems, perspective grids, procedural mechanical assemblies, custom fragment shaders |
| **Fluid Micro-Interactions** | **Motion Primitives** (`ibelick/motion-primitives`) + **Motion** (`motion.dev`) | MIT | Layout morphs, spring transitions, scroll choreography |
| **AI Chat & Agent UI** | **prompt-kit** · **assistant-ui** · **AI Elements** (`vercel/ai-elements`) | MIT / Apache-2.0 | Streaming chat surfaces, reasoning blocks, tool cards, composers |
| **Code & Build Showcases** | **Shiki** (`shikijs/shiki`) · **Lucide** (`lucide-icons/lucide`) | MIT / ISC | Syntax-highlighted source drawers, crisp technical iconography |
| **Charts & Data Viz** | **EvilCharts** · **Shadcn Charts** · **Tremor** · **Apache ECharts** · **visx** | MIT / Apache-2.0 | Telemetry dashboards, quota gauges, eval scorecards, custom SVG visualizations |
| **App-Level Widgets** | **Kibo UI** · **Cult UI** · **Magic UI** · **affectUI (free tier only)** | MIT | Dropzones, timelines, diffs, lightweight voice orbs (never copy Pro-tier files) |

### License Red Lines
- Accept: `MIT`, `Apache-2.0`, `BSD-2-Clause`, `BSD-3-Clause`, `ISC`, `CC0-1.0`.
- Reject: `GPL`, `AGPL`, `Commons Clause` (e.g., `react-bits`, `animate-ui` inside reusable kits), paid/freemium templates, or unlicensed third-party movie/character IP.
- Record external copied MIT/Apache-2.0 attribution in `THIRD_PARTY_NOTICES.md`.

---

## 2. High-Craft Spectacle Engineering Standards (60 FPS & Fail-Safe)

1. **Mandatory CSS Custom-Property Tokens:** Always declare `:root { --... }` design tokens first in your stylesheet and reference `var(--...)` consistently—never scatter raw hex literals across rules without a token layer.
2. **Sustained 60 FPS Performance Budget:**
   - Cap canvas device pixel ratio: `Math.min(window.devicePixelRatio || 1, isMobile ? 1.5 : 2.0)`.
   - Avoid $O(N^2)$ per-frame particle distance loops! Pre-compute graph adjacency lists or cap dynamic nearest-neighbor links (`<= 600–900` particles desktop, `<= 320` mobile) so desktop maintains `>= 55–60 FPS` effortlessly.
   - Animate GPU-composited properties (`transform`, `opacity`) in CSS; never animate `width`, `height`, `top`, or `left`.
   - Always dispose WebGL geometries, materials, and renderers on teardown.
3. **Mandatory `Visual Effects` Governor (`Full | Reduced | Off`):**
   - Provide an accessible, keyboard-operable `Visual Effects` switcher (`Full`, `Reduced`, `Off`) persisted via `localStorage` and reflected on `document.documentElement.dataset.effects`.
   - Auto-respect `@media (prefers-reduced-motion: reduce)` and pause every `requestAnimationFrame` loop when `document.hidden === true` (`visibilitychange` listener) or when offscreen (`IntersectionObserver`).
4. **Immediate Core Content & Attractive Static Fallbacks:**
   - Render headline, summary, and primary controls immediately in HTML/CSS—never trap visitors behind a loading screen while effects initialize.
   - Wrap WebGL initialization in a safe check; when `getContext('webgl2') || getContext('webgl')` returns `null`, render an intentional, attractive SVG/Canvas2D/CSS composition with zero uncaught errors.
5. **Honest Demos & Clean Execution Budget:**
   - Clearly label recorded execution replays, conceptual architecture maps, simulated telemetry, and `Available Prototype` vs. `Future Concept` hardware. Never fabricate live metrics or add unrequested email/waitlist forms.
   - Structure standalone static deliverables cleanly into **2–3 concise, modular files** (`index.html`, `styles.css`, `app.js`) so you build, verify, and finish well within turn/time budgets without leaving unused temp files.
   - Verify the delivered page directly. Use the local browser checker’s ordered click selectors and visible text assertion when available. Keep checks in memory. Avoid temporary HTML clones, diagnostic scripts on disk and cleanup commands that require approval. Report any untested behavior.
6. **Accessibility & Responsive Verification Floor:**
   - Every deliverable must pass WCAG 2.2 AA contrast (`>= 4.5:1` body, `>= 3:1` UI), `<html lang="en">`, visible `:focus-visible` outlines, accessible button/image names, `tabular-nums` on live telemetry, real `loading`/`empty`/`error`/`populated` states where applicable, and `0px` horizontal overflow across `1440px`, `1024px`, and `390px`.
