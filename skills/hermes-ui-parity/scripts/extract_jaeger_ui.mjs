#!/usr/bin/env node
/**
 * Static extractor for Jaeger AI Nexus frontend (frontend/nexus/src).
 * Produces the same manifest schema as extract_hermes_ui.mjs so both apps
 * can be diffed deterministically for missing menus, controls, hover reveals,
 * shortcuts, and animations.
 */
import fs from 'node:fs';
import path from 'node:path';

function parseArgs(argv) {
  const args = { jaegerDir: path.resolve('frontend/nexus/src'), out: null };
  for (let i = 2; i < argv.length; i++) {
    if (argv[i] === '--jaeger-dir' && argv[i + 1]) args.jaegerDir = path.resolve(argv[++i]);
    else if (argv[i] === '--out' && argv[i + 1]) args.out = argv[++i];
  }
  return args;
}

function walk(dir, exts, out = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.name.startsWith('.') || entry.name === 'node_modules' || entry.name === 'dist') continue;
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) walk(full, exts, out);
    else if (exts.some((e) => entry.name.endsWith(e)) && !entry.name.includes('.test.')) out.push(full);
  }
  return out;
}

function extractCss(rootDir) {
  const files = walk(rootDir, ['.css']).sort();
  const keyframesMap = new Map();
  const hoverReveals = [];
  const transitions = new Map();

  for (const full of files) {
    const rel = path.relative(rootDir, full);
    const css = fs.readFileSync(full, 'utf8');

    for (const m of css.matchAll(/@keyframes\s+([a-zA-Z0-9_-]+)/g)) {
      if (!keyframesMap.has(m[1])) {
        keyframesMap.set(m[1], { name: m[1], file: rel });
      }
    }

    const ruleRe = /([^{}@;][^{}]*)\{([^{}]+)\}/g;
    let m;
    while ((m = ruleRe.exec(css)) !== null) {
      const selector = m[1].trim().replace(/\s+/g, ' ');
      const decls = m[2].trim();
      if (/:hover\b|:focus-within\b|\[data-open=|\[data-state=|\[aria-expanded=/.test(selector)) {
        if (/(opacity\s*:\s*(1|0?\.[5-9])|visibility\s*:\s*visible|display\s*:\s*(flex|inline-flex|grid|block)|transform\s*:)/.test(decls)) {
          hoverReveals.push({ selector: selector.slice(0, 160), file: rel, properties: decls.slice(0, 180) });
        }
      }
      const trMatch = decls.match(/transition\s*:\s*([^;]+)/);
      if (trMatch) {
        const val = trMatch[1].trim();
        const key = val.slice(0, 80);
        if (!transitions.has(key)) transitions.set(key, { value: val, count: 1, file: rel });
        else transitions.get(key).count++;
      }
    }
  }

  return {
    cssFileCount: files.length,
    keyframes: [...keyframesMap.values()].sort((a, b) => a.name.localeCompare(b.name)),
    hoverRevealCount: hoverReveals.length,
    hoverReveals,
    topTransitions: [...transitions.values()].sort((a, b) => b.count - a.count).slice(0, 40),
  };
}

function extractTsx(rootDir) {
  const files = walk(rootDir, ['.ts', '.tsx']).sort();
  const labels = new Map();
  const ariaControls = new Map();
  const shortcuts = new Map();
  const registryItems = { destinations: [], panels: [], commands: [] };

  function add(map, raw, meta) {
    const clean = raw.trim().replace(/\s+/g, ' ');
    if (clean.length < 2 || clean.length > 96 || !/[A-Za-z]/.test(clean)) return;
    if (/[{}$<>]/.test(clean)) return;
    const norm = clean.toLowerCase();
    if (!map.has(norm)) map.set(norm, { label: clean, ...meta, occurrences: 1 });
    else map.get(norm).occurrences++;
  }

  for (const full of files) {
    const rel = path.relative(rootDir, full);
    const src = fs.readFileSync(full, 'utf8');

    // Registry files
    if (rel === 'registry/destinations.ts') {
      for (const m of src.matchAll(/label:\s*['"`]([^'"`]+)['"`]/g)) registryItems.destinations.push(m[1]);
    }
    if (rel === 'registry/panels.ts') {
      for (const m of src.matchAll(/label:\s*['"`]([^'"`]+)['"`]/g)) registryItems.panels.push(m[1]);
    }
    if (rel === 'registry/commands.ts') {
      for (const m of src.matchAll(/label:\s*['"`]([^'"`]+)['"`]/g)) registryItems.commands.push(m[1]);
    }

    // aria-label / title / placeholder
    for (const m of src.matchAll(/(?:aria-label|title|placeholder)\s*=\s*["']([^"'\n]{2,80})["']/g)) {
      add(ariaControls, m[1], { kind: 'aria_or_title', file: rel });
      add(labels, m[1], { kind: 'aria_or_title', file: rel });
    }

    // Button / menuitem / label strings in JSX: >Text<
    for (const m of src.matchAll(/<(?:button|a|label|span|option|h[1-6])\b[^>]*>([^<>{}\n]{2,72})<\//g)) {
      add(labels, m[1], { kind: 'jsx_text', file: rel });
    }

    // Object label / title fields in TS/TSX menus/tabs/registries
    for (const m of src.matchAll(/\b(?:label|title|text)\s*:\s*['"`]([^'"`\n]{2,72})['"`]/g)) {
      add(labels, m[1], { kind: 'prop_label', file: rel });
    }

    // Shortcuts
    for (const m of src.matchAll(/['"`]([⌘⌃⌥⇧]+(?:[A-Z0-9\\/,.\[\]-]|Enter|Esc|Tab|Space))['"`]/g)) {
      if (!shortcuts.has(m[1])) shortcuts.set(m[1], { shortcut: m[1], file: rel });
    }
  }

  return {
    tsFileCount: files.length,
    registryItems,
    uiLabels: [...labels.values()].sort((a, b) => a.label.localeCompare(b.label)),
    ariaControls: [...ariaControls.values()].sort((a, b) => a.label.localeCompare(b.label)),
    shortcuts: [...shortcuts.values()].sort((a, b) => a.shortcut.localeCompare(b.shortcut)),
  };
}

export function extractJaegerUi(jaegerDir = path.resolve('frontend/nexus/src')) {
  if (!fs.existsSync(jaegerDir)) {
    throw new Error(`Jaeger frontend source directory not found: ${jaegerDir}`);
  }
  const css = extractCss(jaegerDir);
  const tsx = extractTsx(jaegerDir);

  return {
    schemaVersion: 1,
    source: 'jaeger-nexus-frontend',
    extractedAt: new Date().toISOString(),
    jaegerDir,
    summary: {
      cssFiles: css.cssFileCount,
      tsFiles: tsx.tsFileCount,
      keyframes: css.keyframes.length,
      hoverReveals: css.hoverRevealCount,
      uiLabels: tsx.uiLabels.length,
      ariaControls: tsx.ariaControls.length,
      shortcuts: tsx.shortcuts.length,
      registeredDestinations: tsx.registryItems.destinations.length,
      registeredPanels: tsx.registryItems.panels.length,
      registeredCommands: tsx.registryItems.commands.length,
    },
    css,
    tsx,
  };
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const args = parseArgs(process.argv);
  const manifest = extractJaegerUi(args.jaegerDir);
  if (args.out) {
    fs.mkdirSync(path.dirname(args.out), { recursive: true });
    fs.writeFileSync(args.out, JSON.stringify(manifest, null, 2));
    console.log(`Wrote Jaeger UI manifest to ${args.out}`);
  } else {
    console.log(JSON.stringify(manifest.summary, null, 2));
  }
}
