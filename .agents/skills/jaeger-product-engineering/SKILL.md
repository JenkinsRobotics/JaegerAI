---
name: jaeger-product-engineering
description: >-
  Locked engineering standard for building and refactoring JaegerAI into a
  consistent, modular, production software product with a Codex-grade, zero-glitch
  UI. Synthesizes obra/superpowers, mattpocock/skills, andrej-karpathy-skills,
  Anthropic Context Engineering & ACI, github/spec-kit, pydantic-ai, OpenAI Codex
  & Linear UI architecture, Vercel react-best-practices & streamdown,
  use-stick-to-bottom, pbakaus/impeccable, jaeger-chat, hermes-webui,
  JaegerTemplate/CONVENTIONS.md, AetherStudio/AGENTS.md, and jaeger-devtools QA
  gates. Activate before any feature build, bug fix, UI/streaming/tab change,
  tool change, prompt change, or end-to-end refactor in JaegerAI.
---

# JaegerAI Product-Engineering Standard

Apply this skill whenever designing, debugging, adding tools/prompts, or refactoring JaegerAI. Its sole job is to eliminate prompt soup, tool-calling roulette, god-files, split-brain state, and unverified "should work" patches.

## The 8 Non-Negotiable Engineering Gates

### Gate 1 — Spec & Ownership Before Editing Code
Before modifying production files for any non-trivial slice:
1. State the exact **target behavior**, **Owns / Must Not Own** boundary (per `AetherStudio/AGENTS.md`), and **test seams** (per `mattpocock/skills` `/to-spec` & `github/spec-kit`).
2. Follow **JaegerTemplate Law 1**: *Modularize contracts early; modularize implementations late. Never create two copies of one truth.*
3. Follow **JaegerTemplate Law 2**: *Nervous-system rule enforced in CI* — standalone `packages/jaeger-*` NEVER import `jaeger_ai`, `jaeger_agent`, or `jaeger_os`; contract packages import nothing.

### Gate 2 — Red → Green → Refactor (Test & Eval First)
- **Bug fixes:** Follow [jaeger-bug-defense](../jaeger-bug-defense/SKILL.md) (live forensics, `ty`/`ruff`, class-level fix, non-mocked ratchet). Never guess-and-patch: run systematic root-cause investigation first (logs, stack trace, live state), state ONE falsifiable hypothesis, write a **failing regression test** proving the bug, apply the minimal fix, and verify green (`obra/superpowers`).
- **Behavioral/routing/tool changes:** Add or update deterministic behavioral evals across **at least 3 different user phrasings** per capability before changing prompts or tools (`pydantic-ai` eval discipline).

### Gate 3 — ACI Tool Design & Context Engineering Budgets
Read [references/aci-and-context-rules.md](./references/aci-and-context-rules.md) whenever touching tools, prompts, or `AgentLoop`. Hard rules:
- **Max active tool schemas per turn: `<= 24`.** Use deterministic `<1 ms` intent/domain routing to pre-promote the exact matching domain toolset (`<= 15` tools per bundle) BEFORE step 1.
- **Zero hidden prompt-referenced tools.** Never tell the model in a system prompt to call a tool whose schema is hidden behind `tool_search`.
- **Static core system prompt `< 1,800` tokens.** Never bolt another one-off special-case paragraph onto a global mega-prompt; place domain instructions inside the matching domain toolset slice so they load ONLY when relevant.
- **Self-correcting tool errors.** Every tool failure returns a crisp, structured reason + concrete corrective hint. Never swallow errors with bare `except Exception: pass`.

### Gate 4 — Structural Modularity Ceilings (No God-Files)
- **Target module size `< 500 LOC`; hard ceiling `< 800 LOC`** for every new or refactored file.
- **Never grow an existing `> 1,000 LOC` god-file** (`runtime.py`, `server.py`, `store.py`, `platform_tools.py`, `nexus/serve.py`). Extract a cohesive Strangler-Fig domain module first, then wire the thin caller.
- **Single Canonical Owner & Single State Root:** One canonical `InstanceLayout` (`~/.jaeger`, never silent `/var/folders/.../T/` split-brain). Backend owns semantics; UIs are thin projections.
- **No internal back-compat shims:** Update call sites directly and delete dead code cleanly inside repo boundaries.

