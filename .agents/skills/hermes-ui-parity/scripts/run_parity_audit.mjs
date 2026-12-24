#!/usr/bin/env node
/**
 * One-command orchestrator & self-test runner for the Hermes vs Jaeger AI UI Parity Pipeline.
 *
 * Usage:
 *   node run_parity_audit.mjs --out /tmp/parity-audit
 *   node run_parity_audit.mjs --out /tmp/parity-audit --url file:///path/to/preview.html
 *   node run_parity_audit.mjs --self-test --out /tmp/parity-audit-test --url file:///path/to/preview.html
 */
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { extractHermesUi } from './extract_hermes_ui.mjs';
import { extractJaegerUi } from './extract_jaeger_ui.mjs';
import { diffUiParity, renderMarkdownReport } from './diff_ui_parity.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SKILL_DIR = path.resolve(__dirname, '..');
const DEFAULT_DIFFS = path.join(SKILL_DIR, 'references', 'intentional-diffs.json');

function resolveDefaultJaegerDir() {
  const local = path.resolve('frontend/nexus/src');
  if (fs.existsSync(local)) return local;
  if (process.env.JAEGER_REPO_DIR) {
    const envDir = path.join(process.env.JAEGER_REPO_DIR, 'frontend', 'nexus', 'src');
    if (fs.existsSync(envDir)) return envDir;
  }
  const homeFallback = path.join(os.homedir(), 'GitHub', 'JaegerAI', 'frontend', 'nexus', 'src');
  return fs.existsSync(homeFallback) ? homeFallback : local;
}

function parseArgs(argv) {
  const args = {
    out: path.join(os.tmpdir(), 'jaeger-hermes-ui-parity'),
    hermesDir: undefined,
    jaegerDir: resolveDefaultJaegerDir(),
    url: null,
    selfTest: false,
    python: path.join(os.homedir(), '.jaeger', 'venv', 'bin', 'python'),
  };
  for (let i = 2; i < argv.length; i++) {
    if (argv[i] === '--out' && argv[i + 1]) args.out = path.resolve(argv[++i]);
    else if (argv[i] === '--hermes-dir' && argv[i + 1]) args.hermesDir = argv[++i];
    else if (argv[i] === '--jaeger-dir' && argv[i + 1]) args.jaegerDir = path.resolve(argv[++i]);
    else if (argv[i] === '--url' && argv[i + 1]) args.url = argv[++i];
    else if (argv[i] === '--python' && argv[i + 1]) args.python = argv[++i];
    else if (argv[i] === '--self-test') args.selfTest = true;
  }
  return args;
}

const args = parseArgs(process.argv);
fs.mkdirSync(args.out, { recursive: true });

// 1. Static Hermes Extraction (read-only)
const hermes = extractHermesUi(args.hermesDir);
fs.writeFileSync(path.join(args.out, 'hermes-ui-manifest.json'), JSON.stringify(hermes, null, 2));

// 2. Static Jaeger Extraction
const jaeger = extractJaegerUi(args.jaegerDir);
fs.writeFileSync(path.join(args.out, 'jaeger-ui-manifest.json'), JSON.stringify(jaeger, null, 2));

// 3. Deterministic Diff + Markdown Report
const diffsConfig = fs.existsSync(DEFAULT_DIFFS) ? JSON.parse(fs.readFileSync(DEFAULT_DIFFS, 'utf8')) : {};
const report = diffUiParity(hermes, jaeger, diffsConfig);
fs.writeFileSync(path.join(args.out, 'ui-parity-report.json'), JSON.stringify(report, null, 2));
fs.writeFileSync(path.join(args.out, 'ui-parity-report.md'), renderMarkdownReport(report));

console.log('=== Static Parity Summary ===');
console.log(JSON.stringify(report.summary, null, 2));
console.log(`Reports written to: ${args.out}`);

// 4. Optional Live Playwright Crawl
let livePassed = null;
if (args.url) {
  const crawlerPath = path.join(__dirname, 'crawl_ui_live.py');
  console.log(`\n=== Running Live Playwright Crawler on ${args.url} ===`);
  execFileSync(args.python, [crawlerPath, '--url', args.url, '--out', args.out, '--fail-on-defect'], {
    stdio: 'inherit',
  });
  const liveReport = JSON.parse(fs.readFileSync(path.join(args.out, 'live-crawl-report.json'), 'utf8'));
  livePassed = liveReport.allPassed;
}

// 5. Automated Self-Test Assertions (verifies known real-world Hermes items are never missed)
if (args.selfTest) {
  console.log('\n=== Running Pipeline Self-Test Assertions ===');
  const hermesAllText = new Set([
    ...hermes.js.menuItems.map((x) => x.label.toLowerCase()),
    ...hermes.js.checkboxItems.map((x) => x.label.toLowerCase()),
    ...hermes.js.actionCopyItems.map((x) => x.label.toLowerCase()),
  ]);
  const mustDetectFromScreenshot = [
    'view and manage agent',
    'open recent session',
    'move to section',
    'auto-open screen',
    'activity notifications',
    'move up',
    'move down',
    'hide from chat list',
  ];
  for (const needle of mustDetectFromScreenshot) {
    assert(hermesAllText.has(needle), `Expected Hermes extractor to detect "${needle}"`);
  }

  const hermesKfNames = new Set(hermes.css.keyframes.map((k) => k.name));
  for (const anim of ['glyph-spinner-advance', 'hover-marquee', 'code-card-stream-enter', 'portal-sheet-in']) {
    assert(hermesKfNames.has(anim), `Expected Hermes CSS extractor to detect @keyframes ${anim}`);
  }

  assert(jaeger.tsx.registryItems.destinations.includes('Jaeger Market'), 'Expected Jaeger extractor to detect Jaeger Market');
  assert(jaeger.tsx.registryItems.panels.length >= 10, 'Expected Jaeger extractor to detect >= 10 dockable panels');
  assert(report.summary.menusAndCheckboxes.missing > 0, 'Expected parity diff to report concrete missing Hermes menu items');
  assert(report.summary.animations.intentional_diff > 0, 'Expected intentional-diffs.json to classify pet animations');
  if (args.url) {
    assert.equal(livePassed, true, 'Expected live Playwright crawler to pass with zero overlaps/overflows');
  }
  console.log('ALL SELF-TEST ASSERTIONS PASSED ✓');
}
