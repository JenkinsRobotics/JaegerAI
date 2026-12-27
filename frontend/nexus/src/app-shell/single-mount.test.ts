import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';

const ROOT = path.resolve(import.meta.dirname, '../..');

test('AppShell removes JS 680px mobile branch and defines locked 5-slot compact tab bar', () => {
  const src = fs.readFileSync(path.join(ROOT, 'src/app-shell/AppShell.tsx'), 'utf8');
  assert.equal(src.includes('max-width: 680px'), false, 'AppShell must not branch layout on JS matchMedia 680px');
  assert.equal(src.includes('COMPACT_TABS'), true);
  for (const file of ['app-shell','shell']) {
    const shell=fs.readFileSync(path.join(ROOT,`src/${file}/AppShell.tsx`),'utf8');
    assert.match(shell,/usePhoneTabs\(\)/);
    assert.doesNotMatch(shell,/COMPACT_TABS\s*=\s*\[/);
  }
});

test('chat/index.tsx renders ConversationRail strictly once (zero duplicate session rail)', () => {
  const src = fs.readFileSync(path.join(ROOT, 'src/chat/index.tsx'), 'utf8');
  const matches = src.match(/<ConversationRail\b/g) ?? [];
  assert.equal(matches.length, 1, 'ConversationRail must be rendered once, not duplicated in EdgeSheet');
  assert.equal(src.includes('rail(true)'), false);
});

test('index.html has viewport-fit=cover and mobile-unified.css covers all locked breakpoints & foldable segments', () => {
  const html = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
  assert.equal(html.includes('viewport-fit=cover'), true);

  const css = fs.readFileSync(path.join(ROOT, 'src/layout/mobile-unified.css'), 'utf8');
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
  ]) {
    assert.equal(css.includes(rule), true, 'Missing locked responsive rule: ' + rule);
  }
});

