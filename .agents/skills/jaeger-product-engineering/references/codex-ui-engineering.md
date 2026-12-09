# Codex-Grade UI, Tab Architecture & Streaming Engineering Standard

Role encoded by this playbook: **Staff Frontend & Desktop AI Application Systems Engineer** (modeled on the engineering rigor of OpenAI Codex desktop app, Linear, VS Code Copilot Chat, Vercel AI SDK / Streamdown, and Anthropic / Paul Bakaus `impeccable`).

Synthesized from:
- **Industry / Open-Source Leaders:** OpenAI Codex App Server (`Thread → Turn → Item` decoupled protocol + thin renderer), Linear (minimal derived state, optimistic local-first store, granular leaf subscriptions, zero-tolerance UI bug bar), Vercel `streamdown` (`remend` incomplete-markdown healing + block memoization), `use-stick-to-bottom` (`ResizeObserver` scroll anchoring), `assistant-ui` / `ai-elements` (headless per-thread runtime), `vercel-labs/agent-skills` (`react-best-practices` & `web-design-guidelines`), `pbakaus/impeccable` (anti-slop craft + deterministic detector), and `aidenybai/react-scan`.
- **Jenkins Robotics / Jaeger Ecosystem Standards:**
  - `~/GitHub/jaeger-chat` (VS Code `IncrementalDOMMorpher` + `fillInIncompleteTokens` + add-only `morphChildren` + `CodeBlockPool` + `streamStyle.ts` + `JaegerGatewayClient` `last_event_id` resume)
  - `~/GitHub/hermes-webui` (ESLint runtime-error guard + Chromium multi-row live-streaming conversation lifecycle gate + no-first-paint-panel-flash rule)
  - `~/GitHub/AetherStudio` (`CONVENTIONS.md` one-file-one-subsystem, ~500 LOC smell threshold, 3 tool surfaces, `@aether/ui` framework-neutral tokens + one-widget-per-file)
  - `~/GitHub/jaeger-devtools` (`ui_ux_torture_swarm.mjs`, `visual_regression.mjs`, `tab_a11y_audit.mjs`, `lighthouse_audit.mjs`, `react-scan`, `impeccable`)

---

## The 10 Non-Negotiable UI Engineering Laws

### Law 1 — Single Unified App Shell (Zero Nested `<iframe>` Stitching)
- **Rule:** One React 19 SPA shell mounts all primary tabs directly in-process via shared packages (`@jaeger/ui-*`). **Never** embed another full React app inside an `<iframe>` to fake a tab.
- **Why:** Nested `<iframe>` tabs destroy form/scroll state on switch, cause dark-mode white flashes on cold boot, silently desync parent sidebar/URL hash, duplicate SSE streams, and exhaust Chrome's 6-connection HTTP/1.1 per-origin limit.
- **Transitional Guard (while migrating legacy embedded pages):** If an iframe temporarily remains during Strangler-Fig migration, it MUST:
  1. Never boot a background Chat SSE stream or 4s/12s system poll when opened in a non-chat view (`?view=...`).
  2. Apply theme synchronously from URL/storage in `<head>` before first paint (zero `#f6f6f6` white flash in dark mode).
  3. Never key the iframe by `theme` (pass theme via `postMessage` without reloading).
  4. Forward all internal navigation intents to the parent shell via origin-verified `postMessage`.

### Law 2 — Normalized Per-Thread Store Outside React Component Lifecycle
- **Rule:** Store canonical state in an external store (`Thread → Turn → Item`, modeled on Codex App Server and `jaeger-ui-sdk` / `zustand` / `useSyncExternalStore`) keyed by `sessionId` / `tabId` — **never** inside component-local `useState` of a root `App.tsx` or tab panel.
- **Minimum State, Derived Views (Linear Law):** Store only raw primitives (`activeTabId`, `openTabIds`, `sessionsById`, `draftByTabId`, `scrollOffsetByTabId`, `streamStateBySessionId`). Derive filtered lists, counts, and labels via pure selectors — never store duplicate copies that drift.
- **Per-Tab Isolation:** Every tab/chat keeps its own:
  - `sessionId` & active streaming buffer
  - unsent composer `draft` + staged attachments
  - saved `scrollTop` + `isPinnedToBottom` boolean
  - pending approval cards & inspector open state
