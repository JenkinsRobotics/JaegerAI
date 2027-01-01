import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const ROOT = path.resolve(import.meta.dirname, '../..');

test('AppShell removes JS 680px mobile branch and defines locked 5-slot compact tab bar', () => {
  const src = fs.readFileSync(path.join(ROOT, 'src/app-shell/AppShell.tsx'), 'utf8');
  assert.equal(src.includes('max-width: 680px'), false, 'AppShell must not branch layout on JS matchMedia 680px');
  assert.equal(src.includes('COMPACT_TABS'), true);
  for (const file of ['app-shell/AppShell.tsx', 'settings/general.tsx']) {
    const srcFile = fs.readFileSync(path.join(ROOT, 'src/' + file), 'utf8');
    assert.match(srcFile, /usePhoneTabs\(\)/);
    assert.doesNotMatch(srcFile, /COMPACT_TABS\s*=\s*\[/);
  }
});

test('chat/index.tsx renders ConversationRail strictly once (zero duplicate session rail)', () => {
  const src = fs.readFileSync(path.join(ROOT, 'src/chat/index.tsx'), 'utf8');
  const matches = src.match(/<ConversationRail\b/g) ?? [];
  assert.equal(matches.length, 1, 'ConversationRail must be rendered once, not duplicated in EdgeSheet');
  assert.equal(src.includes('rail(true)'), false);
});

test('main.tsx actually imports jaeger-tokens-bridge.css and mobile-unified.css and covers locked breakpoints + macOS theme alignment', () => {
  const html = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
  assert.equal(html.includes('viewport-fit=cover'), true);

  const mainTsx = fs.readFileSync(path.join(ROOT, 'src/main.tsx'), 'utf8');
  assert.match(mainTsx, /import\s+['"]\.\/jaeger-tokens-bridge\.css['"]/, 'main.tsx must import jaeger-tokens-bridge.css');
  assert.match(mainTsx, /import\s+['"]\.\/layout\/mobile-unified\.css['"]/, 'main.tsx must import layout/mobile-unified.css');

  const importedCssFiles = [
    'src/styles/tokens.css',
    'src/jaeger-tokens-bridge.css',
    'src/styles/shell.css',
    'src/layout/mobile-unified.css',
    'src/layout/adaptive-shell.css',
  ];
  const combinedCss = importedCssFiles
    .map((rel) => fs.readFileSync(path.join(ROOT, rel), 'utf8'))
    .join('\n');

  for (const rule of [
    'max-width: 599px',
    'min-width: 600px',
    'min-width: 840px',
    'min-width: 1600px',
    'max-height: 499px',
    'horizontal-viewport-segments: 2',
    'vertical-viewport-segments: 2',
    'safe-area-inset-top',
    'safe-area-inset-bottom',
    '--sidebar-collapsed-w: 56px',
  ]) {
    assert.equal(combinedCss.includes(rule), true, 'Missing locked responsive rule in imported CSS: ' + rule);
  }

  const bridgeCss = fs.readFileSync(path.join(ROOT, 'src/jaeger-tokens-bridge.css'), 'utf8');
  assert.equal(bridgeCss.includes('#0b1018'), true, 'Imported token bridge must set #0b1018 dark canvas');
  assert.equal(bridgeCss.includes('#eef1f6'), true, 'Imported token bridge must set #eef1f6 light canvas');
  assert.equal(bridgeCss.includes('[data-theme="light"]'), true, 'Must support data-theme="light"');
  assert.equal(bridgeCss.includes('[data-light="true"]'), true, 'Must support legacy data-light="true"');
  assert.equal(bridgeCss.includes('prefers-color-scheme: light'), true, 'Must support @media (prefers-color-scheme: light)');
});

test('component styles do not bypass the CSS cascade', () => {
  const root = path.join(ROOT, 'src');
  const files = fs.readdirSync(root, {recursive:true,encoding:'utf8'}).filter(f => f.endsWith('.css'));
  assert.ok(files.length);
  for (const file of files) {
    const css = fs.readFileSync(path.join(root, file), 'utf8').replace(/\/\*[\s\S]*?\*\//g, '');
    assert.doesNotMatch(css, /!\s*important\b/i, file);
  }
});
