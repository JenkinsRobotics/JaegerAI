# Apple iOS 26–28 Liquid Glass & All-Device Adaptive UI Standard

Target platforms: **macOS (26–28 Tahoe+), iPadOS (26–28 — mini / Air / Pro 11" & 13" / Split View / Slide Over / Stage Manager), iOS (26–28 — SE / standard / Pro / Pro Max), and foldable iPhone Duo (folded cover + unfolded dual-segment book/tabletop)** — across **all screen resolutions, aspect ratios, pointer types, and portrait/landscape orientations**.

---

## 1. Apple Liquid Glass Design Laws (HIG Compliant)

1. **Strict Two-Layer Hierarchy (Floating Glass Chrome vs. Clean Content Canvas):**
   - **Floating Control / Navigation Layer ONLY:** Apply Liquid Glass material (`backdrop-filter: blur(24px) saturate(180%)`, subtle translucent fill, hairline top specular highlight, scroll-edge fade) strictly to floating tab bars, sidebars, toolbars, composer docks, command palettes, and sheets.
   - **Content Layer NEVER Uses Glass:** Chat transcripts, code blocks, tables, file editors, forms, and settings cards sit on crisp, high-legibility solid/tinted surfaces.
   - **Zero Glass-on-Glass Stacking:** Never stack translucent glass cards or drawers directly atop another translucent glass surface.
2. **Mandatory Accessibility Overrides (Treated as First-Class Frames):**
   - `@media (prefers-reduced-transparency: reduce)`: Swap ALL Liquid Glass materials to crisp opaque surfaces with clear hairline borders.
   - `@media (prefers-contrast: more)`: Enforce high-contrast borders and `>= 7:1` primary text contrast.
   - `@media (prefers-reduced-motion: reduce)`: Disable spring animations, glass highlight slosh, smooth-scroll easing, and paced streaming reveals.
   - **Dynamic Type Scaling:** Use fluid `rem` / `clamp()` typography tokens (zero fixed `px` heights on text containers) so text scales cleanly up to `200%` without overlapping or clipping.
3. **Synchronous First-Paint Theme Boot:**
   - Resolve `light` / `dark` + `prefers-reduced-transparency` in an inline `<head>` script before first paint AND keep `<meta name="theme-color">` synced — **zero `#f6f6f6` white flashes** in dark mode on boot or tab switch.

---

## 2. Edge-to-Edge Viewport, Safe Areas & Virtual Keyboard Discipline

Every HTML shell MUST declare:
```html
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
```

- **Safe-Area Tokens:** Define `--safe-top`, `--safe-right`, `--safe-bottom`, `--safe-left` via `env(safe-area-inset-*, 0px)`. Every top header, floating sidebar, bottom tab bar, and composer dock MUST clear Dynamic Island (portrait top, landscape left/right) and the Home Indicator.
- **Dynamic Viewport Height (`100dvh`) + `visualViewport` Keyboard Docking:** Never lock layouts to static `100vh` (breaks on iOS Safari address bar & soft keyboard). Anchor the chat composer cleanly above the active iOS/iPadOS software keyboard via `100dvh` + `window.visualViewport` height tracking.
- **Touch & Pointer Ergonomics:**
  - `@media (pointer: coarse)` (iPhone / iPad touch): Minimum **`44px × 44px`** interactive hit target on every button, tab, close icon, and toggle, with `touch-action: manipulation` (no 300ms tap delay or accidental double-tap zoom).
  - `@media (pointer: fine)` (macOS / iPad trackpad): Crisp hover states, desktop density, `⌘K` Command Palette, `⌘1–⌘9` tabs, `⌘N` new thread, `Esc` stop.

---

## 3. Adaptive Layout Across Every Apple Form Factor & Orientation

**Core Rule:** Use **CSS Container Queries (`@container`)**, **Fluid Grid/Flexbox**, and **CSS Viewport Segments** — NEVER hardcode device-name breakpoints (`isMobile` / `isIPad`) that shatter under iPad Stage Manager resizing or foldable unfolding!