- Switching tabs NEVER destroys another tab's state, draft, or active stream.

### Law 3 — Single Resumable Stream Transport (Never Dual-SSE)
- **Rule:** Maintain **at most 1 live event stream per browser tab** (multiplexed SSE or `/v1/ws`) with monotonic event sequence IDs (`last_event_id` / `after_seq`), modeled on `jaeger-chat/packages/jaeger-chat-gateway/src/client.ts`.
- **Forbidden:** Subscribing to two overlapping event endpoints (e.g., `/events` AND `/v1/sessions/{id}/events`) and mutating the same `pending` buffer.
- **Strict Event Scoping:** Every streaming event MUST be matched by `(sessionId, turnId/requestId)` and deduplicated by monotonic `seq`.
- **Atomic Turn Finalization (Zero Duplicate/Blank Flash):** On `run.completed` / `done`, transition the in-flight streaming turn **in place** to its committed state inside a single atomic store transaction (reconciling final canonical text by replacement, NEVER blind concatenation). Never clear `pending` in a `.then()` microtask after `setHistory`, and never blank the answer while awaiting a follow-up HTTP refetch.
- **Clean Reconnect:** Reconnect with `Last-Event-ID` / `?after_seq=<lastSeq>` without wiping in-flight streaming turns, loaded history pages, or re-speaking already-spoken TTS sentences.

### Law 4 — `requestAnimationFrame` Token Coalescing & Leaf-Only Re-Renders
- **Rule:** Incoming streaming deltas MUST be appended into a non-React buffer and flushed at most **once per animation frame (`<= 60 Hz`)** to **only the single active streaming message leaf** (via `useSyncExternalStore` selector on `sessionId + turnId`).
- **Hard Budget:**
  - Root `AppShell`, sidebar, `ChatTabs`, `Composer`, and all completed historical `MessageRow` components MUST render **0 times** during token streaming.
  - Every `React.memo` row MUST receive stable primitives and `useCallback` handlers whose dependencies do NOT change on token deltas (never pass a freshly constructed hook object like `useCheckpoints()` as a `useCallback` dep).
  - Every list item MUST have an **immutable client-generated `clientKey`** created before optimistic insert and preserved forever when the server assigns `messageId` (never `key={m.id ?? \`live-${start + i}\`}`).
- **Verification:** Audit live streaming renders with `react-scan` (already in `~/GitHub/jaeger-devtools/node/`) or Playwright render-counter instrumentation.

