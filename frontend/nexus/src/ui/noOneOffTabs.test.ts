import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const srcRoot = path.resolve(__dirname, '..');

function walkFiles(dir: string, exts: readonly string[]): string[] {
  const out: string[] = [];
  for (const entry of readdirSync(dir)) {
    const full = path.join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) {
      out.push(...walkFiles(full, exts));
    } else if (exts.some((ext) => entry.endsWith(ext))) {
      out.push(full);
    }
  }
  return out;
}

test('zero one-off role="tab" or role="tablist" exist outside ui/TabBar.tsx', () => {
  const files = walkFiles(srcRoot, ['.ts', '.tsx']).filter(
    (f) => !f.endsWith('.test.ts') && !f.endsWith('.test.tsx'),
  );
  const tabBarPath = path.join(srcRoot, 'ui', 'TabBar.tsx');
  const violations: string[] = [];

  for (const file of files) {
    if (file === tabBarPath) continue;
    const text = readFileSync(file, 'utf8');
    const rel = path.relative(srcRoot, file);
    if (/role\s*=\s*["']tablist?["']/.test(text)) {
      violations.push(`${rel}: contains static role="tab" or role="tablist"`);
    }
    if (/role\s*=\s*\{[^}]*["']tablist?["']/.test(text)) {
      violations.push(`${rel}: contains dynamic tab/tablist role`);
    }
    if (/setAttribute\s*\(\s*["']role["']\s*,\s*["']tablist?["']/.test(text)) {
      violations.push(`${rel}: contains setAttribute('role', 'tab/tablist')`);
    }
  }

  assert.deepEqual(violations, [], `One-off tab implementations found:\n${violations.join('\n')}`);
});

test('zero legacy one-off tab CSS classes remain referenced in TS/TSX', () => {
  const files = walkFiles(srcRoot, ['.ts', '.tsx']).filter(
    (f) => !f.endsWith('.test.ts') && !f.endsWith('.test.tsx'),
  );
  const legacyClasses = /\b(work-nav|work-nav-tab|nm-tabs|ib-tabs|jg-artifact-tabs|nx-settings-tabs)\b/;
  const violations: string[] = [];

  for (const file of files) {
    const text = readFileSync(file, 'utf8');
    const m = text.match(legacyClasses);
    if (m) {
      violations.push(`${path.relative(srcRoot, file)}: references legacy class "${m[1]}"`);
    }
  }

  assert.deepEqual(violations, [], `Legacy one-off tab classes found:\n${violations.join('\n')}`);
});
