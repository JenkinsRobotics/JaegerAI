#!/usr/bin/env node
// Nexus token-migration codemod + lint gate for @jaeger/design-tokens.
// Default mode is --dry-run: it only reads files and prints an audit. Files are rewritten ONLY with --apply.
// Zero dependencies; Node >= 18.
import { readFileSync, writeFileSync, readdirSync, statSync, existsSync } from "node:fs";
import { join, relative, resolve, extname, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { AETHER_MAP, AETHER_MANUAL, COLOR_MAP, COLOR_MANUAL, THIRD_PARTY_FONTS, TOKEN_DEFINITION_FILES } from "./token-map.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));
const PKG = resolve(HERE, "..");
const DEFAULT_TARGET = resolve(PKG, "../../frontend/nexus/src");
const SCAN_EXT = new Set([".css", ".scss", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".html", ".svg"]);
const CANVAS_RE = /getContext\(|fillStyle|strokeStyle|\bTHREE\b|WebGLRenderingContext/;
const SCRIPT_EXT = new Set([".ts", ".tsx", ".js", ".jsx", ".mjs"]);

export function loadJgTokens(cssPath = join(PKG, "dist", "jaeger-tokens.css")) {
  const css = readFileSync(cssPath, "utf8");
  const set = new Set();
  for (const m of css.matchAll(/(--jg-[a-z0-9-]+)\s*:/g)) set.add(m[1]);
  return set;
}

export function validateMap(jg = loadJgTokens()) {
  const bad = [];
  for (const [k, v] of Object.entries(AETHER_MAP)) if (!jg.has(v)) bad.push(k + " -> " + v);
  for (const [k, v] of Object.entries(COLOR_MAP)) if (!jg.has(v)) bad.push(k + " -> " + v);
  for (const tbl of [AETHER_MANUAL, COLOR_MANUAL]) for (const [k, arr] of Object.entries(tbl)) for (const v of arr) if (!jg.has(v)) bad.push(k + " ~> " + v);
  for (const k of Object.keys(AETHER_MANUAL)) if (k in AETHER_MAP) bad.push(k + " is both mapped and manual");
  return bad;
}

// ---------- colour normalisation ----------
export function normalizeColor(lit) {
  let s = lit.trim().toLowerCase();
  let m = s.match(/^#([0-9a-f]{3,8})$/);
  if (m) {
    let h = m[1];
    if (h.length === 3 || h.length === 4) h = [...h].map((c) => c + c).join("");
    if (h.length === 5 || h.length === 7) return null;
    if (h.length === 8 && h.endsWith("ff")) h = h.slice(0, 6);
    return "#" + h;
  }
  m = s.match(/^rgba?\(\s*([0-9.]+%?)\s*[, ]\s*([0-9.]+%?)\s*[, ]\s*([0-9.]+%?)\s*(?:[,/]\s*([0-9.]+%?)\s*)?\)$/);
  if (!m) return null;
  const ch = (x) => Math.max(0, Math.min(255, Math.round(x.endsWith("%") ? parseFloat(x) * 2.55 : parseFloat(x))));
  const hex = (n) => n.toString(16).padStart(2, "0");
  let a = 255;
  if (m[4] !== undefined) a = Math.round((m[4].endsWith("%") ? parseFloat(m[4]) / 100 : parseFloat(m[4])) * 255);
  const base = "#" + hex(ch(m[1])) + hex(ch(m[2])) + hex(ch(m[3]));
  return a >= 255 ? base : base + hex(a);
}

function hexToRgb(h) { return [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16)); }

// Nearest opaque --jg colour tokens (dark + light values) for suggestions.
let paletteCache = null;
function jgPalette() {
  if (paletteCache) return paletteCache;
  const css = readFileSync(join(PKG, "dist", "jaeger-tokens.css"), "utf8");
  const out = new Map();
  for (const m of css.matchAll(/(--jg-[a-z0-9-]+)\s*:\s*(#[0-9a-fA-F]{3,8})\s*;/g)) {
    const n = normalizeColor(m[2]);
    if (n && n.length === 7) { if (!out.has(m[1])) out.set(m[1], new Set()); out.get(m[1]).add(n); }
  }
  paletteCache = out;
  return out;
}
export function suggestTokens(norm, n = 2) {
  if (!norm) return [];
  const base = norm.slice(0, 7);
  const [r, g, b] = hexToRgb(base);
  const scored = [];
  for (const [name, vals] of jgPalette()) {
    let best = Infinity;
    for (const v of vals) { const [r2, g2, b2] = hexToRgb(v); best = Math.min(best, (r - r2) ** 2 + (g - g2) ** 2 + (b - b2) ** 2); }
    scored.push([best, name]);
  }
  scored.sort((a, b) => a[0] - b[0] || a[1].localeCompare(b[1]));
  return scored.slice(0, n).map((s) => s[1]);
}

// ---------- scanning ----------
function walk(dir, out = []) {
  for (const name of readdirSync(dir).sort()) {
    if (name === "node_modules" || name === "dist" || name.startsWith(".")) continue;
    const p = join(dir, name);
    const st = statSync(p);
    if (st.isDirectory()) walk(p, out);
    else if (SCAN_EXT.has(extname(name))) out.push(p);
  }
  return out;
}

function lineIndex(text) {
  const starts = [0];
  for (let i = 0; i < text.length; i++) if (text.charCodeAt(i) === 10) starts.push(i + 1);
  return (pos) => { let lo = 0, hi = starts.length - 1; while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (starts[mid] <= pos) lo = mid; else hi = mid - 1; } return lo + 1; };
}

// Mark comment ranges so findings inside comments are reported but never counted as lint violations or rewritten.
function commentMask(text, ext) {
  const mask = new Uint8Array(text.length);
  const mark = (a, b) => { for (let i = a; i < b && i < text.length; i++) mask[i] = 1; };
  const block = /\/\*[\s\S]*?\*\//g;
  let m;
  while ((m = block.exec(text))) mark(m.index, m.index + m[0].length);
  if (ext === ".html" || ext === ".svg") { const h = /<!--[\s\S]*?-->/g; while ((m = h.exec(text))) mark(m.index, m.index + m[0].length); }
  if (SCRIPT_EXT.has(ext)) {
    const lines = text.split("\n");
    let off = 0;
    for (const ln of lines) {
      const i = ln.search(/(^|[^:\\])\/\//);
      if (i >= 0) { const j = ln.indexOf("//", i); if (!mask[off + j]) mark(off + j, off + ln.length); }
      off += ln.length + 1;
    }
  }
  return mask;
}

const isDefFile = (rel) => TOKEN_DEFINITION_FILES.some((re) => re.test(rel));

export function scanFile(abs, root) {
  const rel = relative(root, abs).split("\\").join("/");
  const ext = extname(abs);
  const text = readFileSync(abs, "utf8");
  const lineOf = lineIndex(text);
  const mask = commentMask(text, ext);
  const defFile = isDefFile(rel);
  const findings = [];
  const edits = []; // {start, end, replacement}

  // --aether-* references and definitions
  for (const m of text.matchAll(/--aether-[A-Za-z0-9_-]*/g)) {
    const name = m[0];
    const after = text.slice(m.index + name.length).match(/^\s*:/);
    const isDefinition = !!after && !/var\(\s*$/.test(text.slice(Math.max(0, m.index - 5), m.index));
    const inComment = !!mask[m.index];
    const mapped = AETHER_MAP[name];
    let status = mapped ? "mapped" : "manual";
    if (name === "--aether-color-" || name.endsWith("-")) status = "manual";
    findings.push({ kind: "aether", file: rel, line: lineOf(m.index), name, status, replacement: mapped || null,
      candidates: mapped ? [] : (AETHER_MANUAL[name] || []), definition: isDefinition, comment: inComment });
    if (mapped && !isDefinition && !inComment) edits.push({ start: m.index, end: m.index + name.length, replacement: mapped });
  }

  // colour literals
  const colorRe = /#[0-9a-fA-F]{3,8}\b|\b(?:rgba?|RGBA?)\([^()]*\)/g;
  for (const m of text.matchAll(colorRe)) {
    const lit = m[0];
    if (lit.startsWith("#")) {
      // skip non-colour hex-looking tokens: URL fragments, id selectors, anchors
      const prev = text[m.index - 1] || "";
      if (/[\w\-\/]/.test(prev) && prev !== "") { if (prev !== "" && !/[\s:,('"=]/.test(prev)) continue; }
      const rest = text.slice(m.index + lit.length);
      if (/^[\w-]/.test(rest)) continue; // e.g. #face, #abcdefg-x
      if (ext === ".css" && /^\s*[,{>+~]/.test(rest) && /^[\s\n]*[.#\w\[:]/.test(text.slice(text.lastIndexOf("\n", m.index) + 1, m.index)) === false) continue;
      if (![4, 5, 7, 9].includes(lit.length)) continue;
    } else if (/var\(|[a-z]{2,}/i.test(lit.replace(/^rgba?/i, "").replace(/deg|e/gi, ""))) {
      // rgba(var(--x), ..) or named/identifier args: not a literal
      if (!/^rgba?\(\s*[0-9]/i.test(lit)) continue;
    }
    const norm = normalizeColor(lit);
    if (!norm) continue;
    const inComment = !!mask[m.index];
    const mappedTok = COLOR_MAP[norm] || COLOR_MAP[lit.toLowerCase()];
    const manual = COLOR_MANUAL[norm] || COLOR_MANUAL[lit.toLowerCase()];
    const script = SCRIPT_EXT.has(ext) && CANVAS_RE.test(text);
    let status, replacement = null, candidates = [], note = "";
    if (defFile) { status = "definition"; }
    else if (mappedTok && !script) { status = "mapped"; replacement = "var(" + mappedTok + ")"; }
    else if (mappedTok && script) { status = "manual"; candidates = [mappedTok]; note = "script/canvas colour: CSS var() is not resolved in canvas/WebGL; resolve the token at runtime"; }
    else { status = "manual"; candidates = manual || suggestTokens(norm); if (norm.length === 9) note = "translucent literal"; }
    findings.push({ kind: "color", file: rel, line: lineOf(m.index), literal: lit, normalized: norm, status, replacement, candidates, note, comment: inComment });
    if (status === "mapped" && !inComment) edits.push({ start: m.index, end: m.index + lit.length, replacement });
  }

  // fonts
  const lines = text.split("\n");
  lines.forEach((ln, i) => {
    const inComment = !!mask[lineOf ? 0 : 0] && false;
    if (/@font-face/i.test(ln)) findings.push({ kind: "font", file: rel, line: i + 1, rule: "@font-face", text: ln.trim().slice(0, 160), comment: /^\s*(\/\*|\*|\/\/)/.test(ln) });
    if (/(fonts\.googleapis\.com|fonts\.gstatic\.com|use\.typekit\.net|fonts\.bunny\.net)/i.test(ln)) findings.push({ kind: "font", file: rel, line: i + 1, rule: "external-font-url", text: ln.trim().slice(0, 160), comment: /^\s*(\/\*|\*|\/\/)/.test(ln) });
    else if (/url\([^)]*\.(?:woff2?|ttf|otf|eot)\b/i.test(ln) && !/@font-face/i.test(ln)) findings.push({ kind: "font", file: rel, line: i + 1, rule: "font-file-url", text: ln.trim().slice(0, 160), comment: /^\s*(\/\*|\*|\/\/)/.test(ln) });
    const ff = ln.match(/font-family\s*:|--[a-z0-9-]*font[a-z0-9-]*\s*:/i);
    if (ff) for (const fam of THIRD_PARTY_FONTS) if (new RegExp('["\\\']?' + fam.replace(/ /g, "\\s+") + '["\\\']?\\s*(,|;|$|\\s)', "i").test(ln.slice(ff.index)))
      findings.push({ kind: "font", file: rel, line: i + 1, rule: "third-party-family", family: fam, text: ln.trim().slice(0, 160), comment: /^\s*(\/\*|\*|\/\/)/.test(ln) });
  });

  return { rel, abs, text, findings, edits, defFile };
}

export function audit(target) {
  const root = resolve(target);
  if (!existsSync(root)) throw new Error("target not found: " + root);
  const files = statSync(root).isDirectory() ? walk(root) : [root];
  return files.map((f) => scanFile(f, statSync(root).isDirectory() ? root : dirname(root)));
}

function applyEdits(text, edits) {
  const sorted = [...edits].sort((a, b) => b.start - a.start);
  let out = text;
  for (const e of sorted) out = out.slice(0, e.start) + e.replacement + out.slice(e.end);
  return out;
}

export function summarize(results) {
  const all = results.flatMap((r) => r.findings);
  const live = all.filter((f) => !f.comment);
  const aether = live.filter((f) => f.kind === "aether");
  const colors = live.filter((f) => f.kind === "color");
  const fonts = live.filter((f) => f.kind === "font");
  const count = (arr, key) => { const o = {}; for (const x of arr) o[x[key]] = (o[x[key]] || 0) + 1; return Object.fromEntries(Object.entries(o).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))); };
  const perFile = {};
  for (const f of live) {
    if (f.kind === "color" && f.status === "definition") continue;
    perFile[f.file] = (perFile[f.file] || 0) + 1;
  }
  const aetherUnmappedNames = count(aether.filter((f) => f.status === "manual" && !f.definition), "name");
  const aetherDefs = aether.filter((f) => f.definition);
  return {
    filesScanned: results.length,
    filesWithFindings: Object.keys(perFile).length,
    aether: {
      total: aether.length,
      references: aether.length - aetherDefs.length,
      definitions: aetherDefs.length,
      mappedReferences: aether.filter((f) => f.status === "mapped" && !f.definition).length,
      manualReferences: aether.filter((f) => f.status === "manual" && !f.definition).length,
      distinctNames: new Set(aether.map((f) => f.name)).size,
      mappedByName: count(aether.filter((f) => f.status === "mapped" && !f.definition), "name"),
      manualByName: aetherUnmappedNames,
      definitionsByFile: count(aetherDefs, "file"),
    },
    colors: {
      total: colors.length,
      inTokenDefinitionFiles: colors.filter((f) => f.status === "definition").length,
      usages: colors.filter((f) => f.status !== "definition").length,
      mapped: colors.filter((f) => f.status === "mapped").length,
      manualReview: colors.filter((f) => f.status === "manual").length,
      mappedByLiteral: count(colors.filter((f) => f.status === "mapped"), "normalized"),
      topManualLiterals: Object.fromEntries(Object.entries(count(colors.filter((f) => f.status === "manual"), "normalized")).slice(0, 15)),
    },
    fonts: {
      total: fonts.length,
      byRule: count(fonts, "rule"),
      locations: fonts.map((f) => f.file + ":" + f.line + " " + f.rule + (f.family ? " (" + f.family + ")" : "")),
    },
    commentsIgnored: all.length - live.length,
    topOffenderFiles: Object.fromEntries(Object.entries(perFile).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, 10)),
  };
}

export function lintViolations(results, allow = []) {
  const v = [];
  const allowed = (f) => allow.some((p) => (p.file ? f.file === p.file || f.file.endsWith("/" + p.file) : true) && (p.match ? (f.name || f.literal || f.normalized || f.rule || "") === p.match || f.normalized === p.match : true) && (p.file || p.match));
  for (const r of results) for (const f of r.findings) {
    if (f.comment) continue;
    if (f.kind === "color" && f.status === "definition") continue;
    if (allowed(f)) continue;
    v.push(f);
  }
  return v;
}

function readAllowlist(p) {
  if (!p) return [];
  const txt = readFileSync(p, "utf8");
  if (p.endsWith(".json")) return JSON.parse(txt);
  return txt.split("\n").map((l) => l.trim()).filter((l) => l && !/^#(\s|$|[^0-9a-fA-F])/.test(l)).map((l) => (l.includes("|") ? { file: l.split("|")[0].trim(), match: l.split("|")[1].trim() } : l.includes("/") || /\.\w+$/.test(l) ? { file: l } : { match: l.toLowerCase() }));
}

function fmtCounts(o, indent = "    ") { return Object.entries(o).map(([k, v]) => indent + String(v).padStart(5) + "  " + k).join("\n"); }

export function formatSummary(s, target, mode) {
  const L = [];
  L.push("Jaeger token-migration audit (" + mode + ")  target: " + target);
  L.push("Files scanned: " + s.filesScanned + "   files with findings: " + s.filesWithFindings + "   (comment-only mentions ignored: " + s.commentsIgnored + ")");
  L.push("");
  L.push("Legacy --aether-* : " + s.aether.total + " total = " + s.aether.references + " references + " + s.aether.definitions + " definitions; " + s.aether.distinctNames + " distinct names");
  L.push("  references mapped to --jg-*  : " + s.aether.mappedReferences);
  L.push("  references for manual review : " + s.aether.manualReferences);
  if (Object.keys(s.aether.manualByName).length) { L.push("  manual-review names:"); L.push(fmtCounts(s.aether.manualByName)); }
  if (s.aether.definitions) { L.push("  legacy definitions (migrate/remove the token source last):"); L.push(fmtCounts(s.aether.definitionsByFile)); }
  L.push("");
  L.push("Raw colour literals: " + s.colors.total + " total; " + s.colors.inTokenDefinitionFiles + " in token definition files; " + s.colors.usages + " usages");
  L.push("  usages mapped to var(--jg-*)  : " + s.colors.mapped);
  L.push("  usages for manual review      : " + s.colors.manualReview);
  if (Object.keys(s.colors.mappedByLiteral).length) { L.push("  mapped literals:"); L.push(fmtCounts(s.colors.mappedByLiteral)); }
  if (Object.keys(s.colors.topManualLiterals).length) { L.push("  top manual-review literals:"); L.push(fmtCounts(s.colors.topManualLiterals)); }
  L.push("");
  L.push("Font violations (Rev 3: system fonts only): " + s.fonts.total + (s.fonts.total ? "  " + JSON.stringify(s.fonts.byRule) : ""));
  for (const x of s.fonts.locations) L.push("    " + x);
  L.push("");
  L.push("Top offender files:");
  L.push(fmtCounts(s.topOffenderFiles));
  return L.join("\n");
}

function parseArgs(argv) {
  const a = { target: DEFAULT_TARGET, apply: false, json: false, lint: false, allowlist: null, maxLegacy: null, help: false };
  for (let i = 0; i < argv.length; i++) {
    const x = argv[i];
    if (x === "--target") a.target = argv[++i];
    else if (x.startsWith("--target=")) a.target = x.slice(9);
    else if (x === "--dry-run") a.apply = false;
    else if (x === "--apply") a.apply = true;
    else if (x === "--json") a.json = true;
    else if (x === "--lint") a.lint = true;
    else if (x === "--allowlist") a.allowlist = argv[++i];
    else if (x.startsWith("--allowlist=")) a.allowlist = x.slice(12);
    else if (x === "--max-legacy") a.maxLegacy = Number(argv[++i]);
    else if (x.startsWith("--max-legacy=")) a.maxLegacy = Number(x.slice(13));
    else if (x === "--help" || x === "-h") a.help = true;
    else throw new Error("unknown argument: " + x);
  }
  if (a.apply && a.lint) throw new Error("--apply and --lint cannot be combined");
  if (argv.includes("--apply") && argv.includes("--dry-run")) throw new Error("--apply and --dry-run cannot be combined");
  return a;
}

const HELP = 'Usage: node scripts/codemod-tokens.mjs [--target <dir>] [--dry-run | --apply] [--json] [--lint [--allowlist <file>] [--max-legacy <n>]]\n' +
  "  default / --dry-run  read-only audit (never writes)\n  --apply  rewrite mapped --aether-* references and unambiguous colour literals in place\n" +
  "  --json   machine-readable report\n  --lint   exit 1 when legacy refs, raw colours outside token definition files, or font violations remain (above --max-legacy)";

export function run(argv) {
  const a = parseArgs(argv);
  if (a.help) { console.log(HELP); return 0; }
  const bad = validateMap();
  if (bad.length) { console.error("Mapping table invalid:\n  " + bad.join("\n  ")); return 2; }
  const results = audit(a.target);
  const before = summarize(results);
  let changed = [];
  if (a.apply) {
    for (const r of results) if (r.edits.length) { writeFileSync(r.abs, applyEdits(r.text, r.edits)); changed.push({ file: r.rel, edits: r.edits.length }); }
  }
  const mode = a.lint ? "lint" : a.apply ? "apply" : "dry-run";
  if (a.lint) {
    const allow = readAllowlist(a.allowlist);
    const v = lintViolations(results, allow);
    const limit = a.maxLegacy == null ? 0 : a.maxLegacy;
    const ok = v.length <= limit;
    if (a.json) console.log(JSON.stringify({ mode, target: resolve(a.target), violations: v.length, maxLegacy: limit, pass: ok, summary: before, items: v }, null, 2));
    else {
      console.log(formatSummary(before, resolve(a.target), mode));
      console.log("\nLint: " + v.length + " violation(s), allowed (--max-legacy) " + limit + (allow.length ? ", allowlist entries " + allow.length : "") + " -> " + (ok ? "PASS" : "FAIL"));
    }
    return ok ? 0 : 1;
  }
  const after = a.apply ? summarize(audit(a.target)) : null;
  if (a.json) console.log(JSON.stringify({ mode, target: resolve(a.target), summary: before, changedFiles: changed, after, files: results.map((r) => ({ file: r.rel, findings: r.findings })) }, null, 2));
  else {
    console.log(formatSummary(before, resolve(a.target), mode));
    if (a.apply) { console.log("\nApplied: " + changed.reduce((n, c) => n + c.edits, 0) + " edit(s) in " + changed.length + " file(s)"); for (const c of changed) console.log("    " + String(c.edits).padStart(5) + "  " + c.file); }
    else console.log("\nDry run: no files were modified. Re-run with --apply to rewrite mapped items.");
  }
  return 0;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try { process.exitCode = run(process.argv.slice(2)); } catch (e) { console.error("error: " + e.message); process.exitCode = 2; }
}
