#!/usr/bin/env node
// Deterministic generator for @jaeger/design-tokens.
//   node scripts/generate.mjs          write dist/
//   node scripts/generate.mjs --check  exit 1 if any dist/ file is stale or missing
import { mkdirSync, readFileSync, writeFileSync, existsSync, realpathSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { ROOT, loadTokens, tokenHash, header, THEMES, cssFontStack, kebab, camel, pascal, parseColor, px } from "./lib.mjs";

const v = (t) => t.$value;

function colorDecls(tokens, theme, indent = "  ") {
  return Object.entries(tokens.color[theme]).map(([k, t]) => indent + "--jg-" + k + ": " + v(t) + ";");
}

function sharedDecls(tokens) {
  const out = [];
  out.push("  /* Typography (system fonts only) */");
  out.push("  --jg-font-sans: " + cssFontStack(v(tokens.font["family-sans"])) + ";");
  out.push("  --jg-font-mono: " + cssFontStack(v(tokens.font["family-mono"])) + ";");
  for (const [k, t] of Object.entries(tokens.font)) {
    if (k.startsWith("family-")) continue;
    out.push("  --jg-font-" + k.replace(/^size-/, "size-").replace(/^weight-/, "weight-").replace(/^line-height-/, "line-height-") + ": " + v(t) + ";");
  }
  out.push("  /* Spacing (8 pt grid) */");
  for (const [k, t] of Object.entries(tokens.space)) out.push("  --jg-space-" + k + ": " + v(t) + ";");
  out.push("  /* Radii */");
  for (const [k, t] of Object.entries(tokens.radius)) out.push("  --jg-radius-" + k + ": " + v(t) + ";");
  out.push("  /* Sizes */");
  for (const [k, t] of Object.entries(tokens.size)) out.push("  --jg-" + k + ": " + v(t) + ";");
  out.push("  /* Motion */");
  for (const [k, t] of Object.entries(tokens.motion)) {
    const val = Array.isArray(v(t)) ? "cubic-bezier(" + v(t).join(", ") + ")" : v(t);
    out.push("  --jg-motion-" + k.replace(/^duration-/, "").replace(/^easing-/, "easing-") + ": " + val + ";");
  }
  out.push("  /* Locked breakpoints & device geometry (Unified Design Spec section B) */");
  for (const [k, t] of Object.entries(tokens.layout)) {
    if (k.startsWith("$")) continue;
    out.push("  --jg-" + (/-(min|max)$/.test(k) ? "bp-" : "layout-") + k + ": " + v(t) + (typeof v(t) === "number" && !k.includes("segments") ? "" : "") + ";");
  }
  out.push("  /* Safe-area insets (requires viewport-fit=cover) */");
  for (const side of ["top", "bottom", "left", "right"]) out.push("  --jg-safe-" + side + ": env(safe-area-inset-" + side + ", 0px);");
  return out;
}

export function genCss(tokens, hash) {
  const L = [];
  L.push(header("css", hash).trimEnd());
  L.push("");
  L.push(":root {");
  L.push("  color-scheme: light dark;");
  L.push("  /* Colour: light (default) */");
  L.push(...colorDecls(tokens, "light"));
  L.push(...sharedDecls(tokens));
  L.push("}");
  L.push("");
  L.push("/* Explicit light selection wins over the system preference. */");
  L.push(':root[data-theme="light"], [data-theme="light"] {');
  L.push("  color-scheme: light;");
  L.push(...colorDecls(tokens, "light"));
  L.push("}");
  L.push("");
  L.push("@media (prefers-color-scheme: dark) {");
  L.push('  :root:not([data-theme="light"]) {');
  L.push("    color-scheme: dark;");
  L.push(...colorDecls(tokens, "dark", "    "));
  L.push("  }");
  L.push("}");
  L.push("");
  L.push(':root[data-theme="dark"], [data-theme="dark"] {');
  L.push("  color-scheme: dark;");
  L.push(...colorDecls(tokens, "dark"));
  L.push("}");
  L.push("");
  L.push("/* Liquid Glass chrome: thick 86% material; add the scrim wherever text sits on glass. */");
  L.push(".jg-glass {");
  L.push("  background: var(--jg-glass-chrome-bg-86);");
  L.push("  -webkit-backdrop-filter: var(--jg-glass-blur);");
  L.push("  backdrop-filter: var(--jg-glass-blur);");
  L.push("  border-color: var(--jg-glass-border);");
  L.push("}");
  L.push(".jg-glass-text {");
  L.push("  background: linear-gradient(var(--jg-glass-chrome-scrim), var(--jg-glass-chrome-scrim)), var(--jg-glass-chrome-bg-86);");
  L.push("}");
  L.push("@media (prefers-reduced-transparency: reduce) {");
  L.push("  .jg-glass, .jg-glass-text { background: var(--jg-surface-elevated); -webkit-backdrop-filter: none; backdrop-filter: none; }");
  L.push("}");
  L.push("");
  L.push("/* Safe-area helpers */");
  L.push(".jg-safe-area { padding-top: var(--jg-safe-top); padding-bottom: var(--jg-safe-bottom); padding-left: var(--jg-safe-left); padding-right: var(--jg-safe-right); }");
  L.push(".jg-safe-top { padding-top: var(--jg-safe-top); }");
  L.push(".jg-safe-bottom { padding-bottom: var(--jg-safe-bottom); }");
  L.push(".jg-safe-inline { padding-left: var(--jg-safe-left); padding-right: var(--jg-safe-right); }");
  L.push("");
  L.push("/* Reduced motion */");
  L.push("@media (prefers-reduced-motion: reduce) {");
  L.push("  :root {");
  for (const k of ["fast", "base", "slow"]) L.push("    --jg-motion-" + k + ": var(--jg-motion-reduced-motion);");
  L.push("  }");
  L.push("  *, *::before, *::after { animation-duration: var(--jg-motion-reduced-motion) !important; transition-duration: var(--jg-motion-reduced-motion) !important; }");
  L.push("}");
  L.push("");
  return L.join("\n");
}

export function genVscode(tokens, hash) {
  const L = [];
  L.push(header("css", hash).trimEnd());
  L.push("/* jaeger-chat: maps --vscode-* onto --jg-* with Jaeger fallbacks. Load dist/jaeger-tokens.css first.");
  L.push("   Inside VS Code the host defines --vscode-*; set data-jaeger-theme=\"host\" on the webview root to keep host colours. */");
  L.push("");
  const block = (theme, indent) => {
    const out = [];
    for (const [vs, jg] of Object.entries(tokens.vscode.map)) {
      out.push(indent + "--vscode-" + vs + ": var(--jg-" + jg + ", " + v(tokens.color[theme][jg]) + ");");
    }
    for (const [vs, f] of Object.entries(tokens.vscode.fonts)) {
      out.push(indent + "--vscode-" + vs + ": var(--jg-" + f + ");");
    }
    out.push(indent + "--vscode-font-size: var(--jg-font-size-body-app);");
    out.push(indent + "--vscode-cornerRadius-small: var(--jg-radius-sm);");
    out.push(indent + "--vscode-cornerRadius-medium: var(--jg-radius-md);");
    out.push(indent + "--vscode-cornerRadius-large: var(--jg-radius-lg);");
    out.push(indent + "--vscode-cornerRadius-circle: var(--jg-radius-pill);");
    return out;
  };
  L.push(':root, [data-theme="light"] {');
  L.push(...block("light", "  "));
  L.push("}");
  L.push("");
  L.push("@media (prefers-color-scheme: dark) {");
  L.push('  :root:not([data-theme="light"]) {');
  L.push(...block("dark", "    "));
  L.push("  }");
  L.push("}");
  L.push("");
  L.push('[data-theme="dark"] {');
  L.push(...block("dark", "  "));
  L.push("}");
  L.push("");
  return L.join("\n");
}

function swiftColor(name, value, indent) {
  const c = parseColor(value);
  const f = (x) => (x / 255).toFixed(4);
  return [
    indent + "/// " + value,
    indent + "public static let " + name + " = JaegerColor(red: " + f(c.r) + ", green: " + f(c.g) + ", blue: " + f(c.b) + ", alpha: " + c.a.toFixed(3) + ', hex: "' + value + '")',
  ];
}

export function genSwift(tokens, hash) {
  const L = [];
  L.push(header("swift", hash).trimEnd());
  L.push("// Thin macOS / iOS WKWebView shells only: window, splash and chrome colours, metrics, safe areas.");
  L.push("// All chat and navigation UI is rendered by frontend/nexus.");
  L.push("");
  L.push("import Foundation");
  L.push("");
  L.push("/// Platform-independent sRGB colour. Shells convert to NSColor / UIColor / SwiftUI Color.");
  L.push("public struct JaegerColor: Equatable, Sendable {");
  L.push("    public let red: Double");
  L.push("    public let green: Double");
  L.push("    public let blue: Double");
  L.push("    public let alpha: Double");
  L.push("    public let hex: String");
  L.push("    public init(red: Double, green: Double, blue: Double, alpha: Double = 1, hex: String) {");
  L.push("        self.red = red; self.green = green; self.blue = blue; self.alpha = alpha; self.hex = hex");
  L.push("    }");
  L.push("}");
  L.push("");
  L.push("public enum JaegerTheme {");
  L.push('    public static let version = "' + v(tokens.meta.version) + '"');
  L.push("");
  for (const theme of THEMES) {
    L.push("    /// Colour tokens, " + theme + " appearance.");
    L.push("    public enum " + pascal(theme) + " {");
    for (const [k, t] of Object.entries(tokens.color[theme])) {
      if (k === "glass-blur") { L.push("        /// backdrop-filter for Liquid Glass chrome"); L.push('        public static let glassBlur = "' + v(t) + '"'); continue; }
      L.push(...swiftColor(camel(k), v(t), "        "));
    }
    L.push("    }");
    L.push("");
  }
  L.push("    public enum Font {");
  L.push("        public static let familySans: [String] = [" + v(tokens.font["family-sans"]).map((s) => '"' + s + '"').join(", ") + "]");
  L.push("        public static let familyMono: [String] = [" + v(tokens.font["family-mono"]).map((s) => '"' + s + '"').join(", ") + "]");
  for (const [k, t] of Object.entries(tokens.font)) {
    if (k.startsWith("family-")) continue;
    const val = v(t);
    if (typeof val === "number") L.push("        public static let " + camel(k) + ": Double = " + val);
    else L.push("        public static let " + camel(k) + ": Double = " + px(val));
  }
  L.push("    }");
  L.push("");
  L.push("    /// Spacing on the 8 pt grid, in points.");
  L.push("    public enum Spacing {");
  for (const [k, t] of Object.entries(tokens.space)) L.push("        public static let space" + k + ": Double = " + px(v(t)));
  L.push("    }");
  L.push("");
  L.push("    public enum Radius {");
  for (const [k, t] of Object.entries(tokens.radius)) L.push("        public static let " + camel(k) + ": Double = " + px(v(t)));
  L.push("    }");
  L.push("");
  L.push("    public enum Motion {");
  for (const k of ["duration-fast", "duration-base", "duration-slow", "reduced-motion"]) L.push("        /// seconds\n        public static let " + camel(k.replace(/^duration-/, "")) + ": Double = " + (px(v(tokens.motion[k])) / 1000).toFixed(3));
  L.push("    }");
  L.push("");
  L.push("    /// Locked breakpoints (container width, CSS px / points) and device geometry.");
  L.push("    public enum Layout {");
  L.push("        public static let touchTargetMin: Double = " + px(v(tokens.size["touch-target-min"])));
  L.push("        public static let pointerTargetMin: Double = " + px(v(tokens.size["pointer-target-min"])));
  for (const [k, t] of Object.entries(tokens.layout)) {
    if (k.startsWith("$")) continue;
    L.push("        public static let " + camel(k) + ": Double = " + px(v(t)));
  }
  L.push("        /// Layout class for a container width (points).");
  L.push("        public static func layoutClass(forWidth width: Double) -> String {");
  L.push("            if width < mediumMin { return \"compact\" }");
  L.push("            if width < regularMin { return \"medium\" }");
  L.push("            if width < expandedMin { return \"regular\" }");
  L.push("            if width < wideMin { return \"expanded\" }");
  L.push("            return \"wide\"");
  L.push("        }");
  L.push("    }");
  L.push("");
  L.push("    /// Safe-area bridging: shells inject these into the web view as CSS custom properties.");
  L.push("    public enum SafeArea {");
  for (const side of ["top", "bottom", "left", "right"]) L.push('        public static let cssInset' + pascal(side) + ' = "env(safe-area-inset-' + side + ', 0px)"');
  L.push('        public static let viewportMeta = "width=device-width, initial-scale=1, viewport-fit=cover"');
  L.push("    }");
  L.push("}");
  L.push("");
  return L.join("\n");
}

function plain(group) {
  const o = {};
  for (const [k, t] of Object.entries(group)) { if (!k.startsWith("$")) o[k] = t.$value; }
  return o;
}

export function genIndex(tokens, hash) {
  const data = {
    meta: plain(tokens.meta),
    color: { light: plain(tokens.color.light), dark: plain(tokens.color.dark) },
    font: plain(tokens.font),
    space: plain(tokens.space),
    radius: plain(tokens.radius),
    size: plain(tokens.size),
    motion: plain(tokens.motion),
    layout: plain(tokens.layout),
  };
  const L = [];
  L.push(header("js", hash).trimEnd());
  L.push("export const tokens = " + JSON.stringify(data, null, 2) + ";");
  L.push("export const color = tokens.color;");
  L.push("export const font = tokens.font;");
  L.push("export const space = tokens.space;");
  L.push("export const radius = tokens.radius;");
  L.push("export const size = tokens.size;");
  L.push("export const motion = tokens.motion;");
  L.push("export const layout = tokens.layout;");
  L.push("export const sourceSha256 = \"" + hash + "\";");
  L.push("export default tokens;");
  L.push("");
  return L.join("\n");
}

export function genDts(tokens, hash) {
  const L = [];
  L.push(header("js", hash).trimEnd());
  const union = (group, numeric = false) => Object.keys(group).filter((k) => !k.startsWith("$")).map((k) => JSON.stringify(k)).join(" | ");
  L.push("export type JaegerThemeName = \"light\" | \"dark\";");
  L.push("export type JaegerColorToken = " + union(tokens.color.light) + ";");
  L.push("export interface JaegerTokens {");
  L.push("  readonly meta: Readonly<Record<string, string>>;");
  L.push("  readonly color: Readonly<Record<JaegerThemeName, Readonly<Record<JaegerColorToken, string>>>>;");
  L.push("  readonly font: Readonly<Record<string, string | number | readonly string[]>>;");
  L.push("  readonly space: Readonly<Record<" + union(tokens.space) + ", string>>;");
  L.push("  readonly radius: Readonly<Record<" + union(tokens.radius) + ", string>>;");
  L.push("  readonly size: Readonly<Record<string, string>>;");
  L.push("  readonly motion: Readonly<Record<string, string | readonly number[]>>;");
  L.push("  readonly layout: Readonly<Record<string, string | number>>;");
  L.push("}");
  L.push("export declare const tokens: JaegerTokens;");
  L.push("export declare const color: JaegerTokens[\"color\"];");
  L.push("export declare const font: JaegerTokens[\"font\"];");
  L.push("export declare const space: JaegerTokens[\"space\"];");
  L.push("export declare const radius: JaegerTokens[\"radius\"];");
  L.push("export declare const size: JaegerTokens[\"size\"];");
  L.push("export declare const motion: JaegerTokens[\"motion\"];");
  L.push("export declare const layout: JaegerTokens[\"layout\"];");
  L.push("export declare const sourceSha256: string;");
  L.push("export default tokens;");
  L.push("");
  return L.join("\n");
}

export function buildOutputs(tokens = loadTokens(), hash = tokenHash()) {
  return {
    "dist/jaeger-tokens.css": genCss(tokens, hash),
    "dist/jaeger-vscode.css": genVscode(tokens, hash),
    "dist/JaegerTheme.swift": genSwift(tokens, hash),
    "dist/index.mjs": genIndex(tokens, hash),
    "dist/index.d.ts": genDts(tokens, hash),
  };
}

function main() {
  const check = process.argv.includes("--check");
  const outputs = buildOutputs();
  const stale = [];
  for (const [rel, content] of Object.entries(outputs)) {
    const p = join(ROOT, rel);
    if (check) {
      if (!existsSync(p) || readFileSync(p, "utf8") !== content) stale.push(rel);
    } else {
      mkdirSync(join(ROOT, "dist"), { recursive: true });
      writeFileSync(p, content);
      console.log("wrote " + rel);
    }
  }
  if (check) {
    if (stale.length) { console.error("STALE generated files: " + stale.join(", ")); process.exit(1); }
    console.log("dist/ is in sync with tokens/jaeger-tokens.json (" + Object.keys(outputs).length + " files)");
  }
}

// Compare real paths so the CLI still runs when invoked through a symlinked directory (e.g. macOS /var -> /private/var).
function isMain() {
  if (!process.argv[1]) return false;
  try { return realpathSync(fileURLToPath(import.meta.url)) === realpathSync(process.argv[1]); } catch { return false; }
}
if (isMain()) main();
