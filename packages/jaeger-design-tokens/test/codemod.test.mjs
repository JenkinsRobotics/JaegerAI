import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync, writeFileSync, mkdtempSync, mkdirSync, rmSync, statSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { execFileSync, spawnSync } from "node:child_process";
import { ROOT } from "../scripts/lib.mjs";
import { AETHER_MAP, AETHER_MANUAL, COLOR_MAP, COLOR_MANUAL } from "../scripts/token-map.mjs";
import { loadJgTokens, validateMap, normalizeColor } from "../scripts/codemod-tokens.mjs";

const CLI = join(ROOT, "scripts", "codemod-tokens.mjs");
const run = (args) => spawnSync(process.execPath, [CLI, ...args], { encoding: "utf8" });

function fixture() {
  const dir = mkdtempSync(join(tmpdir(), "jg-codemod-"));
  mkdirSync(join(dir, "layout"));
  writeFileSync(join(dir, "aether-tokens.css"), ":root {\n  --aether-color-accent: #3b82f6;\n  --aether-color-bg-panel: #1b2532;\n}\n");
  writeFileSync(join(dir, "app.css"), [
    "/* legacy: --aether-color-text in a comment */",
    ".a { color: var(--aether-color-text); background: var(--aether-color-bg-panel, #0d0d23); }",
    ".b { border-color: var(--aether-color-border-subtle); color: var(--aether-color-scrim); }",
    ".c { outline-color: #3b82f6; border: 1px solid #fff; background: rgba(242, 242, 242, 0.1); }",
    ".d { color: var(--aether-color-accent, #3b82f6); font-family: var(--aether-font-family); }",
    "#face { color: var(--aether-color-ok); }",
    "",
  ].join("\n"));
  writeFileSync(join(dir, "layout", "skin.css"), '@font-face { font-family: "Oswald"; src: url("/fonts/Oswald.ttf"); }\nh1 { font-family: "Oswald", sans-serif; }\n');
  writeFileSync(join(dir, "view.tsx"), "export const c = '#ef4444';\nexport const anchor = '#pill';\n");
  writeFileSync(join(dir, "clean.css"), ".ok { color: var(--jg-text-primary); background: var(--jg-surface-canvas); font-family: var(--jg-font-sans); }\n");
  return dir;
}
function snapshot(dir) {
  const out = {};
  const walk = (d) => { for (const n of readdirSync(d)) { const p = join(d, n); if (statSync(p).isDirectory()) walk(p); else out[p] = readFileSync(p, "utf8") + "|" + statSync(p).mtimeMs; } };
  walk(dir);
  return out;
}

test("mapping table: every target --jg-* token exists in dist/jaeger-tokens.css", () => {
  const jg = loadJgTokens();
  assert.ok(jg.size > 50, "dist tokens loaded");
  assert.deepEqual(validateMap(jg), []);
  for (const v of [...Object.values(AETHER_MAP), ...Object.values(COLOR_MAP)]) assert.ok(jg.has(v), v);
  for (const arr of [...Object.values(AETHER_MANUAL), ...Object.values(COLOR_MANUAL)]) for (const v of arr) assert.ok(jg.has(v), v);
  for (const k of Object.keys(AETHER_MANUAL)) assert.ok(!(k in AETHER_MAP), k + " mapped and manual");
});

test("mapping table covers the legacy --aether-* names used by Nexus", () => {
  const nexusNames = ["--aether-color-text", "--aether-color-text-dim", "--aether-color-accent", "--aether-color-border-subtle", "--aether-color-border-control",
    "--aether-color-bg-panel", "--aether-color-bg-rail", "--aether-color-bg-inset", "--aether-color-bg-hover", "--aether-font-family", "--aether-font-mono",
    "--aether-motion-fast", "--aether-radius-pill", "--aether-space-1"];
  for (const n of nexusNames) assert.ok(n in AETHER_MAP, n);
});

