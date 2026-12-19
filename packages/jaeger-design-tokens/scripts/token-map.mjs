// Legacy -> Jaeger token mapping table for the Nexus token-migration codemod.
// Every value on the right MUST be a --jg-* custom property defined in dist/jaeger-tokens.css
// (checked by test/codemod.test.mjs and by the codemod itself at startup).

// 1. Legacy --aether-* custom properties that are USED in frontend/nexus/src (references).
//    Role-based mapping onto the semantic Jaeger tokens.
export const AETHER_MAP = {
  // text
  "--aether-color-text": "--jg-text-primary",
  "--aether-color-fg-primary": "--jg-text-primary",
  "--aether-color-text-soft": "--jg-text-secondary",
  "--aether-color-text-dim": "--jg-text-secondary",
  "--aether-color-text-faint": "--jg-text-muted",
  "--aether-color-text-muted": "--jg-text-muted",
  "--aether-color-fg-muted": "--jg-text-muted",
  "--aether-color-text-on-selected": "--jg-text-on-accent",
  "--aether-color-text-segment-selected": "--jg-text-on-accent",
  // accent
  "--aether-color-accent": "--jg-accent",
  "--aether-color-accent-strong": "--jg-accent-hover",
  "--aether-color-accent-icon": "--jg-accent-text",
  "--aether-color-selection-edge": "--jg-accent-text",
  // surfaces
  "--aether-color-bg-app": "--jg-surface-canvas",
  "--aether-color-bg-canvas": "--jg-surface-canvas",
  "--aether-color-bg-shell": "--jg-surface-canvas",
  "--aether-color-bg-panel": "--jg-surface-elevated",
  "--aether-color-bg-surface": "--jg-surface-elevated",
  "--aether-color-bg-bar": "--jg-surface-elevated",
  "--aether-color-bg-rail": "--jg-surface-subtle",
  "--aether-color-bg-inset": "--jg-surface-sunken",
  "--aether-color-bg-control": "--jg-surface-subtle",
  "--aether-color-bg-hover": "--jg-surface-overlay",
  "--aether-color-bg-row-hover": "--jg-surface-overlay",
  "--aether-color-bg-control-hover": "--jg-surface-overlay",
  "--aether-color-bg-selected": "--jg-accent",
  "--aether-color-bg-segment-selected": "--jg-accent",
  // borders
  "--aether-color-border-subtle": "--jg-border-subtle",
  "--aether-color-border": "--jg-border-default",
  "--aether-color-border-control": "--jg-border-strong",
  "--aether-color-border-control-hover": "--jg-border-strong",
  "--aether-color-border-focus": "--jg-border-focus",
  // status
  "--aether-color-ok": "--jg-success-text",
  "--aether-color-success": "--jg-success-text",
  "--aether-color-warn": "--jg-warning-text",
  "--aether-color-warning": "--jg-warning-text",
  "--aether-color-error": "--jg-danger-text",
  "--aether-color-danger": "--jg-danger-text",
  // typography (system fonts only, Rev 3)
  "--aether-font-family": "--jg-font-sans",
  "--aether-font-display": "--jg-font-sans",
  "--aether-font-mono": "--jg-font-mono",
  "--aether-font-size-body": "--jg-font-size-small",
  "--aether-font-size-label": "--jg-font-size-caption",
  "--aether-font-size-caption": "--jg-font-size-caption",
  "--aether-font-weight-strong": "--jg-font-weight-strong",
  // radii
  "--aether-radius-button": "--jg-radius-sm",
  "--aether-radius-control": "--jg-radius-sm",
  "--aether-radius-field": "--jg-radius-sm",
  "--aether-radius-row": "--jg-radius-sm",
  "--aether-radius-panel": "--jg-radius-md",
  "--aether-radius-pill": "--jg-radius-pill",
  // spacing (Aether 3/5/7/9/13 px -> Jaeger 8 pt grid 4/8/12/16/24 px)
  "--aether-space-1": "--jg-space-1",
  "--aether-space-2": "--jg-space-2",
  "--aether-space-3": "--jg-space-3",
  "--aether-space-4": "--jg-space-4",
  "--aether-space-5": "--jg-space-5",
  // sizes
  "--aether-size-topbar": "--jg-layout-header-height",
  "--aether-size-rail": "--jg-layout-rail-width",
  "--aether-size-sidebar": "--jg-layout-sidebar-min-width",
  "--aether-size-control": "--jg-pointer-target-min",
  // motion
  "--aether-motion-fast": "--jg-motion-fast",
  "--aether-motion-base": "--jg-motion-base",
  "--aether-motion-slow": "--jg-motion-slow",
  "--aether-motion-ease": "--jg-motion-easing-standard",
  "--aether-motion-ease-out": "--jg-motion-easing-out",
};

