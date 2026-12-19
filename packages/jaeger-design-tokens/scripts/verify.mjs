#!/usr/bin/env node
// Verification for @jaeger/design-tokens: schema, WCAG 2.2 AA contrast, font hygiene, dist sync.
import { readFileSync, existsSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { ROOT, loadTokens, validateSchema, auditContrast } from "./lib.mjs";
import { buildOutputs } from "./generate.mjs";

let failures = 0;
const fail = (m) => { failures++; console.log("FAIL  " + m); };

// 1. Schema
let tokens;
try { tokens = loadTokens(); } catch (e) { fail("tokens/jaeger-tokens.json is not valid JSON: " + e.message); }
if (tokens) {
  const errs = validateSchema(tokens);
  if (errs.length) errs.forEach((e) => fail("schema: " + e));
  else console.log("PASS  schema integrity (tokens/jaeger-tokens.json)");
}

// 2. Contrast
if (tokens && failures === 0) {
  const res = auditContrast(tokens);
  const byTheme = { light: [], dark: [] };
  for (const r of res) {
    byTheme[r.theme].push(r);
    if (!r.pass) fail("contrast " + r.theme + ": " + r.id + " [" + r.fg + " / " + r.bg + "] " + r.ratio.toFixed(2) + " < " + r.min);
  }
  for (const theme of ["light", "dark"]) {
    const rs = byTheme[theme];
    const text = rs.filter((r) => r.kind === "text"), ui = rs.filter((r) => r.kind === "ui");
    const mn = (a) => (a.length ? Math.min(...a.map((r) => r.ratio)).toFixed(2) : "n/a");
    console.log((rs.every((r) => r.pass) ? "PASS" : "FAIL") + "  WCAG AA " + theme + ": " + rs.filter((r) => r.pass).length + "/" + rs.length +
      " pairs pass (text " + text.filter((r) => r.pass).length + "/" + text.length + ", min " + mn(text) + ":1; UI " + ui.filter((r) => r.pass).length + "/" + ui.length + ", min " + mn(ui) + ":1)");
  }
  const glass = res.filter((r) => r.id.startsWith("glass"));
  console.log((glass.every((r) => r.pass) ? "PASS" : "FAIL") + "  Liquid Glass 86% + scrim: " + glass.filter((r) => r.pass).length + "/" + glass.length +
    " pass, min " + Math.min(...glass.map((r) => r.ratio)).toFixed(2) + ":1");
  console.log("      total contrast checks: " + res.filter((r) => r.pass).length + "/" + res.length + " pass");
  if (process.argv.includes("--verbose")) for (const r of res) console.log("      " + (r.pass ? "ok  " : "FAIL") + " " + r.ratio.toFixed(2).padStart(5) + " >= " + r.min + "  " + r.theme.padEnd(5) + " " + r.id + " [" + r.fg + " / " + r.bg + "]");
}

// 3. Font hygiene
const FONT_BAD = [/@font-face/i, /fonts\.googleapis/i, /fonts\.gstatic/i, /use\.typekit/i, /fonts\.bunny/i, /\.(woff2?|ttf|otf|eot)\b/i, /url\(/i];
const distDir = join(ROOT, "dist");
const distFiles = existsSync(distDir) ? readdirSync(distDir) : [];
let fontIssues = 0;
for (const f of distFiles) {
  const txt = readFileSync(join(distDir, f), "utf8");
  for (const re of FONT_BAD) if (re.test(txt)) { fail("third-party font or external url in dist/" + f + ": " + re); fontIssues++; }
}
if (!fontIssues) console.log("PASS  no third-party fonts or external URLs in dist/ (" + distFiles.length + " files)");

// 4. Sync
if (tokens) {
  const outputs = buildOutputs(tokens);
  let synced = 0;
  for (const [rel, content] of Object.entries(outputs)) {
    const p = join(ROOT, rel);
    if (!existsSync(p)) fail("sync: missing " + rel);
    else if (readFileSync(p, "utf8") !== content) fail("sync: " + rel + " differs from regenerated output (run npm run build)");
    else synced++;
  }
  const extra = distFiles.filter((f) => !("dist/" + f in outputs));
  if (extra.length) fail("sync: unexpected files in dist/: " + extra.join(", "));
  console.log((synced === Object.keys(outputs).length && !extra.length ? "PASS" : "FAIL") + "  dist/ byte-for-byte in sync with tokens/jaeger-tokens.json (" + synced + "/" + Object.keys(outputs).length + " files)");
}

console.log(failures ? "\nVERIFY FAILED (" + failures + " problem" + (failures === 1 ? "" : "s") + ")" : "\nVERIFY OK");
process.exit(failures ? 1 : 0);