### Law 5 — Stateful Block-Memoized Streaming Markdown (Zero `O(N²)` Reparse, Zero Flicker)
- **Rule:** Treat streaming markdown as **immutable finalized blocks + one active tail block**, never re-parsing the entire message from byte 0 or replacing `innerHTML` on every frame.
- **Required Architecture (proven in `jaeger-chat` & Vercel `streamdown`):**
  1. **Persist the incremental parser instance** in a `useRef` keyed by `(messageKey, resetEpoch)` — NEVER call `createMarkdownStream().update(text)` inside `useMemo` from scratch on every token!
  2. **Memoize every finalized block (`React.memo(MarkdownBlock)`)** keyed by stable monotonic block ID so settled paragraphs, headings, lists, and code blocks NEVER re-render or re-highlight.
  3. **Never use `dangerouslySetInnerHTML` on a streaming container** — replacing `innerHTML` at 60fps destroys text selection, horizontal scroll inside `<pre>`/`<table>`, and focus. Render structured React block elements or an add-only DOM morpher (`jaeger-chat/src/chat/morph.ts`).
  4. **Incomplete-Token Healing (`remend` / `fillInIncompleteTokens`):**
     - Hold or gracefully close incomplete inline tokens (`**`, `` ` ``, `[text](url`), unclosed code fences (` ```lang ` — hide empty open fence until first code char arrives, never pop-in an empty black box), and streaming GFM tables (reserve structure cleanly without violent `<p> → <table>` layout jumps).
     - Pool syntax-highlighted code blocks (`CodeBlockPool`) so code blocks highlight cleanly without flickering on each token.
     - Reserve minimum height / smooth container transition for async renderers (Mermaid SVG, images, tool output cards) so post-stream hydration never causes a layout explosion (`CLS < 0.05`).
  5. **Respect `prefers-reduced-motion`:** Disable paced reveal / fade-in / smooth-scroll automatically when the OS requests reduced motion (`jaeger-chat/src/streamStyle.ts`).

### Law 6 — Sacred Scroll Anchoring (Never Fight the User)
- **Rule:** Implement explicit user-intent scroll anchoring (`use-stick-to-bottom` or `jaeger-chat`'s `isScrolledToBottom` + `ResizeObserver` pattern):
  1. **Auto-follow ONLY when `isPinnedToBottom === true`.**
  2. **Detect user scroll-up intent unambiguously:** Distinguish programmatic scrolls (flagged via an active scroll guard / `wheel` / `touchmove` / `pointerdown` / `keydown` upward input) from content growth! Never let a `>= 40px` token chunk or expanding tool card trigger a false `USER_SCROLL_UP` detachment.
  3. **NEVER call unconditional `scrollIntoView({ block: "end" })`** on streaming updates, activity feeds, or history pagination ("Show earlier history" / Topic Rail jump).
  4. **Floating "Jump to latest" pill:** When unpinned and new tokens arrive, show a calm floating button with unread cue; clicking it scrolls to bottom and re-engages `isPinnedToBottom`.
  5. **History prepend anchoring:** Capture `{ firstVisibleId, offsetTop }` before prepending older turns and restore inside `useLayoutEffect` scoped ONLY to that prepend transaction (never nulled by concurrent streaming appends).
  6. **Preserve scroll position across tab switches:** Save `scrollTop` & `isPinnedToBottom` into the per-tab store before switching away, and restore synchronously in `useLayoutEffect` on return (never let `display: none` silently reset scroll to `0`).

### Law 7 — Instant, Non-Blocking Codex Tabs & Layout Stability
- **Rule:** Tabs MUST feel like OpenAI Codex / Zed / Linear:
  1. **Never disable tab switching while a turn is streaming.** Users MUST be able to kick off a turn in Tab A, switch immediately (`< 16 ms`) to Tab B to read or start another task, and switch back to Tab A seeing live streaming progress with zero lost tokens.
  2. **Background tabs keep streaming into the store** with a subtle live indicator (spinner/dot) on their tab pill — never dropping their stream or polling `/api/conversation` on every background token.
  3. **No pane-destruction transitions:** Clicking Main Chat or switching tabs must NEVER unmount sibling persistent panes (Avatar, Workspace, Inspector) only to remount them 100 ms later.
  4. **Key every entity-scoped view cleanly:** e.g., `<BotChat key={activeBotId} ... />` so drafts, notices, and in-flight requests can NEVER leak between bots or threads.
  5. **URL hash & sidebar are projections of store state:** Never mutate local tab state without updating the canonical router/hash.
  6. **Zero CSS breakpoint dead zones:** Test and verify continuous layout across `390px`, `565px`, `768px`, `900px`, `1024px`, `1280px`, and `1440px` (explicitly catching `761px–1150px` mid-desktop panes).
  7. **Layout-free composer sizing:** Run textarea auto-resize in `useLayoutEffect` (pre-paint) or CSS `field-sizing: content`, never post-paint `useEffect`.

### Law 8 — Zero Idle Polling Storms & Connection Discipline
- **Rule:**
  1. **No unconditional `setInterval` calling root `setState` every 1.8s–4s.** Push state changes over the single live event stream; for fallback health/status polls, use deep-equality / ETag checks so unchanged responses trigger **0 React re-renders**, and pause polls when `document.hidden === true`.
  2. **Respect HTTP/1.1 6-connection browser limit:** Max `1` persistent SSE/WS connection per origin per browser window. Never open hidden SSE streams from non-chat tabs.
  3. **Always guard async fetches:** Every `useEffect` fetch uses `AbortController` and cleans up on unmount/key-change so stale responses can NEVER overwrite newer tab state.

### Law 9 — Error Boundaries & Fail-Safe Parsing Everywhere
- **Rule:**
  1. Wrap the **app shell**, **each tab/pane**, **each message row**, and **each rich widget (Mermaid, code block, tool card, 3D avatar, browser preview)** in a React `ErrorBoundary` with a clean recovery button ("Retry view" / "Copy error details").
  2. **Never call bare `new URL(str)` or `JSON.parse(str)`** in render paths — wrap in safe helpers that return `null` on malformed input.
  3. **Zero unhandled promise rejections:** Every `fetch` / `loadConfig` / `refresh` chain handles errors explicitly and renders an actionable inline error state (never an infinite `"Loading…"` spinner).

### Law 10 — Real-Browser Streaming Soak & Anti-Regression Verification Gate
Mocked single-shot unit tests and static `toContainText` assertions DO NOT prove a UI is glitch-free. Every UI change MUST pass these **6 mechanical browser gates** before completion:
1. **Static & Type Gates:** `tsc --noEmit`, Vite production build, and ESLint runtime-error guard (`no-const-assign`, `no-import-assign`, `react-hooks/exhaustive-deps`).
2. **Real Multi-Token Streaming E2E Gate (modeled on `hermes-webui` + Codex):** Drive a deterministic local fixture emitting **50+ incremental `text.delta` chunks** containing headings, lists, streaming code fences (` ```python `), GFM tables, inline links, tool calls, and `run.completed`:
   - Assert **0 console errors**, **0 uncaught page errors**, **0 duplicate text blocks** on `done`, **0 blank flashes**, and **text selection stability** mid-stream.
   - Assert **historical message row render count == 0** during token deltas.
3. **Scroll-Anchor Discipline Test:** During active multi-token streaming, scroll up `300px` via real wheel input; stream 30 more tokens; assert `scrollTop` stays anchored within `<= 2px` (NEVER yanked to bottom) and the "Jump to latest" control appears; click "Show earlier history" and assert scroll stays on revealed turns.
4. **Non-Blocking Rapid Tab-Switch Mid-Stream Test:** Start streaming in Tab A → switch to Tab B mid-stream (must NOT be disabled!) → type a draft in Tab B → switch to Settings / Office → switch back to Tab B (draft + scroll preserved!) → switch back to Tab A (stream completed intact with 0 duplicate or dropped tokens!).
5. **Responsive + Visual + Zero-Flash Sweep:** Verify across `[390, 768, 900, 1024, 1440]` viewports: zero horizontal overflow (`scrollWidth <= innerWidth + 2`), zero hidden-content empty columns, zero dark-mode white flash on tab switch, `CLS < 0.05`, and `@axe-core/playwright` zero serious/critical WCAG 2.2 AA violations.
6. **External `jaeger-devtools` Quality Gates (for major UI slices):**
   - `node /Users/matthewjenkins/GitHub/jaeger-devtools/scripts/ui_ux_torture_swarm.mjs` (500 storms, malformed JSON, SSE drops, rapid tab-thrashing)
   - `impeccable` anti-slop audit & `visual_regression.mjs` screenshot comparison
   - `verify_event_contract.py` (100% backend ↔ frontend SSE/WS contract parity)

---

## Quick Pre-Edit Checklist for Any Frontend PR
Before editing any `.tsx`, `.ts`, or `.css` file in JaegerAI, answer yes to all 6:
1. Is this file staying under `< 500 LOC` (hard cap `< 800 LOC`)? If touching `JaegerApp.tsx` (2,951 LOC), `Chat.tsx` (1,029 LOC), `nexus/main.tsx` (939 LOC), or `studio/App.tsx` (871 LOC), am I **extracting** a clean module first?
2. Does streaming text touch ONLY the active message leaf via rAF-batched store updates and a ref-persisted incremental markdown parser?
3. Can the user switch tabs mid-stream without losing drafts, scroll position, or in-flight tokens?
4. Will scrolling up mid-stream stay rock-solid without being yanked back down?
5. Is the component protected by an `ErrorBoundary` and `AbortController`?
6. Have I written a real-browser Playwright test covering the exact bug I'm fixing (RED → GREEN)?