// 2. Legacy --aether-* names with no safe 1:1 Jaeger token: manual review, with candidates.
export const AETHER_MANUAL = {
  "--aether-color-scrim": ["--jg-glass-chrome-scrim"],
  "--aether-color-shadow": [],
  "--aether-shadow-1": [],
  "--aether-shadow-2": [],
  "--aether-shadow-3": [],
  "--aether-material": ["--jg-glass-chrome-bg-86"],
  "--aether-focus-halo": ["--jg-border-focus"],
  "--aether-control-shadow": [],
  "--aether-control-hover-shadow": [],
  "--aether-control-border-width": [],
  "--aether-control-padding-x": ["--jg-space-3"],
  "--aether-control-padding-y": ["--jg-space-2"],
  "--aether-font-size-micro": ["--jg-font-size-caption"],
  "--aether-font-letter-caps": [],
  "--aether-motion-ease-spring": ["--jg-motion-easing-out"],
  "--aether-size-grid": ["--jg-space-1"],
  "--aether-size-row": ["--jg-touch-target-min", "--jg-pointer-target-min"],
  "--aether-size-icon-slot": ["--jg-touch-target-min"],
  "--aether-size-ribbon": [],
  "--aether-size-statusbar": [],
  "--aether-selection-cell-inset": [],
  "--aether-selection-cell-gap": [],
  "--aether-selection-cell-radius": [],
  // Aether CAD viewport palette: out of scope for the chat UI migration.
  "--aether-viewport-bg-top": [],
  "--aether-viewport-bg-bottom": [],
  "--aether-viewport-grid": [],
  "--aether-viewport-grid-axis": [],
  "--aether-viewport-selection": [],
  "--aether-viewport-hover": [],
  "--aether-viewport-part": [],
  "--aether-viewport-part-shade": [],
  "--aether-viewport-part-edge": [],
  "--aether-viewport-cavity": [],
  "--aether-viewport-sketch": [],
  "--aether-viewport-sketch-constrained": [],
  "--aether-viewport-construction": [],
  "--aether-color-part": [],
  "--aether-color-joint": [],
  "--aether-color-hardware": [],
};

// 3. Raw colour literals -> --jg-* (keys are normalised lowercase #rrggbb / #rrggbbaa).
//    Only role-unambiguous brand/status/known surface colours are auto-mapped.
//    Alpha variants are mapped only when the translucent literal is a known token value.
export const COLOR_MAP = {
  // Aether / Tailwind-style blues used as accent
  "#3b82f6": "--jg-accent",
  "#1d4ed8": "--jg-accent-hover",
  "#60a5fa": "--jg-accent-text",
  // Hermes-skin blues
  "#2323f0": "--jg-accent",
  "#0000f2": "--jg-accent",
  "#0000ef": "--jg-accent",
  "#4141ff": "--jg-accent-hover",
  "#8585ff": "--jg-accent-text",
  // Hermes-skin dark surfaces
  "#0d0d20": "--jg-surface-canvas",
  "#0d0d23": "--jg-surface-canvas",
  "#0b0b1a": "--jg-surface-canvas",
  "#0b0b18": "--jg-surface-canvas",
  // status (Tailwind palette)
  "#ef4444": "--jg-danger-text",
  "#10b981": "--jg-success-text",
  "#34d399": "--jg-success-text",
  "#f59e0b": "--jg-warning-text",
};

// 4. Raw colour literals that are intentionally NOT auto-mapped, with suggested candidates.
//    Anything not in COLOR_MAP or here is reported as manual review with nearest-token suggestions.
export const COLOR_MANUAL = {
  "#ffffff": ["--jg-surface-elevated", "--jg-text-on-accent"],
  "#fff": ["--jg-surface-elevated", "--jg-text-on-accent"],
  "#000000": ["--jg-surface-sunken", "--jg-text-primary"],
  "#000": ["--jg-surface-sunken", "--jg-text-primary"],
  "#f2f2f2": ["--jg-text-primary", "--jg-surface-subtle"],
  "#eee": ["--jg-text-primary", "--jg-border-default"],
  "#eeeeee": ["--jg-text-primary", "--jg-border-default"],
  "#f1f5fa": ["--jg-text-primary"],
  "#46596f": ["--jg-border-strong"],
};

// 5. Third-party / bundled font families that violate "system font only" when named in font stacks.
export const THIRD_PARTY_FONTS = ["Mona Sans", "Oswald", "JetBrains Mono", "Inter", "Cascadia Code", "Roboto", "Noto Sans Thai", "Sukhumvit Set"];

// 6. Files whose colour literals are token DEFINITIONS (legacy palette source), not usages.
export const TOKEN_DEFINITION_FILES = [/(^|\/)aether-tokens\.css$/, /(^|\/)jaeger-tokens\.css$/, /(^|\/)tokens\.css$/];
