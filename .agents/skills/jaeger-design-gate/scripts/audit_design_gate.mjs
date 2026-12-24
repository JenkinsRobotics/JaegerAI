#!/usr/bin/env node
/**
 * Deterministic Design Contract & Gateway Boundary Auditor for frontend/nexus/src.
 * Checks:
 *  1. @layer architecture & !important count in src/styles/ vs legacy CSS
 *  2. Raw hex color literals inside governed styles (shell.css, workbench.css, components-compat.css)
 *  3. Forbidden backdrop-filter on scrolling transcript containers
 *  4. Gateway network boundary exemptions via frontend/nexus/scripts/check-boundary.mjs
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

function resolveFrontendDir(raw) {
  if (raw) return path.resolve(raw);
  const local = path.resolve('frontend/nexus');
  if (fs.existsSync(local)) return local;
  const home = path.join(os.homedir(), 'GitHub', 'JaegerAI', 'frontend', 'nexus');
  return fs.existsSync(home) ? home : local;
}

function walk(dir, exts, out = []) {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    if (e.name.startsWith('.') || e.name === 'node_modules' || e.name === 'dist') continue;
    const full = path.join(dir, e.name);
    if (e.isDirectory()) walk(full, exts, out);
    else if (exts.some((ext) => e.name.endsWith(ext))) out.push(full);
  }
  return out;
}

function parseArgs(argv) {
  const args = { frontendDir: null, out: null, selfTest: false, failOnRegression: false };
  for (let i = 2; i < argv.length; i++) {
    if (argv[i] === '--frontend-dir' && argv[i + 1]) args.frontendDir = argv[++i];
    else if (argv[i] === '--out' && argv[i + 1]) args.out = path.resolve(argv[++i]);
    else if (argv[i] === '--self-test') args.selfTest = true;
    else if (argv[i] === '--fail-on-regression') args.failOnRegression = true;
  }
  return args;
}

const args = parseArgs(process.argv);
const feDir = resolveFrontendDir(args.frontendDir);
const srcDir = path.join(feDir, 'src');
const stylesDir = path.join(srcDir, 'styles');

const cssFiles = walk(srcDir, ['.css']);
const governedRawHex = [];
const governedImportant = [];
const transcriptBlurHits = [];
let totalLegacyImportant = 0;

for (const file of cssFiles) {
  const rel = path.relative(srcDir, file);
  const content = fs.readFileSync(file, 'utf8');
  const lines = content.split('\n');
  const isGoverned = rel.startsWith('styles/') && rel !== 'styles/tokens.css' && rel !== 'styles/light-theme.css';

  lines.forEach((line, idx) => {
    const trimmed = line.trim();
    if (trimmed.startsWith('/*') || trimmed.startsWith('*')) return;
    if (line.includes('!important')) {
      if (isGoverned) governedImportant.push({ file: rel, line: idx + 1, text: trimmed.slice(0, 100) });
      else totalLegacyImportant++;
    }
    if (isGoverned) {
      const hex = line.match(/#[0-9a-fA-F]{3,8}\b/g);
      if (hex) governedRawHex.push({ file: rel, line: idx + 1, hex, text: trimmed.slice(0, 100) });
    }
  });

  if (/transcript|message-list|chat-scroll/i.test(content) && /backdrop-filter\s*:\s*blur/i.test(content)) {
    const ruleRe = /([^{}]*(?:transcript|message-list|chat-scroll)[^{}]*)\{([^}]*backdrop-filter[^}]*)\}/gi;
    let m;
    while ((m = ruleRe.exec(content)) !== null) {
      transcriptBlurHits.push({ file: rel, selector: m[1].trim().slice(0, 100) });
    }
  }
}

// Check gateway boundary script
let boundaryPass = false;
let boundaryExemptions = [];
const boundaryScript = path.join(feDir, 'scripts', 'check-boundary.mjs');
if (fs.existsSync(boundaryScript)) {
  const bSrc = fs.readFileSync(boundaryScript, 'utf8');
  const legacyBlock = bSrc.match(/const\s+LEGACY\s*=\s*new Set\(\[([\s\S]*?)\]\)/);
  if (legacyBlock) {
    boundaryExemptions = [...legacyBlock[1].matchAll(/['"]([^'"]+)['"]/g)].map((m) => m[1]);
  }
  try {
    execFileSync(process.execPath, [boundaryScript], { cwd: feDir, stdio: 'pipe' });
    boundaryPass = true;
  } catch {
    boundaryPass = false;
  }
}

const report = {
  schemaVersion: 1,
  frontendDir: feDir,
  summary: {
    cssFilesScanned: cssFiles.length,
    governedImportantCount: governedImportant.length,
    governedRawHexCount: governedRawHex.length,
    transcriptBlurViolations: transcriptBlurHits.length,
    legacyImportantCount: totalLegacyImportant,
    gatewayBoundaryPass: boundaryPass,
    gatewayLegacyExemptions: boundaryExemptions.length,
  },
  governedImportant,
  governedRawHex,
  transcriptBlurHits,
  boundaryExemptions,
};

if (args.out) {
  fs.mkdirSync(args.out, { recursive: true });
  fs.writeFileSync(path.join(args.out, 'design-gate-report.json'), JSON.stringify(report, null, 2));
  const md = [
    '# Jaeger Design Contract & Boundary Gate Report',
    '',
    '| Gate | Result |',
    '| :--- | ---: |',
    `| CSS Files Scanned | ${report.summary.cssFilesScanned} |`,
    `| Governed \`src/styles/\` \`!important\` | ${report.summary.governedImportantCount} |`,
    `| Governed \`src/styles/\` Raw Hex Literals | ${report.summary.governedRawHexCount} |`,
    `| Forbidden Transcript \`backdrop-filter\` | ${report.summary.transcriptBlurViolations} |`,
    `| Gateway Boundary Check | ${boundaryPass ? 'PASS' : 'FAIL'} |`,
    `| Remaining Gateway Legacy Exemptions | ${report.summary.gatewayLegacyExemptions} |`,
    '',
    '## Remaining Gateway Legacy Exemptions',
    ...boundaryExemptions.map((e) => `- \`${e}\``),
    '',
  ].join('\n');
  fs.writeFileSync(path.join(args.out, 'design-gate-report.md'), md);
}

console.log(JSON.stringify(report.summary, null, 2));

if (args.selfTest) {
  assert(report.summary.cssFilesScanned >= 10, 'Expected >= 10 CSS files in frontend/nexus/src');
  assert.equal(report.summary.gatewayBoundaryPass, true, 'Expected check-boundary.mjs to pass');
  assert.equal(report.summary.transcriptBlurViolations, 0, 'Expected 0 transcript blur violations');
  console.log('SELF-TEST PASSED ✓');
}

if (args.failOnRegression) {
  if (!boundaryPass || transcriptBlurHits.length > 0 || governedRawHex.length > 0) {
    process.exit(1);
  }
}