### Gate 5 — Surgical Diffs & Workspace Hygiene
- Touch only the files required by the current slice (`andrej-karpathy-skills`). No unrelated formatting churn or speculative abstractions.
- Zero in-repo runtime junk (`PYTHONDONTWRITEBYTECODE=1`, external venv `~/.jaeger/venv`, external UI dist, no `.pytest_cache` / `__pycache__`).
- Never use `git add .` / `git add -A` or `pkill -f` / `killall`. Stage explicit paths only.
- Never touch, restart, or mutate live production Gateway (`:33418`) or `~/.jaeger/` unless explicitly authorized by the owner.

### Gate 6 — Mechanical Verification Before Completion
You are **forbidden** from claiming a task is complete ("should work", "looks right") until you execute and capture passing output from:
1. Targeted unit + regression + behavioral eval tests (`pytest -B`).
2. Architectural & hygiene checks (`test_package_layering.py`, `test_personal_data_hygiene.py`, `test_ci_hygiene.py`, `ruff check --no-cache --select E9,F63,F7,F82 .`).
3. Frontend `tsc --noEmit`, Vite production build, AND real-browser Playwright streaming/scroll/tab verification (whenever touching `web/src/` or `packages/jaeger-ui-*`; see Gate 8).
4. For multi-slice / release milestones: external `jaeger-devtools` gates (`verify_event_contract.py`, `run_isolated_full_app.sh`, `ui_ux_torture_swarm.mjs`, `hard_prod_test.sh`).
5. Review `git diff --stat` before reporting done.

### Gate 7 — Walk the Live Flow, Truthful Docs & Retro
- Read [references/refactor-checklist.md](./references/refactor-checklist.md) during end-to-end refactoring phases.
- Update reality/status docs in the same commit as behavior changes; label unbuilt designs `(planned)` inline.
- After every phase, record one concrete harness/eval improvement so recurring failure modes are prevented permanently.

### Gate 8 — Codex-Grade UI, Tab Architecture & Streaming Reliability (Staff UI Engineer Standard)
Whenever touching any frontend code (`jaeger_ai/interfaces/studio/web/`, `jaeger_ai/interfaces/nexus/web/`, `jaeger_ai/interfaces/ui/`, `jaeger_ai/interfaces/macos-shell/`, or `packages/jaeger-ui-*`), **you MUST read [references/codex-ui-engineering.md](./references/codex-ui-engineering.md), [references/apple-adaptive-ui-standard.md](./references/apple-adaptive-ui-standard.md), and [references/jaeger-ui-repair-map.md](./references/jaeger-ui-repair-map.md) first**. Hard UI laws:
- **Single shell, zero nested `<iframe>` stitching:** Mount shared views in-process; never boot hidden Chat SSE streams or 4s/12s polls from non-chat tabs.
- **External per-thread store (`Thread → Turn → Item`):** Keep session buffers, unsent drafts, and scroll positions outside component `useState` so switching tabs NEVER loses drafts, scroll, or active streams.
- **Non-blocking Codex tabs (`< 16 ms` switch while streaming):** Never disable tab switching while a turn is running; background tabs keep streaming into their store slice with a calm live indicator.
- **Single resumable stream + `rAF` leaf-only streaming:** Max `1` SSE/WS connection per origin (`last_event_id` / `after_seq` resume, never dual-SSE); coalesce deltas per `requestAnimationFrame`; `0` root or historical-row re-renders per token; immutable `clientKey` per message.
- **Zero-flicker stateful block-memoized markdown:** Persist incremental parser in a `useRef` (never recreate `createMarkdownStream()` per token); memoize finalized blocks; never replace `innerHTML` mid-stream; heal incomplete fences/tables/links cleanly (mirroring `jaeger-chat` & Vercel `streamdown`).
- **Sacred scroll anchoring:** Auto-scroll ONLY when `isPinnedToBottom === true` via `ResizeObserver` + explicit user-scroll-intent detection; NEVER unconditionally call `scrollIntoView({ block: "end" })` or fight upward scroll.
- **Zero white screens & zero idle polling storms:** Wrap shells, panes, messages, and rich widgets in React `ErrorBoundary`; pause/dedup background polls; prove every UI fix in real headless Chromium with multi-token streaming, scroll-up hold, rapid mid-stream tab-switching, `[390, 768, 900, 1024, 1440]` responsive checks, `CLS < 0.05`, and `0` console/page errors.
