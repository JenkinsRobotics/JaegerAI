import assert from 'node:assert/strict';
import test from 'node:test';
import { composerCapabilities } from './composerCapabilities.ts';

test('keeps requested workflows visible without claiming they are installed', () => {
  const rows = composerCapabilities([], []);
  assert.equal(rows.length, 8);
  assert.ok(rows.every(row => !row.instruction));
});

test('resolves live tools, namespaced registrations and trusted skills', () => {
  const rows = composerCapabilities(
    [{ name: 'web_search' }, { name: 'mcp__connector__generate_image' }, { name: 'not_deep_research' }],
    [{ name: 'template-creator', security_verdict: 'safe' }, { name: 'docx', security_verdict: 'unknown' }],
  );
  const route = (id: string) => rows.find(row => row.id === id)?.instruction;
  assert.match(route('web') || '', /web_search/);
  assert.match(route('image') || '', /mcp__connector__generate_image/);
  assert.match(route('templates') || '', /template-creator/);
  assert.equal(route('documents'), undefined);
  assert.equal(route('research'), undefined);
});