test("colour normalisation", () => {
  assert.equal(normalizeColor("#FFF"), "#ffffff");
  assert.equal(normalizeColor("#ffffff14"), "#ffffff14");
  assert.equal(normalizeColor("#3B82F6ff"), "#3b82f6");
  assert.equal(normalizeColor("rgba(242, 242, 242, 0.1)"), "#f2f2f21a");
  assert.equal(normalizeColor("rgb(59,130,246)"), "#3b82f6");
  assert.equal(normalizeColor("rgba(var(--mood-rgb), 0.2)"), null);
});

test("--dry-run never modifies files and reports accurate counts + JSON", () => {
  const dir = fixture();
  try {
    const before = snapshot(dir);
    const r = run(["--target", dir, "--dry-run"]);
    assert.equal(r.status, 0, r.stderr);
    assert.deepEqual(snapshot(dir), before);
    const d = run(["--target", dir]); // default is dry-run
    assert.equal(d.status, 0);
    assert.deepEqual(snapshot(dir), before);
    const j = run(["--target", dir, "--json"]);
    assert.equal(j.status, 0);
    const rep = JSON.parse(j.stdout);
    assert.equal(rep.mode, "dry-run");
    assert.equal(rep.summary.filesScanned, 5);
    // aether refs: text, bg-panel, border-subtle, scrim(manual), accent, font-family, ok = 7 refs; 2 defs; 1 comment ignored
    assert.equal(rep.summary.aether.references, 7);
    assert.equal(rep.summary.aether.mappedReferences, 6);
    assert.equal(rep.summary.aether.manualReferences, 1);
    assert.deepEqual(rep.summary.aether.manualByName, { "--aether-color-scrim": 1 });
    assert.equal(rep.summary.aether.definitions, 2);
    assert.equal(rep.summary.commentsIgnored, 1);
    // colours: defs 2 in aether-tokens.css; usages: #0d0d23, #3b82f6 x2, #ef4444 mapped; #fff, rgba manual
    assert.equal(rep.summary.colors.inTokenDefinitionFiles, 2);
    assert.equal(rep.summary.colors.mapped, 4);
    assert.equal(rep.summary.colors.manualReview, 2);
    assert.equal(rep.summary.fonts.total, 3);
    assert.deepEqual(rep.changedFiles, []);
    assert.match(r.stdout, /Dry run: no files were modified/);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test("--apply rewrites mapped --aether-* and hex literals, keeps manual items, and is idempotent", () => {
  const dir = fixture();
  try {
    const defsBefore = readFileSync(join(dir, "aether-tokens.css"), "utf8");
    const r = run(["--target", dir, "--apply", "--json"]);
    assert.equal(r.status, 0, r.stderr);
    const app = readFileSync(join(dir, "app.css"), "utf8");
    assert.match(app, /color: var\(--jg-text-primary\)/);
    assert.match(app, /background: var\(--jg-surface-elevated, var\(--jg-surface-canvas\)\)/);
    assert.match(app, /border-color: var\(--jg-border-subtle\)/);
    assert.match(app, /outline-color: var\(--jg-accent\)/);
    assert.match(app, /var\(--jg-accent, var\(--jg-accent\)\)/);
    assert.match(app, /font-family: var\(--jg-font-sans\)/);
    assert.match(app, /#face \{ color: var\(--jg-success-text\); \}/);
    assert.match(app, /\/\* legacy: --aether-color-text in a comment \*\//);
    assert.match(app, /color: var\(--aether-color-scrim\)/); // manual review kept
    assert.match(app, /border: 1px solid #fff/); // ambiguous kept
    assert.match(readFileSync(join(dir, "view.tsx"), "utf8"), /var\(--jg-danger-text\)/);
    assert.match(readFileSync(join(dir, "view.tsx"), "utf8"), /'#pill'/);
    // token definition file: values rewritten to var() but legacy definition names kept for manual removal
    const defs = readFileSync(join(dir, "aether-tokens.css"), "utf8");
    // token definition files are left untouched by --apply (their palette is retired by hand)
    assert.equal(defs, defsBefore);
    const snap = snapshot(dir);
    const again = run(["--target", dir, "--apply", "--json"]);
    assert.equal(again.status, 0);
    assert.deepEqual(JSON.parse(again.stdout).changedFiles, []);
    const snap2 = snapshot(dir);
    for (const k of Object.keys(snap)) assert.equal(snap2[k].split("|")[0], snap[k].split("|")[0]);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test("--apply and --dry-run together is rejected", () => {
  const r = run(["--apply", "--dry-run", "--target", tmpdir()]);
  assert.equal(r.status, 2);
});

test("--lint fails on legacy --aether-*, raw hex and @font-face, passes on clean --jg-* CSS", () => {
  const dir = fixture();
  const clean = mkdtempSync(join(tmpdir(), "jg-clean-"));
  try {
    const bad = run(["--target", dir, "--lint", "--json"]);
    assert.equal(bad.status, 1);
    const rep = JSON.parse(bad.stdout);
    assert.equal(rep.pass, false);
    const kinds = new Set(rep.items.map((i) => i.kind + ":" + (i.rule || "")));
    assert.ok([...kinds].some((k) => k.startsWith("aether")));
    assert.ok(kinds.has("color:"));
    assert.ok(kinds.has("font:@font-face"));
    assert.ok(!rep.items.some((i) => i.comment), "comment mentions are not violations");
    assert.ok(!rep.items.some((i) => i.file === "aether-tokens.css" && i.kind === "color"), "definition-file colours excluded");

    writeFileSync(join(clean, "clean.css"), ".ok { color: var(--jg-text-primary); background: var(--jg-surface-canvas); }\n");
    const ok = run(["--target", clean, "--lint"]);
    assert.equal(ok.status, 0, ok.stdout + ok.stderr);
    assert.match(ok.stdout, /PASS/);

    // each violation class alone fails
    for (const [name, body] of [["a.css", ".x{color:var(--aether-color-text)}"], ["b.css", ".x{color:#3b82f6}"], ["c.css", '@font-face{font-family:"X";src:url(x.woff2)}'], ["d.css", "@import url('https://fonts.googleapis.com/css2?family=Inter');"]]) {
      const one = mkdtempSync(join(tmpdir(), "jg-one-"));
      writeFileSync(join(one, name), body + "\n");
      assert.equal(run(["--target", one, "--lint"]).status, 1, name);
      rmSync(one, { recursive: true, force: true });
    }
  } finally { rmSync(dir, { recursive: true, force: true }); rmSync(clean, { recursive: true, force: true }); }
});

test("--lint ratchet (--max-legacy) and --allowlist", () => {
  const dir = fixture();
  try {
    const base = JSON.parse(run(["--target", dir, "--lint", "--json"]).stdout).violations;
    assert.ok(base > 0);
    assert.equal(run(["--target", dir, "--lint", "--max-legacy", String(base)]).status, 0);
    assert.equal(run(["--target", dir, "--lint", "--max-legacy", String(base - 1)]).status, 1);
    const allow = join(dir, "..", "allow-" + Date.now() + ".txt");
    writeFileSync(allow, "# ratchet allowlist\nlayout/skin.css\n--aether-color-scrim\n#ffffff\nrgba(242, 242, 242, 0.1)\napp.css|--aether-color-text\n");
    const j = JSON.parse(run(["--target", dir, "--lint", "--json", "--allowlist", allow]).stdout);
    assert.ok(j.violations < base);
    assert.ok(!j.items.some((i) => i.file === "layout/skin.css"));
    assert.ok(!j.items.some((i) => i.name === "--aether-color-scrim"));
    rmSync(allow, { force: true });
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test("package scripts audit:nexus and lint:tokens exist", () => {
  const pkg = JSON.parse(readFileSync(join(ROOT, "package.json"), "utf8"));
  assert.equal(pkg.scripts["audit:nexus"], "node scripts/codemod-tokens.mjs --dry-run");
  assert.equal(pkg.scripts["lint:tokens"], "node scripts/codemod-tokens.mjs --lint");
  assert.match(pkg.scripts.test, /test\/\*\.test\.mjs/);
  execFileSync(process.execPath, [CLI, "--help"]);
});
