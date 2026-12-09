# JaegerAI Forensic UI Repair Map (End-to-End Execution Guide)

Forensic audit baseline (measured on `dev-1.0.9`): **95,390 LOC across 3 overlapping frontend stacks** (`jaeger_ai/interfaces/studio/web/src/`, `jaeger_ai/interfaces/nexus/web/src/`, and `packages/jaeger-ui-*/src/`) stitched together via nested `<iframe>`s.

Use this repair map alongside [codex-ui-engineering.md](./codex-ui-engineering.md) to systematically eliminate every streaming glitch, scroll jump, broken tab, white flash, and white-screen crash in JaegerAI.

---

## Priority 0 — Real-Browser Streaming & Tab Regression Harness (RED Baseline First)

Before touching UI components, close the exact blind spots in `jaeger_ai/interfaces/studio/tests/e2e_host.py` and `jaeger_ai/interfaces/studio/web/product-tests/`:

1. **Add true multi-token streaming mode to `jaeger_ai/interfaces/studio/tests/e2e_host.py` (`lines 31-65`):**
   - Emit 40–60 incremental `text.delta` / `delta` chunks at `20–30 ms` spacing including headings, lists, ` ```python ` code blocks, GFM tables, inline links, tool calls, and `run.completed`.
2. **Add 4 mandatory Playwright specs under `jaeger_ai/interfaces/studio/web/product-tests/`:**
   - `streaming-smoothness.spec.ts`: asserts zero duplicate text on `done`, zero blank flash, zero text-selection destruction mid-stream, zero historical-row re-renders per token, and zero console/page errors.
   - `scroll-discipline.spec.ts`: scrolls up `300px` mid-stream via mouse wheel and asserts `scrollTop` does NOT yank back to bottom; clicks "Show earlier history" & `StudioTopicRail` and asserts viewport stays at target turn.
   - `tabs-while-streaming.spec.ts`: clicks another chat tab while streaming (must NOT be disabled), types a draft, visits a non-chat tab and returns, verifying draft + scroll + completed Tab A stream are 100% intact.
   - `responsive-layout-and-theme.spec.ts`: sweeps `[390, 768, 900, 1024, 1440]` (specifically catching `761px–1150px` blank Activity column), asserts `.messages` aligns with `.composer`, and asserts dark-mode tab switch has zero `#f6f6f6` white flash.

---

## Priority 1 — Fix Streaming Text Glitches, Re-Render Storms & Duplicate/Vanishing Replies