| Size Class / Form Factor | Logical Width / Mode | Adaptive Shell Layout |
|---|---|---|
| **Compact Portrait** (iPhone SE → Pro Max, iPad Slide Over `320pt`, narrow Stage Manager) | `< 680px` | Single-column canvas + floating Liquid Glass bottom tab bar (max 5 primary tabs) + slide-over sheet for threads/inspectors. |
| **Compact Landscape** (iPhone sideways, `max-height: 500px`) | `orientation: landscape` & `height <= 500px` | Compact single-row chrome clearing `safe-area-inset-left/right` (Dynamic Island); collapse secondary chrome so chat & composer retain usable height with keyboard open. |
| **Foldable iPhone Duo (Unfolded)** | `@media (horizontal-viewport-segments: 2)` or `(vertical-viewport-segments: 2)` | Master-detail CSS Grid aligned strictly to `env(viewport-segment-width 0 0)` / `env(viewport-segment-left 1 0)` (Chat/Threads on Segment 0, Workspace/Preview/Droid/Avatar on Segment 1). **Zero controls or text crossing the fold/hinge gap.** State lives in external store so fold/unfold never interrupts streaming or drops drafts. |
| **Regular Medium** (iPad mini / iPad 11" Portrait / Split View / mid-size Mac window) | `680px – 1023px` | Collapsible Liquid Glass icon rail + full primary workspace; right inspector opens as non-destructive overlay sheet (never a dead blank column!). |
| **Regular Expanded** (iPad 11" & 13" Landscape, MacBook 13"–16") | `1024px – 1359px` | Edge-to-edge Liquid Glass left sidebar + Codex multi-tab top bar + primary chat/workspace pane + optional toggleable right pane. |
| **Ultra-Wide Desktop** (MacBook 16", Studio Display 5K, Pro Display XDR 6K) | `>= 1360px` | 3-column Codex workbench (Sidebar + Centered `<= 76ch` readable Chat column + Resizable Right Inspector/Workspace/Avatar pane). Prose never stretches 2,000px edge-to-edge. |

---

## 4. Apple Multi-Device Playwright Verification Matrix (Required Gate)

Every responsive / layout / shell PR MUST pass automated headless Chromium checks across these **14 Apple profiles** (portrait, landscape, Split View, Stage Manager, foldable dual-segment, and 5K desktop):

1. `iphone-se-portrait` (`375×667`) & `iphone-se-landscape` (`667×375`)
2. `iphone-pro-portrait` (`402×874`) & `iphone-pro-landscape` (`874×402`) + simulated safe-area insets
3. `iphone-promax-portrait` (`440×956`) & `iphone-promax-landscape` (`956×440`)
4. `iphone-duo-folded` (`380×840`) & `iphone-duo-unfolded-book` (`760×840` dual-segment) & `iphone-duo-tabletop` (`840×760`)
5. `ipad-slide-over` (`320×834`) & `ipad-mini-portrait` (`744×1133`) & `ipad-mini-landscape` (`1133×744`)
6. `ipad-pro-11-split` (`500×834`) & `ipad-pro-13-stage-manager` (`920×780`) & `ipad-pro-13-landscape` (`1376×1032`)
7. `macbook-14` (`1512×982`) & `studio-display-5k` (`2560×1440`)

**Mechanical Pass Criteria (Every Profile):**
- `scrollWidth <= innerWidth + 2` (zero horizontal overflow)
- `0` obscured/clipped buttons or inputs across safe areas & foldable hinge zone
- Touch hit targets `>= 44×44px` on all `pointer: coarse` profiles
- Live multi-token streaming + rotation/resize preserves draft, scroll anchor, and 100% of tokens
- Passes under `prefers-color-scheme: dark` (zero white flash), `prefers-reduced-transparency: reduce`, `prefers-reduced-motion: reduce`, and `200%` root font scale
- `CLS < 0.05`, `0` console errors, `0` uncaught page errors
