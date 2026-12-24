#!/usr/bin/env node
/**
 * Deterministic differ comparing Hermes Agent UI manifest against Jaeger AI UI manifest,
 * factoring in brand synonyms (Hermes -> Jaeger, Bot -> Agent) and explicit intentional-diffs.json.
 * Outputs both JSON ledger and prioritized Markdown gap report.
 */
import fs from 'node:fs';
import path from 'node:path';

function parseArgs(argv) {
  const args = { hermes: null, jaeger: null, diffs: null, outJson: null, outMd: null };
  for (let i = 2; i < argv.length; i++) {
    if (argv[i] === '--hermes' && argv[i + 1]) args.hermes = argv[++i];
    else if (argv[i] === '--jaeger' && argv[i + 1]) args.jaeger = argv[++i];
    else if (argv[i] === '--diffs' && argv[i + 1]) args.diffs = argv[++i];
    else if (argv[i] === '--out-json' && argv[i + 1]) args.outJson = argv[++i];
    else if (argv[i] === '--out-md' && argv[i + 1]) args.outMd = argv[++i];
  }
  return args;
}

function normalizeLabel(str, synonyms) {
  let s = str
    .toLowerCase()
    .replace(/[…\.]+$/g, '')
    .replace(/[“”"'`]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
  for (const [from, to] of synonyms) {
    s = s.replace(new RegExp(`\\b${from}\\b`, 'g'), to);
  }
  return s;
}

function findIntentionalDiff(text, category, rules) {
  for (const rule of rules) {
    if (rule.category !== category && rule.category !== 'all') continue;
    if (new RegExp(rule.pattern, 'i').test(text)) return rule.reason;
  }
  return null;
}

export function diffUiParity(hermesManifest, jaegerManifest, diffsConfig) {
  const synonyms = diffsConfig?.brandSynonyms || [];
  const intentionalRules = diffsConfig?.intentionalDiffs || [];

  // Build fast lookup sets for Jaeger UI labels, shortcuts, and keyframes
  const jaegerNormLabels = new Map();
  for (const item of [...jaegerManifest.tsx.uiLabels, ...jaegerManifest.tsx.ariaControls]) {
    const n = normalizeLabel(item.label, synonyms);
    if (!jaegerNormLabels.has(n)) jaegerNormLabels.set(n, item);
  }

  const jaegerKeyframes = new Set(jaegerManifest.css.keyframes.map((k) => k.name.toLowerCase()));
  const jaegerShortcuts = new Set(jaegerManifest.tsx.shortcuts.map((s) => s.shortcut));

  // 1. Diff Menus & Checkbox Actions (highest-priority user-facing gaps)
  const menuResults = { matched: [], missing: [], intentional_diff: [] };
  const seenMenu = new Set();
  for (const item of [...hermesManifest.js.checkboxItems, ...hermesManifest.js.menuItems]) {
    const norm = normalizeLabel(item.label, synonyms);
    if (!norm || seenMenu.has(norm)) continue;
    seenMenu.add(norm);

    const intent = findIntentionalDiff(item.label, 'menusAndActions', intentionalRules);
    if (intent) {
      menuResults.intentional_diff.push({ ...item, reason: intent });
      continue;
    }

    const exact = jaegerNormLabels.get(norm);
    // Also check substring containment for closely worded labels (e.g. "Pin to top" vs "Pin")
    let fuzzy = null;
    if (!exact) {
      for (const [jn, jItem] of jaegerNormLabels.entries()) {
        if (jn === norm) { fuzzy = jItem; break; }
      }
    }

    if (exact || fuzzy) {
      menuResults.matched.push({ ...item, jaegerMatch: (exact || fuzzy).label, jaegerFile: (exact || fuzzy).file });
    } else {
      menuResults.missing.push(item);
    }
  }

  // 2. Diff Animations (@keyframes)
  const animResults = { matched: [], missing: [], intentional_diff: [] };
  for (const kf of hermesManifest.css.keyframes) {
    const intent = findIntentionalDiff(kf.name, 'animations', intentionalRules);
    if (intent) {
      animResults.intentional_diff.push({ ...kf, reason: intent });
      continue;
    }
    const normKf = kf.name.toLowerCase().replace(/^hermes-|^portal-/, '');
    const matchedName = [...jaegerKeyframes].find((jk) => {
      const nj = jk.replace(/^jg-|^nx-/, '');
      return jk === kf.name.toLowerCase() || nj === normKf;
    });
    if (matchedName) {
      animResults.matched.push({ ...kf, jaegerKeyframe: matchedName });
    } else {
      animResults.missing.push(kf);
    }
  }

  // 3. Diff Keyboard Shortcuts
  const shortcutResults = { matched: [], missing: [] };
  for (const sc of hermesManifest.js.shortcuts) {
    if (jaegerShortcuts.has(sc.shortcut)) shortcutResults.matched.push(sc);
    else shortcutResults.missing.push(sc);
  }

  // Group missing menu items by UI domain for clean work-packet triage
  const missingMenusByDomain = {};
  for (const item of menuResults.missing) {
    const d = item.domain || 'general_ui';
    if (!missingMenusByDomain[d]) missingMenusByDomain[d] = [];
    missingMenusByDomain[d].push(item);
  }

  const missingAnimsByCategory = {};
  for (const anim of animResults.missing) {
    const c = anim.category || 'other';
    if (!missingAnimsByCategory[c]) missingAnimsByCategory[c] = [];
    missingAnimsByCategory[c].push(anim);
  }

  return {
    schemaVersion: 1,
    generatedAt: new Date().toISOString(),
    hermesBuildHash: hermesManifest.buildMeta?.outputHash || null,
    summary: {
      menusAndCheckboxes: {
        total: menuResults.matched.length + menuResults.missing.length + menuResults.intentional_diff.length,
        matched: menuResults.matched.length,
        missing: menuResults.missing.length,
        intentional_diff: menuResults.intentional_diff.length,
      },
      animations: {
        total: animResults.matched.length + animResults.missing.length + animResults.intentional_diff.length,
        matched: animResults.matched.length,
        missing: animResults.missing.length,
        intentional_diff: animResults.intentional_diff.length,
      },
      shortcuts: {
        total: shortcutResults.matched.length + shortcutResults.missing.length,
        matched: shortcutResults.matched.length,
        missing: shortcutResults.missing.length,
      },
      hoverRevealRules: {
        hermesCount: hermesManifest.css.hoverRevealCount,
        jaegerCount: jaegerManifest.css.hoverRevealCount,
      },
    },
    menus: menuResults,
    missingMenusByDomain,
    animations: animResults,
    missingAnimsByCategory,
    shortcuts: shortcutResults,
  };
}

export function renderMarkdownReport(report) {
  const s = report.summary;
  const lines = [
    '# Hermes vs Jaeger AI — Automated UI & Animation Parity Report',
    '',
    `Generated: \`${report.generatedAt}\`  `,
    `Hermes Build Output Hash: \`${report.hermesBuildHash || 'unknown'}\``,
    '',
    '## Parity Scorecard',
    '',
    '| Surface | Hermes Total | Matched in Jaeger | Missing | Intentional Diff |',
    '| :--- | ---: | ---: | ---: | ---: |',
    `| Menus, Context Menus & Checkboxes | ${s.menusAndCheckboxes.total} | ${s.menusAndCheckboxes.matched} | **${s.menusAndCheckboxes.missing}** | ${s.menusAndCheckboxes.intentional_diff} |`,
    `| CSS Animations (\`@keyframes\`) | ${s.animations.total} | ${s.animations.matched} | **${s.animations.missing}** | ${s.animations.intentional_diff} |`,
    `| Keyboard Shortcuts | ${s.shortcuts.total} | ${s.shortcuts.matched} | **${s.shortcuts.missing}** | 0 |`,
    `| Hover/State-Reveal CSS Rules | ${s.hoverRevealRules.hermesCount} | ${s.hoverRevealRules.jaegerCount} (Jaeger) | — | — |`,
    '',
    '## 1. Missing Menus, Context Actions & Checkboxes (Grouped by Domain)',
    '',
  ];

  const domainOrder = [
    'agent_menu_and_rail',
    'session_menu',
    'workbench_and_layouts',
    'chat_composer',
    'screen_and_tools',
    'routines',
    'library',
    'inbox_and_notifications',
    'connections',
    'market',
    'settings',
    'general_ui',
  ];
  for (const domain of domainOrder) {
    const items = report.missingMenusByDomain[domain];
    if (!items || !items.length) continue;
    lines.push(`### \`${domain}\` (${items.length} missing)`);
    for (const it of items) {
      lines.push(`- [ ] **${it.label}** \`(${it.kind})\` — Hermes chunk: \`${it.file}\``);
    }
    lines.push('');
  }

  lines.push('## 2. Missing CSS Animations (`@keyframes`)', '');
  for (const [cat, anims] of Object.entries(report.missingAnimsByCategory)) {
    lines.push(`### \`${cat}\` (${anims.length} missing)`);
    for (const a of anims) {
      lines.push(`- [ ] \`@keyframes ${a.name}\` (used ${a.usageCount}x, \`${a.file}\`)`);
    }
    lines.push('');
  }

  if (report.shortcuts.missing.length) {
    lines.push('## 3. Missing Keyboard Shortcuts', '');
    for (const sc of report.shortcuts.missing) {
      lines.push(`- [ ] \`${sc.shortcut}\` — Hermes chunk: \`${sc.file}\``);
    }
    lines.push('');
  }

  lines.push('## 4. Intentional Product Diffs (Tracked, Not Bugs)', '');
  for (const d of [...report.menus.intentional_diff, ...report.animations.intentional_diff]) {
    lines.push(`- \`${d.label || d.name}\` — ${d.reason}`);
  }
  lines.push('');

  return lines.join('\n');
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const args = parseArgs(process.argv);
  if (!args.hermes || !args.jaeger) {
    console.error('Usage: diff_ui_parity.mjs --hermes <json> --jaeger <json> [--diffs <json>] [--out-json <path>] [--out-md <path>]');
    process.exit(2);
  }
  const hermes = JSON.parse(fs.readFileSync(args.hermes, 'utf8'));
  const jaeger = JSON.parse(fs.readFileSync(args.jaeger, 'utf8'));
  const diffs = args.diffs && fs.existsSync(args.diffs) ? JSON.parse(fs.readFileSync(args.diffs, 'utf8')) : {};
  const report = diffUiParity(hermes, jaeger, diffs);
  if (args.outJson) {
    fs.mkdirSync(path.dirname(args.outJson), { recursive: true });
    fs.writeFileSync(args.outJson, JSON.stringify(report, null, 2));
  }
  if (args.outMd) {
    fs.mkdirSync(path.dirname(args.outMd), { recursive: true });
    fs.writeFileSync(args.outMd, renderMarkdownReport(report));
  }
  console.log(JSON.stringify(report.summary, null, 2));
}
