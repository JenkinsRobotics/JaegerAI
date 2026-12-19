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

## Nexus token migration (`scripts/codemod-tokens.mjs`, mapping in `scripts/token-map.mjs`)

Audits `frontend/nexus/src` (default target) for legacy `--aether-*` references, raw hex/rgb/rgba colour
literals and third-party fonts, and maps them to `--jg-*` tokens. **Read-only unless `--apply` is given.**

```sh
npm run audit:nexus                                   # dry-run audit of ../../frontend/nexus/src (never writes)
node scripts/codemod-tokens.mjs --target <dir> --json  # machine-readable report
npm run lint:tokens                                   # CI gate: exit 1 if legacy refs, raw colours or font violations remain
node scripts/codemod-tokens.mjs --lint --max-legacy 40 # ratchet: fail only above a budget while burning down
node scripts/codemod-tokens.mjs --lint --allowlist allow.txt
node scripts/codemod-tokens.mjs --target <dir> --apply # rewrite mapped items in place (idempotent)
```

- Mapped `--aether-*` references become the `--jg-*` token for the same role; unmapped names (scrim, shadows,
  CAD viewport palette, ...) are listed for manual review. Legacy `--aether-*` definitions are reported, never renamed.
- Only role-unambiguous colour literals (accent blues, status colours, known Hermes-skin surfaces) are auto-mapped to
  `var(--jg-*)`. White, black, translucent overlays and other literals are manual review with suggested candidates.
  Colours in token definition files (`aether-tokens.css`) and in canvas/WebGL scripts are never rewritten.
- `@font-face`, external font URLs and third-party families (Mona Sans, Oswald, JetBrains Mono, Inter, ...) are flagged
  as Rev 3 "system fonts only" violations.
- Allowlist file: one entry per line, `#` comments allowed; `path/to/file.css` skips a file, `--aether-x` or `#fff`
  skips that name/literal, `file|match` scopes a match to one file. JSON arrays of `{file, match}` also work.
- Mentions inside comments are counted in the report but never rewritten or linted.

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
