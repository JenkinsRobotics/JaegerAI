# @jaeger/design-tokens

Canonical Jaeger design tokens: one source of truth for every Jaeger surface.
Locked decisions D4 and the architecture in *Jaeger Unified Design Spec & Mobile Fix List* (2026-12-19).

## Source

`tokens/jaeger-tokens.json` is the only file to edit. It holds light/dark semantic colours
(Jaeger Blue `#0b62d6` light fill, `#1f6fe5` dark fill, `#5ea2ff` dark text), surfaces, text,
borders, status, chat bubbles, Liquid Glass (86% material + scrim), system typography, 8 pt spacing,
radii, motion, the locked breakpoints and device geometry, the declared WCAG contrast pairs and the
VS Code mapping.

## Commands

```sh
npm run build    # regenerate dist/ (deterministic)
npm run verify   # schema, WCAG 2.2 AA contrast (incl. glass alpha compositing), font hygiene, dist sync
npm test         # node:test unit tests
npm run check    # verify + test
node scripts/generate.mjs --check   # fail if any generated file is stale or hand-edited
```

No dependencies; Node >= 18.

## Generated outputs (`dist/`, committed, do not edit)

| File | Consumer |
|---|---|
| `jaeger-tokens.css` | `frontend/nexus`: `--jg-*` variables. Light on `:root`, dark via `prefers-color-scheme` and `[data-theme="dark"]`, `[data-theme="light"]` override, reduced motion, safe-area helpers (`.jg-safe-*`), glass helpers (`.jg-glass`, `.jg-glass-text`), breakpoint and layout custom properties. Import first. |
| `jaeger-vscode.css` | `jaeger-chat`: `--vscode-*: var(--jg-*, <Jaeger fallback>)`. Load after `jaeger-tokens.css`. Inside VS Code, host `--vscode-*` values still apply where the host stylesheet wins. |
| `JaegerTheme.swift` | Thin macOS / iOS WKWebView shells: `JaegerTheme.Light/Dark` sRGB colours (window, splash, chrome), spacing, radii, motion, breakpoints, safe-area constants. Shells draw no chat or navigation UI. |
| `index.mjs`, `index.d.ts` | Typed ESM export of the resolved tokens. |

## Rules

- System font stack only; no bundled or third-party fonts.
- Text on Liquid Glass uses the 86% material plus scrim (`.jg-glass-text`); `prefers-reduced-transparency` falls back to opaque elevated surface.
- Touch targets >= 44 px; composer input >= 16 px on touch.
- `border-subtle` and `border-default` are decorative separators; use `border-strong` for control boundaries (>= 3:1).

## Licence

Apache-2.0. See `LICENSE` and `NOTICE` (credits Jonathan Jenkins and Jenkins Robotics for the AetherStudio token structure).