| Bug | Exact Location | Concrete Fix |
|---|---|---|
| **1. `O(N²)` markdown reparse on every token (all 3 apps)** | `studio/web/src/ReplyMarkdown.tsx:151`, `nexus/web/src/ReplyMarkdown.tsx:219`, `packages/jaeger-ui-kit/src/StreamingMarkdown.tsx:14-27` | Persist `PatchmarkStream` in a `useRef` keyed by `(messageId, resetEpoch)` (or adopt `jaeger-chat`'s `IncrementalDOMMorpher` + `CodeBlockPool` pattern); wrap each finalized block in `React.memo(MarkdownBlock)`; **eliminate `dangerouslySetInnerHTML`** in `StreamingMarkdown.tsx:25` so text selection & `<pre>` scroll never reset at 60fps. |
| **2. Zero rAF coalescing + full-app re-render on every token** | `studio/web/src/App.tsx:259-275, 348-354`, `nexus/web/src/main.tsx:137-250`, `packages/jaeger-ui-features/src/JaegerApp.tsx:654-659` | Move active streaming text into an external per-session `useSyncExternalStore` buffer backed by `StreamingDeltaBatcher` (1 flush per `requestAnimationFrame`). Subscribe ONLY the active streaming message leaf component — `0` root `App` / sidebar / tab re-renders per token. |
| **3. `React.memo(ExchangeRow)` defeated on every token** | `studio/web/src/chat/useChatParity.ts:45`, `studio/web/src/App.tsx:515-535` | Memoize `useCheckpoints()` return value & stable `change` callback; store `feedByRequest` structurally per `request_id` (only allocate a new array for the single active `request_id`). |
| **4. Dual-SSE token duplication & late-`user` wipe** | `studio/web/src/App.tsx:259-275, 321-354`, `studio/web/src/sharedEvents.ts:15-55` | Collapse to ONE canonical Gateway session stream (`/v1/sessions/{id}/events` with `after_seq` / `Last-Event-ID` resume) keyed strictly by `(sessionId, requestId)`. Add `onerror` + `pageshow` bfcache reconnect recovery. Never call `refresh()` on every background-session delta. |
| **5. 1-frame duplicate flash / vanishing reply on `done`** | `studio/web/src/App.tsx:278-288`, `studio/web/src/RichTUI.tsx:104`, `packages/jaeger-ui-protocol/src/reducer.ts:276-279` | Commit final text atomically inside the store reducer in a single state transition (replacing draft text with canonical final text when overlapping, NEVER appending a second copy on 1-char diff). Never clear `delta`/`pending` before committed history is rendered. |
| **6. Mid-stream React key unmount/remount** | `nexus/web/src/Chat.tsx:836`, `nexus/web/src/chat.ts:86-97` | Assign an immutable `clientKey` at optimistic creation and never swap React `key` when the server assigns `m.id` or when `olderCount` prepends history. |
| **7. Incomplete fence / table / Mermaid post-stream jump** | `packages/jaeger-ui-kit/src/patchmark/{stream.ts:20-65, heal.ts:14}`, `studio/ReplyMarkdown.tsx:39-75`, `nexus/ReplyMarkdown.tsx:33-86` | Hold empty open fences (` ```lang `) until first body char arrives (mirroring `jaeger-chat`'s `hideOpenEmptyBlock`); heal streaming GFM table headers & partial links cleanly; reserve min-height container for async Mermaid SVGs so post-stream render does not jump scroll. |
| **8. Idle polling storms** | `studio/App.tsx:255`, `DisplayWindow.tsx:20`, `nexus/RunControls.tsx:25`, `nexus/main.tsx:593`, `nexus/BotChat.tsx:126`, `JaegerApp.tsx:633` | Pause polls when `document.hidden`, guard every setter with shallow/structural equality so unchanged payloads cause `0` renders, and move live run/approval updates onto the single event stream. |

---

## Priority 2 — Fix Scroll-Fighting & Scroll Jumps

| Bug | Exact Location | Concrete Fix |
|---|---|---|
| **1. Unconditional `scrollIntoView` yanking user to bottom** | `studio/web/src/App.tsx:381-399`, `RichTUI.tsx:114-116`, `nexus/BotChat.tsx:130-136` | Replace with a shared `useStickToBottom` (`ResizeObserver` + user-intent scroll latch). Auto-follow ONLY while `isPinnedToBottom === true`. Remove `earlierShown` from any scroll-to-bottom effect so "Show earlier history" and `StudioTopicRail` jumps work cleanly. |
| **2. Spurious mid-stream auto-scroll detachment** | `packages/jaeger-ui-features/src/JaegerApp.tsx:736-757, 2117-2124` | Track explicit user scroll gestures (`wheel` / `touchmove` / `pointerdown` / `keydown`) and programmatic-scroll guard flags so a `>= 40px` chunk or expanding tool card NEVER triggers `USER_SCROLL_UP`. Wire `CONTENT_APPENDED` properly and throttle `trackVisibleTopic` with `IntersectionObserver` (not `getBoundingClientRect` on every scroll event). |
| **3. Scroll reset to `0` on tab switch** | `JaegerApp.tsx:1907`, `unifiedShell.css:621` | Persist `scrollTop` + `isPinnedToBottom` per tab in the external store and restore inside `useLayoutEffect` when returning to the tab. |
| **4. `loadOlder` anchor race & post-paint composer flicker** | `nexus/Chat.tsx:654-668, 691`, `studio/Composer.tsx:77-82` | Scope `restoreAnchor` strictly to the prepend transaction ID (never null on concurrent append); move textarea auto-resize to `useLayoutEffect` / `field-sizing: content`. |

---

## Priority 3 — Make Tabs Feel Like Codex (Non-Blocking, Stateful, Zero Iframe Glitches)

| Bug | Exact Location | Concrete Fix |
|---|---|---|
| **1. Tabs disabled while streaming** | `studio/ChatTabs.tsx:29, 37`, `UnifiedChatSidebar.tsx:209, 244, 354`, `App.tsx:437` | Remove `disabled={busy}` from tab switching. Keep background tab streams updating their per-session store slice and display a calm live activity dot on streaming background tabs. |
| **2. Clicking Main Chat unmounts Avatar/Workspace/Activity panes** | `studio/App.tsx:447-464, 567-575` | Keep persistent panes mounted across chat switches (render Main Chat preview inside the chat pane slot only) and guard `openMainChat` against re-entrant clicks. |
| **3. Tab switches wipe drafts, scroll & 3D VRM context** | `studio/Workspace.tsx:17-27, 215`, `nexus/main.tsx:715-727`, `nexus/BotChat.tsx:67-128` | Lift drafts/filters into the per-tab store, sync `WorkTabs` with `location.hash`, add `key={activeBotId}` on `<BotChat>`, and preserve `<Stage>` / `<Chat>` across tab switches (`React 19 <Activity>` or hidden kept-alive container with saved scroll). |
| **4. Iframe reloads, dark-mode white flashes & 6-connection exhaustion** | `studio/product/ProductPage.tsx:38, 46-50, 75-78`, `ui/src/main.tsx:6`, `foundation.css:2-9`, `JaegerApp.tsx:493-494, 610-734` | **Immediate stopgap:** Apply `data-theme` synchronously before first paint (zero white flash), stop keying iframe on `theme`, disable Chat SSE + system polling in `JaegerApp` whenever mounted in a non-chat `?view=`, forward all navigation via origin-verified `postMessage`, and memoize `navigateProduct`. **Target architecture:** Mount `@jaeger/ui-features` views natively inside the single Studio shell and delete the nested `<iframe>` seam completely. |
| **5. CSS breakages & dead SSE listener** | `studio/app.css:530-536` vs `panes.css:15-18`, `panes.css:21, 57`, `DroidPage.tsx:218-241` | Fix `@media (max-width: 1150px)` blank `.activity` column; update `.messages` selector for `.studio-log-viewport` wrapper so messages align cleanly with `.composer`; replace `es.onmessage` in `DroidPage.tsx` with named SSE event listeners (`addEventListener`). |

---

## Priority 4 — Zero White Screens & God-File Decomposition

1. **Add React `ErrorBoundary` wrappers** around: root shell, every tab/pane, every `ExchangeRow`/`MessageRow`, `ReplyMarkdown`, `MermaidDiagram`, `Stage` (3D VRM), and `BrowserPane`. Guard all `new URL(...)` calls (`BrowserPane.tsx:134, 190`, `GatewayBrowser.tsx:17`) and `loadConfig()`/`pending()` rejections (`nexus/main.tsx:541, 608`).
2. **Fix `SessionStore` reconnect & rollback bugs** (`packages/jaeger-ui-sdk/src/store.ts:54-79, 115-125, 157-182`): preserve in-flight streaming turns on reconnect, flush pending rAF batch before immediate `applyEvent(..., true)`, and remove only the failed optimistic message ID on rollback (never reverting to stale `prevMessages`).
3. **Decompose oversized UI god-files below `< 500 LOC`** via Strangler-Fig slices:
   - `packages/jaeger-ui-features/src/JaegerApp.tsx` (`2,951 LOC`) → shell router + per-thread store + chat view + settings/modal controllers
   - `jaeger_ai/interfaces/nexus/web/src/Chat.tsx` (`1,029 LOC`) & `main.tsx` (`939 LOC`) → converged onto shared chat viewport & store
   - `jaeger_ai/interfaces/studio/web/src/App.tsx` (`871 LOC`) & `DroidPage.tsx` (`843 LOC`) → split into session store hook, chat pane, and droid control panels
