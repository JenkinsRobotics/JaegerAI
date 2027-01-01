import test from 'node:test';
import assert from 'node:assert/strict';
import { pluginOwnerPage } from './plugin-pages.ts';

test('only active registered workflows can link to their own local owner page', () => {
  assert.equal(pluginOwnerPage('avatar-production', 'record', true), '/v1/plugins/avatar-production/record');
  assert.equal(pluginOwnerPage('youtube-publisher', 'studio', true), '/v1/plugins/youtube-publisher/studio');
  assert.equal(pluginOwnerPage('avatar-production', 'studio', true), undefined);
  assert.equal(pluginOwnerPage('other', 'record', true), undefined);
  assert.equal(pluginOwnerPage('youtube-publisher', 'studio', false), undefined);
});

test('optional requests require the exact workflow to be enabled and loaded', async () => {
  const { workflowActive } = await import('./plugin-pages.ts');
  const pack = { id: 'avatar-production', enabled: true, loaded: true };
  assert.equal(workflowActive([pack], 'avatar-production'), true);
  for (const bad of [undefined, {}, [], [null], [pack], [{...pack, id: 'mail-manager', enabled: false}],
    [{id: 'mail-manager', loaded: false, enabled: true}], [{id: 'mail-manager', loaded: true, enabled: 'false'}]]) {
    assert.equal(workflowActive(bad, 'mail-manager'), false);
  }
});
