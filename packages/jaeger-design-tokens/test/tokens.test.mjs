import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, existsSync, writeFileSync, mkdtempSync, cpSync, rmSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { execFileSync } from "node:child_process";
import { ROOT, loadTokens, validateSchema, auditContrast, contrastRatio, composite, parseColor, THEMES } from "../scripts/lib.mjs";
import { buildOutputs } from "../scripts/generate.mjs";

const tokens = loadTokens();
const dist = (f) => readFileSync(join(ROOT, "dist", f), "utf8");

test("WCAG contrast math matches reference values", () => {
  assert.equal(contrastRatio("#000000", "#ffffff").toFixed(2), "21.00");
  assert.equal(contrastRatio("#ffffff", "#ffffff").toFixed(2), "1.00");
  assert.equal(contrastRatio("#ffffff", "#0b62d6").toFixed(2), "5.63");
  assert.equal(contrastRatio("#ffffff", "#1f6fe5").toFixed(2), "4.70");
  assert.equal(contrastRatio("#767676", "#ffffff") >= 4.5, true);
  assert.equal(contrastRatio("#777777", "#ffffff") < 4.6, true);
});

test("sRGB alpha compositing: 50% black over white is mid grey", () => {
  const c = composite(parseColor("rgba(0, 0, 0, 0.5)"), parseColor("#ffffff"));
  assert.equal(Math.round(c.r), 128);
  // translucent fg is composited before measuring
  assert.equal(Math.round(c.g), 128);
  assert.ok(Math.abs(contrastRatio("rgba(0, 0, 0, 0.5)", "#ffffff") - contrastRatio("#808080", "#ffffff")) < 0.05);
});

test("glass 86% worst case matches the locked spec (dark 5.10, light 5.47 for text-secondary)", () => {
  const dark = composite(parseColor("rgba(31, 31, 31, 0.86)"), parseColor("#ffffff"));
  const light = composite(parseColor("rgba(255, 255, 255, 0.86)"), parseColor("#000000"));
  // Spec rounds the composited colour to 8-bit hex before measuring; allow that rounding.
  assert.ok(Math.abs(contrastRatio("#b3b3b3", dark) - 5.10) < 0.05, String(contrastRatio("#b3b3b3", dark)));
  assert.ok(Math.abs(contrastRatio("#545454", light) - 5.47) < 0.05, String(contrastRatio("#545454", light)));
});

test("schema integrity", () => {
  assert.deepEqual(validateSchema(tokens), []);
  const broken = structuredClone(tokens);
  delete broken.color.dark["border-focus"];
  assert.ok(validateSchema(broken).some((e) => e.includes("border-focus")));
});

for (const theme of THEMES) {
  test("all " + theme + " contrast pairs meet WCAG AA", () => {
    const rs = auditContrast(tokens).filter((r) => r.theme === theme);
    assert.ok(rs.length >= 70, "expected a full audit, got " + rs.length);
    const bad = rs.filter((r) => !r.pass).map((r) => r.id + " " + r.ratio.toFixed(2));
    assert.deepEqual(bad, []);
  });
}

test("Liquid Glass 86% + scrim passes AA in both themes", () => {
  const g = auditContrast(tokens).filter((r) => r.id.startsWith("glass"));
  assert.equal(g.length, tokens.contrast.glass.length);
  assert.ok(g.every((r) => r.pass));
});

test("a failing pair is detected", () => {
  const bad = structuredClone(tokens);
  bad.color.light["text-muted"].$value = "#bbbbbb";
  assert.ok(auditContrast(bad).some((r) => !r.pass));
});

test("generator is deterministic", () => {
  const a = buildOutputs(), b = buildOutputs();
  assert.deepEqual(a, b);
  const tmp = mkdtempSync(join(tmpdir(), "jg-tokens-"));
  try {
    cpSync(ROOT, tmp, { recursive: true, filter: (s) => !s.includes("node_modules") });
    execFileSync(process.execPath, [join(tmp, "scripts", "generate.mjs")]);
    const first = Object.keys(a).map((f) => readFileSync(join(tmp, f), "utf8"));
    execFileSync(process.execPath, [join(tmp, "scripts", "generate.mjs")]);
    const second = Object.keys(a).map((f) => readFileSync(join(tmp, f), "utf8"));
    assert.deepEqual(first, second);
  } finally { rmSync(tmp, { recursive: true, force: true }); }
});

test("dist/ is byte-for-byte in sync with tokens", () => {
  for (const [rel, content] of Object.entries(buildOutputs())) {
    assert.ok(existsSync(join(ROOT, rel)), rel + " missing");
    assert.equal(readFileSync(join(ROOT, rel), "utf8"), content, rel + " stale");
  }
  execFileSync(process.execPath, [join(ROOT, "scripts", "generate.mjs"), "--check"]);
});

test("--check fails on a hand-edited generated file", () => {
  const tmp = mkdtempSync(join(tmpdir(), "jg-tokens-"));
  try {
    cpSync(ROOT, tmp, { recursive: true });
    writeFileSync(join(tmp, "dist", "jaeger-tokens.css"), dist("jaeger-tokens.css") + "/* edit */\n");
    assert.throws(() => execFileSync(process.execPath, [join(tmp, "scripts", "generate.mjs"), "--check"], { stdio: "pipe" }));
    assert.throws(() => execFileSync(process.execPath, [join(tmp, "scripts", "verify.mjs")], { stdio: "pipe" }));
  } finally { rmSync(tmp, { recursive: true, force: true }); }
});

test("CSS has every --jg-* variable, dark modes, reduced motion and safe areas", () => {
  const css = dist("jaeger-tokens.css");
  for (const theme of THEMES) for (const k of Object.keys(tokens.color[theme])) assert.ok(css.includes("--jg-" + k + ":"), "missing --jg-" + k);
  for (const k of ["--jg-font-sans", "--jg-font-mono", "--jg-font-size-body-web: 14px", "--jg-font-size-body-app: 13px", "--jg-font-size-composer-mobile-min: 16px",
    "--jg-space-7: 48px", "--jg-radius-pill: 9999px", "--jg-touch-target-min: 44px", "--jg-motion-reduced-motion: 1ms",
    "--jg-bp-compact-max: 599", "--jg-bp-medium-min: 600", "--jg-bp-regular-min: 840", "--jg-bp-expanded-min: 1200", "--jg-bp-wide-min: 1600",
    "--jg-bp-short-height-max: 499", "--jg-layout-header-height: 52px", "--jg-layout-bottom-bar-height: 56px", "--jg-layout-inspector-width: 340px",
    "--jg-safe-top: env(safe-area-inset-top", "prefers-color-scheme: dark", '[data-theme="dark"]', "prefers-reduced-motion: reduce"]) {
    assert.ok(css.includes(k), "missing " + k);
  }
  assert.ok(css.includes("--jg-accent: #1f6fe5;"));
});

test("VS Code mapping uses --vscode-* with --jg-* and Jaeger fallbacks", () => {
  const css = dist("jaeger-vscode.css");
  for (const vs of Object.keys(tokens.vscode.map)) assert.ok(css.includes("--vscode-" + vs + ": var(--jg-"), "missing --vscode-" + vs);
  assert.ok(css.includes("--vscode-editor-background: var(--jg-surface-canvas, #fcfcfc);"));
  assert.ok(css.includes("--vscode-editor-background: var(--jg-surface-canvas, #121212);"));
  assert.ok(css.includes('[data-theme="dark"]'));
});

test("Swift output is complete and balanced", () => {
  const s = dist("JaegerTheme.swift");
  assert.ok(s.includes("public enum JaegerTheme {"));
  assert.ok(s.includes("public enum Light {") && s.includes("public enum Dark {"));
  for (const n of ["surfaceCanvas", "glassChromeBg86", "chatUserBubbleBg", "borderFocus"]) assert.ok(s.includes("public static let " + n + " = JaegerColor("), n);
  for (const n of ["space7", "compactMax", "wideMin", "headerHeight", "inspectorWidth", "touchTargetMin", "cssInsetTop"]) assert.ok(s.includes("public static let " + n), n);
  assert.equal((s.match(/{/g) || []).length, (s.match(/}/g) || []).length);
  assert.ok(s.includes('hex: "#0b62d6"') && s.includes('hex: "#5ea2ff"'));
});

test("no third-party fonts in generated CSS", () => {
  for (const f of ["jaeger-tokens.css", "jaeger-vscode.css"]) {
    const css = dist(f);
    assert.ok(!/@font-face|fonts\.googleapis|fonts\.gstatic|url\(/i.test(css), f);
  }
  assert.ok(dist("jaeger-tokens.css").includes("-apple-system"));
});

test("typed ESM export matches the token source", async () => {
  const m = await import("../dist/index.mjs");
  assert.equal(m.color.light.accent, "#0b62d6");
  assert.equal(m.tokens.layout["medium-min"], 600);
  assert.ok(existsSync(join(ROOT, "dist", "index.d.ts")));
});

test("LICENSE (Apache-2.0) and NOTICE with credits are present", () => {
  const lic = readFileSync(join(ROOT, "LICENSE"), "utf8");
  assert.ok(lic.includes("Apache License") && lic.includes("Version 2.0, January 2004"));
  const notice = readFileSync(join(ROOT, "NOTICE"), "utf8");
  assert.ok(notice.includes("Jonathan Jenkins") && notice.includes("Jenkins Robotics") && notice.includes("AetherStudio"));
  const pkg = JSON.parse(readFileSync(join(ROOT, "package.json"), "utf8"));
  assert.equal(pkg.name, "@jaeger/design-tokens");
  assert.equal(pkg.dependencies, undefined);
  assert.equal(pkg.devDependencies, undefined);
});
